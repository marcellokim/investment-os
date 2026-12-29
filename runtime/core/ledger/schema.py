"""Schema, canonicalization, HMAC signing, and SQLite connection helpers for approval ledger."""

from __future__ import annotations

from datetime import time as clock_time

import hashlib
from datetime import datetime, timezone

from contextlib import closing
from datetime import datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import hmac
import json
from pathlib import Path
import sqlite3
from typing import Any

from runtime.core.common import DIGEST, KST, SYMBOL, session, timestamp

_ALLOWED_STATES = frozenset({"draft", "validated", "approved", "active", "expired", "revoked", "killed"})
_ALLOWED_SIDES = frozenset({"buy", "sell"})
_ALLOWED_RESERVATION_MODES = frozenset({"batch_score", "intraday_fcfs"})
_GENESIS_HASH = "0" * 64

class HardLockoutError(RuntimeError):
    """Raised when attempting to release a same-day irreversible circuit-breaker lockout."""


class IntradayReadOnlyError(RuntimeError):
    """Raised when attempting to mutate strategy rules during KRX regular hours."""


def assert_strategy_write_allowed(now_kst: str | datetime, *, market_open_day: bool = True) -> None:
    """Enforce READ_ONLY_INTRADAY (09:00-15:30 KST on market open weekdays)."""
    if not market_open_day:
        return
    ts = timestamp(now_kst) if isinstance(now_kst, str) else now_kst
    if not isinstance(ts, datetime) or ts.utcoffset() is None:
        raise ValueError("now_kst must be a timezone-aware datetime or ISO-8601 string")
    local = ts.astimezone(KST)
    if local.weekday() >= 5:
        return
    t = local.timetz().replace(tzinfo=None)
    if clock_time(9, 0) <= t < clock_time(15, 30):
        raise IntradayReadOnlyError(
            "READ_ONLY_INTRADAY: strategy/rule edits are blocked 09:00-15:30 KST; queue to post-close backlog"
        )

_SCHEMA = """
CREATE TABLE approvals (
    approval_id TEXT PRIMARY KEY,
    scenario_id TEXT NOT NULL,
    version TEXT NOT NULL,
    plan_sha256 TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    entry_day TEXT NOT NULL,
    max_quantity INTEGER NOT NULL,
    filled_quantity INTEGER NOT NULL DEFAULT 0,
    limit_price TEXT NOT NULL,
    stop_loss TEXT NOT NULL,
    take_profit TEXT NOT NULL,
    state TEXT NOT NULL,
    approved_by TEXT,
    issued_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    payload_json TEXT NOT NULL,
    signature_hex TEXT NOT NULL DEFAULT ''
);
CREATE TABLE kill_switches (
    scope TEXT PRIMARY KEY,
    active INTEGER NOT NULL,
    reason TEXT NOT NULL,
    actor TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE audit_chain (
    seq INTEGER PRIMARY KEY,
    event_at TEXT NOT NULL,
    event_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL
);
"""

_SCHEMA_V2_ADDITIONS = """
CREATE TABLE IF NOT EXISTS mandates (
    mandate_id TEXT PRIMARY KEY,
    strategy_id TEXT NOT NULL,
    ir_sha256 TEXT NOT NULL,
    allowed_patterns_json TEXT NOT NULL,
    risk_profile_json TEXT NOT NULL,
    equity_krw INTEGER NOT NULL,
    max_open_risk_krw INTEGER NOT NULL,
    max_exploratory_open_risk_krw INTEGER NOT NULL,
    max_total_exposure_krw INTEGER NOT NULL,
    state TEXT NOT NULL,
    approved_by TEXT,
    issued_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    payload_json TEXT NOT NULL,
    signature_hex TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS budget_reservations (
    reservation_id TEXT PRIMARY KEY,
    mandate_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    sector_group TEXT NOT NULL,
    priority_mode TEXT NOT NULL,
    score TEXT NOT NULL DEFAULT '0',
    open_risk_krw INTEGER NOT NULL,
    exposure_krw INTEGER NOT NULL,
    exploratory INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL,
    reserved_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    released_at TEXT
);
CREATE TABLE IF NOT EXISTS session_lockouts (
    trading_day TEXT PRIMARY KEY,
    reason TEXT NOT NULL,
    actor TEXT NOT NULL,
    engaged_at TEXT NOT NULL,
    active INTEGER NOT NULL
);
"""


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def _canonical_str(value: object) -> str:
    return _canonical_bytes(value).decode("utf-8")


def _positive_dec_str(raw: object, field: str) -> Decimal:
    if isinstance(raw, bool) or not isinstance(raw, (str, int, Decimal)):
        raise ValueError(f"{field} must be a positive decimal string or int")
    try:
        val = Decimal(str(raw))
    except InvalidOperation as exc:
        raise ValueError(f"invalid decimal for {field}") from exc
    if not val.is_finite() or val <= 0:
        raise ValueError(f"{field} must be finite and positive")
    return val


def _require_nonempty_str(raw: object, field: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return raw.strip()


def _require_secret(secret_key: bytes) -> bytes:
    if not isinstance(secret_key, (bytes, bytearray)) or len(secret_key) < 16:
        raise ValueError("secret_key must be bytes with length >= 16")
    return bytes(secret_key)


def _signed_body_from_values(values: dict) -> dict:
    return {
        "approval_id": values["approval_id"],
        "scenario_id": values["scenario_id"],
        "version": str(values["version"]),
        "plan_sha256": values["plan_sha256"],
        "symbol": values["symbol"],
        "side": values["side"],
        "entry_day": values["entry_day"],
        "max_quantity": int(values["max_quantity"]),
        "limit_price": str(values["limit_price"]),
        "stop_loss": str(values["stop_loss"]),
        "take_profit": str(values["take_profit"]),
        "issued_at": values["issued_at"],
        "expires_at": values["expires_at"],
        "approved_by": values.get("approved_by"),
    }


def _compute_hmac(secret_key: bytes, body: dict) -> str:
    return hmac.new(_require_secret(secret_key), _canonical_bytes(body), hashlib.sha256).hexdigest()


def _compute_chain_hash(seq: int, event_at: str, event_type: str, entity_id: str, payload_json: str, prev_hash: str) -> str:
    material = _canonical_bytes({
        "seq": seq,
        "event_at": event_at,
        "event_type": event_type,
        "entity_id": entity_id,
        "payload_json": payload_json,
        "prev_hash": prev_hash,
    })
    return hashlib.sha256(material).hexdigest()


def _connect(db_path: Path, *, readonly: bool = False) -> sqlite3.Connection:
    resolved = Path(db_path).resolve()
    if readonly:
        uri = resolved.as_uri() + "?mode=ro"
    else:
        resolved.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        uri = resolved.as_uri() + "?mode=rwc"
    db = sqlite3.connect(uri, uri=True)
    db.row_factory = sqlite3.Row
    return db


def init_ledger(db_path: Path) -> None:
    """Initialize or migrate SQLite permission ledger tables up to schema version 2."""
    with closing(_connect(db_path)) as db:
        (version,) = db.execute("PRAGMA user_version").fetchone()
        if version == 0:
            db.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA + _SCHEMA_V2_ADDITIONS)
            with db:
                db.execute("PRAGMA user_version = 2")
        elif version == 1:
            db.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA_V2_ADDITIONS)
            with db:
                db.execute("PRAGMA user_version = 2")
        elif version != 2:
            raise ValueError(f"unsupported approval ledger schema version: {version}")


def _append_audit(db: sqlite3.Connection, event_at: str, event_type: str, entity_id: str, payload: dict) -> str:
    row = db.execute("SELECT seq, entry_hash FROM audit_chain ORDER BY seq DESC LIMIT 1").fetchone()
    next_seq = (row["seq"] + 1) if row else 1
    prev_hash = row["entry_hash"] if row else _GENESIS_HASH
    payload_json = _canonical_str(payload)
    entry_hash = _compute_chain_hash(next_seq, event_at, event_type, entity_id, payload_json, prev_hash)
    db.execute(
        "INSERT INTO audit_chain(seq, event_at, event_type, entity_id, payload_json, prev_hash, entry_hash) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (next_seq, event_at, event_type, entity_id, payload_json, prev_hash, entry_hash),
    )
    return entry_hash


def _row_to_dict(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def _signed_mandate_body(values: dict) -> dict:
    return {
        "mandate_id": values["mandate_id"],
        "strategy_id": values["strategy_id"],
        "ir_sha256": values["ir_sha256"],
        "allowed_patterns_json": values["allowed_patterns_json"],
        "risk_profile_json": values["risk_profile_json"],
        "equity_krw": int(values["equity_krw"]),
        "max_open_risk_krw": int(values["max_open_risk_krw"]),
        "max_exploratory_open_risk_krw": int(values["max_exploratory_open_risk_krw"]),
        "max_total_exposure_krw": int(values["max_total_exposure_krw"]),
        "issued_at": values["issued_at"],
        "expires_at": values["expires_at"],
        "approved_by": values.get("approved_by"),
    }
