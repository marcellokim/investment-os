"""Cryptographic tamper-evident CIO approval and kill-switch ledger (Permission Ledger).

Offline pure-stdlib SQLite + HMAC-SHA256 + SHA-256 hash-chained audit ledger.
Never holds broker credentials or authorizes live broker orders (`order_authorized: False`).
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, time as clock_time
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from research.scenarios.data import DIGEST, SYMBOL, session, timestamp

KST = ZoneInfo("Asia/Seoul")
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


def create_draft(db_path: Path, scope: dict, *, at: str) -> dict:
    """Create a validated draft approval record in `draft` state (`order_authorized: False`)."""
    init_ledger(db_path)
    if not isinstance(scope, dict):
        raise ValueError("approval scope must be an object")
    issued_ts = timestamp(at)
    issued_at = issued_ts.isoformat()

    scenario_id = _require_nonempty_str(scope.get("scenario_id"), "scenario_id")
    version_raw = scope.get("version")
    if isinstance(version_raw, bool) or version_raw is None or not str(version_raw).strip():
        raise ValueError("version must be non-empty")
    version = str(version_raw).strip()
    plan_sha256 = scope.get("plan_sha256")
    if not isinstance(plan_sha256, str) or not DIGEST.fullmatch(plan_sha256):
        raise ValueError("plan_sha256 must be a 64-hex SHA-256 digest")
    symbol = scope.get("symbol")
    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
        raise ValueError("symbol must be a 6-character KRX symbol")
    side = scope.get("side")
    if side not in _ALLOWED_SIDES:
        raise ValueError("side must be 'buy' or 'sell'")
    entry_day = session(scope.get("entry_day"))
    max_quantity = scope.get("max_quantity")
    if type(max_quantity) is not int or max_quantity <= 0 or max_quantity > 10**9:
        raise ValueError("max_quantity must be a positive integer")

    limit_price = _positive_dec_str(scope.get("limit_price"), "limit_price")
    stop_loss = _positive_dec_str(scope.get("stop_loss"), "stop_loss")
    take_profit = _positive_dec_str(scope.get("take_profit"), "take_profit")
    if side == "buy" and not (stop_loss < limit_price < take_profit):
        raise ValueError("buy approval requires stop_loss < limit_price < take_profit")
    if side == "sell" and stop_loss > take_profit:
        raise ValueError("sell approval requires stop_loss <= take_profit")

    expires_ts = timestamp(scope.get("expires_at"))
    if expires_ts <= issued_ts:
        raise ValueError("expires_at must follow at/issued_at")
    expires_at = expires_ts.isoformat()

    core = {
        "scenario_id": scenario_id,
        "version": version,
        "plan_sha256": plan_sha256,
        "symbol": symbol,
        "side": side,
        "entry_day": entry_day,
        "max_quantity": max_quantity,
        "limit_price": format(limit_price.normalize(), "f"),
        "stop_loss": format(stop_loss.normalize(), "f"),
        "take_profit": format(take_profit.normalize(), "f"),
        "issued_at": issued_at,
        "expires_at": expires_at,
    }
    approval_id = hashlib.sha256(_canonical_bytes(core)).hexdigest()
    body = _signed_body_from_values({**core, "approval_id": approval_id, "approved_by": None})
    payload_json = _canonical_str(body)

    with closing(_connect(db_path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone():
                raise ValueError("duplicate approval_id")
            db.execute(
                """INSERT INTO approvals(
                    approval_id, scenario_id, version, plan_sha256, symbol, side, entry_day,
                    max_quantity, filled_quantity, limit_price, stop_loss, take_profit,
                    state, approved_by, issued_at, expires_at, revoked_at, payload_json, signature_hex
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, 'draft', NULL, ?, ?, NULL, ?, '')""",
                (
                    approval_id, scenario_id, version, plan_sha256, symbol, side, entry_day,
                    max_quantity, core["limit_price"], core["stop_loss"], core["take_profit"],
                    issued_at, expires_at, payload_json,
                ),
            )
            _append_audit(db, issued_at, "create_draft", approval_id, {"state": "draft", **body})
            row = _row_to_dict(db.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone())
    return {**row, "order_authorized": False}


def validate_draft(db_path: Path, approval_id: str, *, at: str) -> dict:
    """Transition an approval record from `draft` to `validated`."""
    init_ledger(db_path)
    at_iso = timestamp(at).isoformat()
    with closing(_connect(db_path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = _row_to_dict(db.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone())
            if row is None:
                raise ValueError("unknown approval_id")
            if row["state"] != "draft":
                raise ValueError(f"cannot validate approval from state '{row['state']}'")
            if timestamp(at_iso) >= timestamp(row["expires_at"]):
                raise ValueError("cannot validate an expired draft")
            db.execute("UPDATE approvals SET state = 'validated' WHERE approval_id = ?", (approval_id,))
            _append_audit(db, at_iso, "validate_draft", approval_id, {"state": "validated"})
            updated = _row_to_dict(db.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone())
    return {**updated, "order_authorized": False}


def sign_approval(db_path: Path, approval_id: str, secret_key: bytes, *, approved_by: str, at: str) -> dict:
    """Sign a validated approval with HMAC-SHA256 and transition to `approved`."""
    init_ledger(db_path)
    key = _require_secret(secret_key)
    actor = _require_nonempty_str(approved_by, "approved_by")
    at_ts = timestamp(at)
    at_iso = at_ts.isoformat()

    with closing(_connect(db_path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = _row_to_dict(db.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone())
            if row is None:
                raise ValueError("unknown approval_id")
            if row["state"] != "validated":
                raise ValueError(f"cannot sign approval from state '{row['state']}'")
            if at_ts < timestamp(row["issued_at"]) or at_ts >= timestamp(row["expires_at"]):
                raise ValueError("approval is outside its valid window")
            body = _signed_body_from_values({**row, "approved_by": actor})
            payload_json = _canonical_str(body)
            sig = _compute_hmac(key, body)
            db.execute(
                "UPDATE approvals SET state = 'approved', approved_by = ?, payload_json = ?, signature_hex = ? "
                "WHERE approval_id = ?",
                (actor, payload_json, sig, approval_id),
            )
            _append_audit(db, at_iso, "sign_approval", approval_id, {
                "state": "approved",
                "approved_by": actor,
                "signature_hex": sig,
            })
            updated = _row_to_dict(db.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone())
    return {**updated, "order_authorized": False}


def revoke_approval(db_path: Path, approval_id: str, *, reason: str, actor: str, at: str) -> dict:
    """Revoke an approval record permanently."""
    init_ledger(db_path)
    why = _require_nonempty_str(reason, "reason")
    who = _require_nonempty_str(actor, "actor")
    at_iso = timestamp(at).isoformat()
    with closing(_connect(db_path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = _row_to_dict(db.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone())
            if row is None:
                raise ValueError("unknown approval_id")
            if row["state"] == "revoked":
                return {**row, "order_authorized": False}
            db.execute(
                "UPDATE approvals SET state = 'revoked', revoked_at = COALESCE(revoked_at, ?) WHERE approval_id = ?",
                (at_iso, approval_id),
            )
            _append_audit(db, at_iso, "revoke_approval", approval_id, {"state": "revoked", "actor": who, "reason": why})
            updated = _row_to_dict(db.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone())
    return {**updated, "order_authorized": False}


def _set_kill_switch(db_path: Path, *, scope: str, active: bool, reason: str, actor: str, at: str) -> dict:
    init_ledger(db_path)
    clean_scope = scope.strip() if isinstance(scope, str) else ""
    if clean_scope != "global" and not SYMBOL.fullmatch(clean_scope):
        raise ValueError("kill-switch scope must be 'global' or a 6-character KRX symbol")
    why = _require_nonempty_str(reason, "reason")
    who = _require_nonempty_str(actor, "actor")
    at_iso = timestamp(at).isoformat()
    with closing(_connect(db_path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT OR REPLACE INTO kill_switches(scope, active, reason, actor, updated_at) VALUES (?, ?, ?, ?, ?)",
                (clean_scope, 1 if active else 0, why, who, at_iso),
            )
            _append_audit(
                db,
                at_iso,
                "kill_switch_on" if active else "kill_switch_off",
                clean_scope,
                {"active": active, "actor": who, "reason": why},
            )
            if active and clean_scope != "global":
                affected = db.execute(
                    "SELECT approval_id FROM approvals WHERE symbol = ? AND state IN ('approved', 'active')",
                    (clean_scope,),
                ).fetchall()
                for item in affected:
                    db.execute("UPDATE approvals SET state = 'killed' WHERE approval_id = ?", (item["approval_id"],))
                    _append_audit(db, at_iso, "kill_approval", item["approval_id"], {"state": "killed", "scope": clean_scope})
    return {
        "scope": clean_scope,
        "active": active,
        "reason": why,
        "actor": who,
        "updated_at": at_iso,
        "order_authorized": False,
    }


def engage_kill_switch(db_path: Path, *, scope: str = "global", reason: str, actor: str, at: str) -> dict:
    """Activate an emergency kill switch globally or for one symbol."""
    return _set_kill_switch(db_path, scope=scope, active=True, reason=reason, actor=actor, at=at)


def release_kill_switch(db_path: Path, *, scope: str = "global", reason: str, actor: str, at: str) -> dict:
    """Deactivate an emergency kill switch with an audited reason."""
    return _set_kill_switch(db_path, scope=scope, active=False, reason=reason, actor=actor, at=at)


def verify_chain(db_path: Path, secret_key: bytes | None = None) -> dict:
    """Verify audit-chain hashes, row state consistency, and optional HMAC signatures."""
    key = _require_secret(secret_key) if secret_key is not None else None
    resolved = Path(db_path).resolve()
    if not resolved.is_file():
        return {"valid": False, "reason": "ledger_missing", "entries": 0, "order_authorized": False}

    try:
        with closing(_connect(resolved, readonly=True)) as db:
            (version,) = db.execute("PRAGMA user_version").fetchone()
            if version not in (1, 2):
                return {"valid": False, "reason": f"invalid_schema_version:{version}", "entries": 0, "order_authorized": False}
            chain_rows = db.execute("SELECT * FROM audit_chain ORDER BY seq ASC").fetchall()
            expected_seq = 1
            prev_hash = _GENESIS_HASH
            expected_approvals: dict[str, dict] = {}
            expected_kills: dict[str, dict] = {}
            expected_mandates: dict[str, dict] = {}
            expected_reservations: dict[str, dict] = {}
            expected_lockouts: dict[str, dict] = {}

            for item in chain_rows:
                seq = item["seq"]
                if seq != expected_seq or item["prev_hash"] != prev_hash:
                    return {
                        "valid": False,
                        "reason": f"audit_chain_break_at_seq:{seq}",
                        "entries": len(chain_rows),
                        "order_authorized": False,
                    }
                recomputed = _compute_chain_hash(
                    seq, item["event_at"], item["event_type"], item["entity_id"], item["payload_json"], prev_hash
                )
                if not hmac.compare_digest(recomputed, item["entry_hash"]):
                    return {
                        "valid": False,
                        "reason": f"audit_hash_mismatch_at_seq:{seq}",
                        "entries": len(chain_rows),
                        "order_authorized": False,
                    }
                payload = json.loads(item["payload_json"])
                etype = item["event_type"]
                eid = item["entity_id"]
                if etype == "create_draft":
                    expected_approvals[eid] = {"state": "draft", "filled_quantity": 0, "revoked_at": None, "approved_by": None}
                elif etype == "validate_draft" and eid in expected_approvals:
                    expected_approvals[eid]["state"] = "validated"
                elif etype == "sign_approval" and eid in expected_approvals:
                    expected_approvals[eid]["state"] = "approved"
                    expected_approvals[eid]["approved_by"] = payload.get("approved_by")
                elif etype == "consume_approval" and eid in expected_approvals:
                    expected_approvals[eid]["state"] = payload.get("state", "active")
                    expected_approvals[eid]["filled_quantity"] = payload.get("filled_quantity")
                elif etype == "revoke_approval" and eid in expected_approvals:
                    expected_approvals[eid]["state"] = "revoked"
                    expected_approvals[eid]["revoked_at"] = expected_approvals[eid]["revoked_at"] or item["event_at"]
                elif etype == "kill_approval" and eid in expected_approvals:
                    expected_approvals[eid]["state"] = "killed"
                elif etype in ("kill_switch_on", "kill_switch_off"):
                    expected_kills[eid] = {"active": 1 if payload.get("active") else 0}
                elif etype == "create_mandate":
                    expected_mandates[eid] = {"state": "draft", "approved_by": None, "revoked_at": None}
                elif etype == "sign_mandate" and eid in expected_mandates:
                    expected_mandates[eid]["state"] = "approved"
                    expected_mandates[eid]["approved_by"] = payload.get("approved_by")
                elif etype == "revoke_mandate" and eid in expected_mandates:
                    expected_mandates[eid]["state"] = "revoked"
                    expected_mandates[eid]["revoked_at"] = expected_mandates[eid]["revoked_at"] or item["event_at"]
                elif etype == "reserve_budget":
                    expected_reservations[eid] = {
                        "state": "reserved",
                        "open_risk_krw": int(payload["open_risk_krw"]),
                        "exposure_krw": int(payload["exposure_krw"]),
                        "exploratory": 1 if payload.get("exploratory") else 0,
                    }
                elif etype == "release_reservation" and eid in expected_reservations:
                    expected_reservations[eid]["state"] = "released"
                elif etype == "session_lockout_on":
                    expected_lockouts[eid] = {"active": 1}
                elif etype == "session_lockout_off":
                    expected_lockouts[eid] = {"active": 0}

                prev_hash = item["entry_hash"]
                expected_seq += 1

            db_approvals = db.execute("SELECT * FROM approvals").fetchall()
            if len(db_approvals) != len(expected_approvals):
                return {"valid": False, "reason": "approval_row_count_mismatch", "entries": len(chain_rows), "order_authorized": False}
            for row in db_approvals:
                row_dict = _row_to_dict(row)
                aid = row_dict["approval_id"]
                if aid not in expected_approvals or row_dict["state"] not in _ALLOWED_STATES:
                    return {"valid": False, "reason": f"unexpected_approval_row:{aid}", "entries": len(chain_rows), "order_authorized": False}
                exp = expected_approvals[aid]
                for field in ("state", "filled_quantity", "revoked_at", "approved_by"):
                    if row_dict[field] != exp[field]:
                        return {
                            "valid": False,
                            "reason": f"tampered_approval_state:{aid}:{field}",
                            "entries": len(chain_rows),
                            "order_authorized": False,
                        }
                expected_body = _signed_body_from_values(row_dict)
                if row_dict["payload_json"] != _canonical_str(expected_body):
                    return {
                        "valid": False,
                        "reason": f"tampered_approval_payload:{aid}",
                        "entries": len(chain_rows),
                        "order_authorized": False,
                    }
                if key is not None and row_dict["state"] in {"approved", "active", "expired", "revoked", "killed"} and row_dict["approved_by"] is not None:
                    expected_sig = _compute_hmac(key, expected_body)
                    if not hmac.compare_digest(expected_sig, row_dict["signature_hex"]):
                        return {
                            "valid": False,
                            "reason": f"invalid_hmac_signature:{aid}",
                            "entries": len(chain_rows),
                            "order_authorized": False,
                        }

            db_kills = db.execute("SELECT scope, active FROM kill_switches").fetchall()
            if {r["scope"]: r["active"] for r in db_kills} != {k: v["active"] for k, v in expected_kills.items()}:
                return {"valid": False, "reason": "tampered_kill_switch_table", "entries": len(chain_rows), "order_authorized": False}

            if version == 2:
                db_mandates = db.execute("SELECT * FROM mandates").fetchall()
                if len(db_mandates) != len(expected_mandates):
                    return {"valid": False, "reason": "mandate_row_count_mismatch", "entries": len(chain_rows), "order_authorized": False}
                for row in db_mandates:
                    rd = _row_to_dict(row)
                    mid = rd["mandate_id"]
                    if mid not in expected_mandates or rd["state"] not in _ALLOWED_STATES:
                        return {"valid": False, "reason": f"unexpected_mandate_row:{mid}", "entries": len(chain_rows), "order_authorized": False}
                    exp_m = expected_mandates[mid]
                    for field in ("state", "approved_by", "revoked_at"):
                        if rd[field] != exp_m[field]:
                            return {"valid": False, "reason": f"tampered_mandate_state:{mid}:{field}", "entries": len(chain_rows), "order_authorized": False}
                    m_body = _signed_mandate_body(rd)
                    if rd["payload_json"] != _canonical_str(m_body):
                        return {"valid": False, "reason": f"tampered_mandate_payload:{mid}", "entries": len(chain_rows), "order_authorized": False}
                    if key is not None and rd["state"] in {"approved", "active", "revoked", "killed"} and rd["approved_by"] is not None:
                        if not hmac.compare_digest(_compute_hmac(key, m_body), rd["signature_hex"]):
                            return {"valid": False, "reason": f"invalid_mandate_hmac:{mid}", "entries": len(chain_rows), "order_authorized": False}

                db_res = db.execute("SELECT * FROM budget_reservations").fetchall()
                if len(db_res) != len(expected_reservations):
                    return {"valid": False, "reason": "reservation_row_count_mismatch", "entries": len(chain_rows), "order_authorized": False}
                for row in db_res:
                    rd = _row_to_dict(row)
                    rid = rd["reservation_id"]
                    if rid not in expected_reservations:
                        return {"valid": False, "reason": f"unexpected_reservation_row:{rid}", "entries": len(chain_rows), "order_authorized": False}
                    exp_r = expected_reservations[rid]
                    for field in ("state", "open_risk_krw", "exposure_krw", "exploratory"):
                        if rd[field] != exp_r[field]:
                            return {"valid": False, "reason": f"tampered_reservation:{rid}:{field}", "entries": len(chain_rows), "order_authorized": False}

                db_locks = db.execute("SELECT trading_day, active FROM session_lockouts").fetchall()
                if {r["trading_day"]: r["active"] for r in db_locks} != {k: v["active"] for k, v in expected_lockouts.items()}:
                    return {"valid": False, "reason": "tampered_session_lockout_table", "entries": len(chain_rows), "order_authorized": False}

            return {
                "valid": True,
                "reason": "ok",
                "entries": len(chain_rows),
                "head_hash": prev_hash,
                "schema_version": version,
                "order_authorized": False,
            }
    except (sqlite3.Error, json.JSONDecodeError, ValueError) as exc:
        return {"valid": False, "reason": f"chain_verification_error:{type(exc).__name__}", "entries": 0, "order_authorized": False}


def authorize_execution_intent(
    db_path: Path,
    secret_key: bytes,
    intent: dict,
    *,
    at: str,
    consume: bool = False,
) -> dict:
    """Fail-closed authorization gate checking HMAC ledger, kill-switches, limits, and expiry."""
    def _deny(reason: str) -> dict:
        return {
            "authorized": False,
            "reason": reason,
            "gate_mode": "offline_contract_verification",
            "order_authorized": False,
        }

    key = _require_secret(secret_key)
    if not isinstance(intent, dict):
        return _deny("invalid_intent_object")
    at_ts = timestamp(at)
    at_iso = at_ts.isoformat()

    chain = verify_chain(db_path, key)
    if not chain["valid"]:
        return _deny(f"ledger_integrity_failed:{chain['reason']}")

    approval_id = intent.get("approval_id")
    symbol = intent.get("symbol")
    side = intent.get("side")
    plan_sha256 = intent.get("plan_sha256")
    quantity = intent.get("quantity")
    try:
        price_dec = _positive_dec_str(intent.get("price_krw"), "price_krw")
    except ValueError:
        return _deny("invalid_price_krw")

    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
        return _deny("invalid_symbol")
    if side not in _ALLOWED_SIDES:
        return _deny("invalid_side")
    if type(quantity) is not int or quantity <= 0:
        return _deny("invalid_quantity")

    with closing(_connect(db_path)) as db:
        if consume:
            db.execute("BEGIN IMMEDIATE")
        kills = db.execute(
            "SELECT scope FROM kill_switches WHERE active = 1 AND scope IN ('global', ?)",
            (symbol,),
        ).fetchall()
        if kills:
            return _deny("kill_switch_active:" + ",".join(sorted(k["scope"] for k in kills)))
        if side == "buy":
            day_str = at_ts.astimezone(KST).date().isoformat()
            has_lock = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='session_lockouts'").fetchone()
            if has_lock:
                lock_row = db.execute("SELECT active FROM session_lockouts WHERE trading_day = ? AND active = 1", (day_str,)).fetchone()
                if lock_row:
                    return _deny(f"session_lockout_active:{day_str}")

        if not isinstance(approval_id, str) or not approval_id:
            return _deny("missing_approval_id")
        row = _row_to_dict(db.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone())
        if row is None:
            return _deny("approval_not_found")
        if row["revoked_at"] is not None or row["state"] == "revoked":
            return _deny("approval_revoked")
        if row["state"] == "killed":
            return _deny("approval_killed")
        if row["state"] not in {"approved", "active"}:
            return _deny(f"approval_state_not_executable:{row['state']}")

        body = _signed_body_from_values(row)
        if not hmac.compare_digest(_compute_hmac(key, body), row["signature_hex"]):
            return _deny("invalid_hmac_signature")

        if row["symbol"] != symbol or row["side"] != side:
            return _deny("symbol_or_side_mismatch")
        if not isinstance(plan_sha256, str) or row["plan_sha256"] != plan_sha256:
            return _deny("plan_sha256_mismatch")
        if row["entry_day"] != at_ts.date().isoformat():
            return _deny("entry_day_mismatch")
        if at_ts < timestamp(row["issued_at"]):
            return _deny("approval_not_yet_effective")
        if at_ts >= timestamp(row["expires_at"]):
            return _deny("approval_expired")
        if row["filled_quantity"] + quantity > row["max_quantity"]:
            return _deny("max_quantity_exceeded")

        if side == "buy" and price_dec > Decimal(row["limit_price"]):
            return _deny("price_exceeds_limit_price")
        if side == "sell" and not bool(intent.get("protection_override")) and price_dec < Decimal(row["stop_loss"]):
            return _deny("sell_price_below_stop_loss_without_protection_override")

        new_filled = row["filled_quantity"] + (quantity if consume else 0)
        if consume:
            db.execute(
                "UPDATE approvals SET state = 'active', filled_quantity = ? WHERE approval_id = ?",
                (new_filled, approval_id),
            )
            _append_audit(
                db,
                at_iso,
                "consume_approval",
                approval_id,
                {"state": "active", "filled_quantity": new_filled, "delta": quantity, "client_id": intent.get("client_id")},
            )
            db.commit()

    return {
        "authorized": True,
        "reason": "ok",
        "approval_id": approval_id,
        "remaining_quantity": row["max_quantity"] - new_filled,
        "gate_mode": "offline_contract_verification",
        "order_authorized": False,
    }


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


def create_mandate(db_path: Path, spec: dict, *, at: str) -> dict:
    """Create a Strategy-Scoped Mandate draft bound to an IR SHA-256 hash."""
    init_ledger(db_path)
    if not isinstance(spec, dict):
        raise ValueError("mandate spec must be an object")
    issued_ts = timestamp(at)
    issued_at = issued_ts.isoformat()
    expires_ts = timestamp(spec.get("expires_at"))
    if expires_ts <= issued_ts:
        raise ValueError("expires_at must follow at/issued_at")
    expires_at = expires_ts.isoformat()

    strategy_id = _require_nonempty_str(spec.get("strategy_id"), "strategy_id")
    ir_sha256 = spec.get("ir_sha256")
    if not isinstance(ir_sha256, str) or not DIGEST.fullmatch(ir_sha256):
        raise ValueError("ir_sha256 must be a 64-hex SHA-256 digest")
    allowed_patterns = spec.get("allowed_patterns")
    if not isinstance(allowed_patterns, list) or not allowed_patterns:
        raise ValueError("allowed_patterns must be a non-empty list")
    risk_profile = spec.get("risk_profile") or {}
    if not isinstance(risk_profile, dict):
        raise ValueError("risk_profile must be a dict")
    for key in ("equity_krw", "max_open_risk_krw", "max_exploratory_open_risk_krw", "max_total_exposure_krw"):
        val = spec.get(key)
        if type(val) is not int or val <= 0:
            raise ValueError(f"{key} must be a positive integer")

    patterns_json = _canonical_str(sorted(set(str(p) for p in allowed_patterns)))
    profile_json = _canonical_str(risk_profile)
    core = {
        "strategy_id": strategy_id,
        "ir_sha256": ir_sha256,
        "allowed_patterns_json": patterns_json,
        "risk_profile_json": profile_json,
        "equity_krw": spec["equity_krw"],
        "max_open_risk_krw": spec["max_open_risk_krw"],
        "max_exploratory_open_risk_krw": spec["max_exploratory_open_risk_krw"],
        "max_total_exposure_krw": spec["max_total_exposure_krw"],
        "issued_at": issued_at,
        "expires_at": expires_at,
    }
    mandate_id = hashlib.sha256(_canonical_bytes(core)).hexdigest()
    body = _signed_mandate_body({**core, "mandate_id": mandate_id, "approved_by": None})
    payload_json = _canonical_str(body)

    with closing(_connect(db_path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM mandates WHERE mandate_id = ?", (mandate_id,)).fetchone():
                raise ValueError("duplicate mandate_id")
            db.execute(
                """INSERT INTO mandates(
                    mandate_id, strategy_id, ir_sha256, allowed_patterns_json, risk_profile_json,
                    equity_krw, max_open_risk_krw, max_exploratory_open_risk_krw, max_total_exposure_krw,
                    state, approved_by, issued_at, expires_at, revoked_at, payload_json, signature_hex
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', NULL, ?, ?, NULL, ?, '')""",
                (
                    mandate_id, strategy_id, ir_sha256, patterns_json, profile_json,
                    spec["equity_krw"], spec["max_open_risk_krw"], spec["max_exploratory_open_risk_krw"],
                    spec["max_total_exposure_krw"], issued_at, expires_at, payload_json,
                ),
            )
            _append_audit(db, issued_at, "create_mandate", mandate_id, {"state": "draft", **body})
            row = _row_to_dict(db.execute("SELECT * FROM mandates WHERE mandate_id = ?", (mandate_id,)).fetchone())
    return {**row, "order_authorized": False}


def sign_mandate(db_path: Path, mandate_id: str, secret_key: bytes, *, approved_by: str, at: str) -> dict:
    """Sign a Strategy-Scoped Mandate draft with HMAC-SHA256."""
    init_ledger(db_path)
    key = _require_secret(secret_key)
    actor = _require_nonempty_str(approved_by, "approved_by")
    at_ts = timestamp(at)
    at_iso = at_ts.isoformat()

    with closing(_connect(db_path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = _row_to_dict(db.execute("SELECT * FROM mandates WHERE mandate_id = ?", (mandate_id,)).fetchone())
            if row is None:
                raise ValueError("unknown mandate_id")
            if row["state"] != "draft":
                raise ValueError(f"cannot sign mandate from state '{row['state']}'")
            if at_ts < timestamp(row["issued_at"]) or at_ts >= timestamp(row["expires_at"]):
                raise ValueError("mandate is outside its valid window")
            body = _signed_mandate_body({**row, "approved_by": actor})
            payload_json = _canonical_str(body)
            sig = _compute_hmac(key, body)
            db.execute(
                "UPDATE mandates SET state = 'approved', approved_by = ?, payload_json = ?, signature_hex = ? WHERE mandate_id = ?",
                (actor, payload_json, sig, mandate_id),
            )
            _append_audit(db, at_iso, "sign_mandate", mandate_id, {"state": "approved", "approved_by": actor, "signature_hex": sig})
            updated = _row_to_dict(db.execute("SELECT * FROM mandates WHERE mandate_id = ?", (mandate_id,)).fetchone())
    return {**updated, "order_authorized": False}


def revoke_mandate(db_path: Path, mandate_id: str, *, reason: str, actor: str, at: str) -> dict:
    """Revoke a Strategy-Scoped Mandate permanently."""
    init_ledger(db_path)
    why = _require_nonempty_str(reason, "reason")
    who = _require_nonempty_str(actor, "actor")
    at_iso = timestamp(at).isoformat()
    with closing(_connect(db_path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = _row_to_dict(db.execute("SELECT * FROM mandates WHERE mandate_id = ?", (mandate_id,)).fetchone())
            if row is None:
                raise ValueError("unknown mandate_id")
            if row["state"] == "revoked":
                return {**row, "order_authorized": False}
            db.execute(
                "UPDATE mandates SET state = 'revoked', revoked_at = COALESCE(revoked_at, ?) WHERE mandate_id = ?",
                (at_iso, mandate_id),
            )
            _append_audit(db, at_iso, "revoke_mandate", mandate_id, {"state": "revoked", "actor": who, "reason": why})
            updated = _row_to_dict(db.execute("SELECT * FROM mandates WHERE mandate_id = ?", (mandate_id,)).fetchone())
    return {**updated, "order_authorized": False}


def engage_session_lockout(db_path: Path, *, trading_day: str, reason: str, actor: str, at: str) -> dict:
    """Engage an irreversible same-day hard lockout for new entries on `trading_day`."""
    init_ledger(db_path)
    day = session(trading_day)
    why = _require_nonempty_str(reason, "reason")
    who = _require_nonempty_str(actor, "actor")
    at_iso = timestamp(at).isoformat()
    with closing(_connect(db_path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT OR REPLACE INTO session_lockouts(trading_day, reason, actor, engaged_at, active) VALUES (?, ?, ?, ?, 1)",
                (day, why, who, at_iso),
            )
            _append_audit(db, at_iso, "session_lockout_on", day, {"active": True, "reason": why, "actor": who})
    return {"trading_day": day, "active": True, "reason": why, "actor": who, "engaged_at": at_iso, "order_authorized": False}


def release_session_lockout(db_path: Path, *, trading_day: str, current_day: str, reason: str, actor: str, at: str) -> dict:
    """Release a prior trading day's lockout. Refuses same-day override (`HardLockoutError`)."""
    init_ledger(db_path)
    day = session(trading_day)
    cur = session(current_day)
    if cur <= day:
        raise HardLockoutError(f"cannot release session lockout for {day} on same/prior day {cur}")
    why = _require_nonempty_str(reason, "reason")
    who = _require_nonempty_str(actor, "actor")
    at_iso = timestamp(at).isoformat()
    with closing(_connect(db_path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT trading_day FROM session_lockouts WHERE trading_day = ?", (day,)).fetchone()
            if row is None:
                return {"trading_day": day, "active": False, "reason": "not_found", "order_authorized": False}
            db.execute("UPDATE session_lockouts SET active = 0 WHERE trading_day = ?", (day,))
            _append_audit(db, at_iso, "session_lockout_off", day, {"active": False, "reason": why, "actor": who, "current_day": cur})
    return {"trading_day": day, "active": False, "reason": why, "actor": who, "order_authorized": False}


def is_locked_out(db_path: Path, *, trading_day: str) -> dict:
    """Check whether `trading_day` has an active irreversible new-entry lockout."""
    day = session(trading_day)
    if not Path(db_path).is_file():
        return {"trading_day": day, "locked": False, "order_authorized": False}
    with closing(_connect(db_path, readonly=True)) as db:
        has_tbl = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='session_lockouts'").fetchone()
        if not has_tbl:
            return {"trading_day": day, "locked": False, "order_authorized": False}
        row = _row_to_dict(db.execute("SELECT * FROM session_lockouts WHERE trading_day = ? AND active = 1", (day,)).fetchone())
    return {
        "trading_day": day,
        "locked": row is not None,
        "reason": row["reason"] if row else None,
        "engaged_at": row["engaged_at"] if row else None,
        "order_authorized": False,
    }


def reserve_budget(
    db_path: Path,
    mandate_id: str,
    *,
    symbol: str,
    sector_group: str,
    open_risk_krw: int,
    exposure_krw: int,
    exploratory: bool = False,
    priority_mode: str = "batch_score",
    score: str = "0",
    at: str,
    expires_at: str,
) -> dict:
    """Atomically reserve open risk & exposure budget under an approved Strategy-Scoped Mandate."""
    init_ledger(db_path)
    if priority_mode not in _ALLOWED_RESERVATION_MODES:
        raise ValueError(f"invalid priority_mode: {priority_mode}")
    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
        raise ValueError("symbol must be a 6-character KRX symbol")
    if type(open_risk_krw) is not int or open_risk_krw <= 0:
        raise ValueError("open_risk_krw must be a positive integer")
    if type(exposure_krw) is not int or exposure_krw <= 0:
        raise ValueError("exposure_krw must be a positive integer")
    at_ts = timestamp(at)
    exp_ts = timestamp(expires_at)
    if exp_ts <= at_ts:
        raise ValueError("expires_at must follow at")
    at_iso = at_ts.isoformat()
    exp_iso = exp_ts.isoformat()
    res_id = hashlib.sha256(_canonical_bytes({
        "mandate_id": mandate_id, "symbol": symbol, "at": at_iso,
        "open_risk_krw": open_risk_krw, "exposure_krw": exposure_krw, "exploratory": bool(exploratory),
    })).hexdigest()

    with closing(_connect(db_path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            m = _row_to_dict(db.execute("SELECT * FROM mandates WHERE mandate_id = ?", (mandate_id,)).fetchone())
            if m is None or m["state"] not in {"approved", "active"}:
                return {"reserved": False, "reason": "mandate_not_active", "order_authorized": False}
            if at_ts >= timestamp(m["expires_at"]):
                return {"reserved": False, "reason": "mandate_expired", "order_authorized": False}
            day_str = at_ts.astimezone(KST).date().isoformat()
            if db.execute("SELECT 1 FROM session_lockouts WHERE trading_day = ? AND active = 1", (day_str,)).fetchone():
                return {"reserved": False, "reason": f"session_lockout_active:{day_str}", "order_authorized": False}
            rows = db.execute(
                "SELECT open_risk_krw, exposure_krw, exploratory, expires_at FROM budget_reservations WHERE mandate_id = ? AND state = 'reserved'",
                (mandate_id,),
            ).fetchall()
            used_r = 0
            used_exp_r = 0
            used_gross = 0
            for r in rows:
                if timestamp(r["expires_at"]) <= at_ts:
                    continue
                used_r += int(r["open_risk_krw"])
                used_gross += int(r["exposure_krw"])
                if r["exploratory"]:
                    used_exp_r += int(r["open_risk_krw"])
            if used_r + open_risk_krw > int(m["max_open_risk_krw"]):
                return {"reserved": False, "reason": "max_open_risk_exceeded", "order_authorized": False}
            if used_gross + exposure_krw > int(m["max_total_exposure_krw"]):
                return {"reserved": False, "reason": "max_total_exposure_exceeded", "order_authorized": False}
            if exploratory and used_exp_r + open_risk_krw > int(m["max_exploratory_open_risk_krw"]):
                return {"reserved": False, "reason": "max_exploratory_open_risk_exceeded", "order_authorized": False}
            db.execute(
                """INSERT INTO budget_reservations(
                    reservation_id, mandate_id, symbol, sector_group, priority_mode, score,
                    open_risk_krw, exposure_krw, exploratory, state, reserved_at, expires_at, released_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'reserved', ?, ?, NULL)""",
                (
                    res_id, mandate_id, symbol, str(sector_group or "unclassified"), priority_mode,
                    str(score), open_risk_krw, exposure_krw, 1 if exploratory else 0, at_iso, exp_iso,
                ),
            )
            _append_audit(
                db, at_iso, "reserve_budget", res_id,
                {"mandate_id": mandate_id, "symbol": symbol, "open_risk_krw": open_risk_krw, "exposure_krw": exposure_krw, "exploratory": bool(exploratory)},
            )
    return {
        "reserved": True,
        "reservation_id": res_id,
        "remaining_open_risk_krw": int(m["max_open_risk_krw"]) - (used_r + open_risk_krw),
        "remaining_exposure_krw": int(m["max_total_exposure_krw"]) - (used_gross + exposure_krw),
        "order_authorized": False,
    }


def release_reservation(db_path: Path, reservation_id: str, *, at: str) -> dict:
    """Release an existing budget reservation."""
    init_ledger(db_path)
    at_iso = timestamp(at).isoformat()
    with closing(_connect(db_path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = _row_to_dict(db.execute("SELECT * FROM budget_reservations WHERE reservation_id = ?", (reservation_id,)).fetchone())
            if row is None:
                raise ValueError("unknown reservation_id")
            if row["state"] == "released":
                return {**row, "order_authorized": False}
            db.execute(
                "UPDATE budget_reservations SET state = 'released', released_at = ? WHERE reservation_id = ?",
                (at_iso, reservation_id),
            )
            _append_audit(db, at_iso, "release_reservation", reservation_id, {"state": "released"})
            updated = _row_to_dict(db.execute("SELECT * FROM budget_reservations WHERE reservation_id = ?", (reservation_id,)).fetchone())
    return {**updated, "order_authorized": False}


def allocate_candidates_by_policy(
    db_path: Path,
    mandate_id: str,
    candidates: list[dict],
    *,
    mode: str,
    at: str,
    expires_at: str,
) -> dict:
    """Allocate competing candidates under CIO priority rules (`batch_score` vs `intraday_fcfs`)."""
    if mode not in _ALLOWED_RESERVATION_MODES:
        raise ValueError(f"invalid allocation mode: {mode}")
    if not isinstance(candidates, list):
        raise ValueError("candidates must be a list")

    cio_required = [c for c in candidates if c.get("requires_cio_judgment") is True]
    quant_pool = [c for c in candidates if c.get("requires_cio_judgment") is not True]

    if mode == "batch_score":
        # Flag exact score ties for CIO judgment instead of silently picking arbitrarily.
        score_counts: dict[Decimal, int] = {}
        for c in quant_pool:
            sc = Decimal(str(c.get("score", "0")))
            score_counts[sc] = score_counts.get(sc, 0) + 1
        tied_scores = {sc for sc, cnt in score_counts.items() if cnt > 1}
        tied = [c for c in quant_pool if Decimal(str(c.get("score", "0"))) in tied_scores]
        if tied:
            cio_required.extend(tied)
            quant_pool = [c for c in quant_pool if Decimal(str(c.get("score", "0"))) not in tied_scores]
        ordered = sorted(quant_pool, key=lambda c: (-Decimal(str(c.get("score", "0"))), str(c.get("symbol", ""))))
    else:
        ordered = sorted(quant_pool, key=lambda c: (timestamp(c["triggered_at"]), str(c.get("symbol", ""))))

    allocated: list[dict] = []
    deferred: list[dict] = []
    for item in ordered:
        res = reserve_budget(
            db_path,
            mandate_id,
            symbol=item["symbol"],
            sector_group=item.get("sector_group", "unclassified"),
            open_risk_krw=int(item["open_risk_krw"]),
            exposure_krw=int(item["exposure_krw"]),
            exploratory=bool(item.get("exploratory", False)),
            priority_mode=mode,
            score=str(item.get("score", "0")),
            at=at,
            expires_at=expires_at,
        )
        if res["reserved"]:
            allocated.append({**item, "reservation_id": res["reservation_id"]})
        else:
            deferred.append({**item, "reason": res["reason"]})

    return {
        "mode": mode,
        "allocated": allocated,
        "deferred": deferred,
        "cio_selection_required": cio_required,
        "order_authorized": False,
    }


def authorize_mandate_intent(
    db_path: Path,
    secret_key: bytes,
    intent: dict,
    *,
    at: str,
) -> dict:
    """Authorize an intent against an HMAC-signed Strategy-Scoped Mandate (checks kill-switch & lockout)."""
    def _deny(reason: str) -> dict:
        return {
            "authorized": False,
            "reason": reason,
            "gate_mode": "offline_mandate_verification",
            "order_authorized": False,
        }

    key = _require_secret(secret_key)
    if not isinstance(intent, dict):
        return _deny("invalid_intent_object")
    at_ts = timestamp(at)
    chain = verify_chain(db_path, key)
    if not chain["valid"]:
        return _deny(f"ledger_integrity_failed:{chain['reason']}")

    mandate_id = intent.get("mandate_id")
    symbol = intent.get("symbol")
    side = intent.get("side")
    pattern_id = intent.get("pattern_id")
    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
        return _deny("invalid_symbol")
    if side not in _ALLOWED_SIDES:
        return _deny("invalid_side")

    with closing(_connect(db_path, readonly=True)) as db:
        kills = db.execute(
            "SELECT scope FROM kill_switches WHERE active = 1 AND scope IN ('global', ?)",
            (symbol,),
        ).fetchall()
        if kills:
            return _deny("kill_switch_active:" + ",".join(sorted(k["scope"] for k in kills)))
        if side == "buy":
            day_str = at_ts.astimezone(KST).date().isoformat()
            if db.execute("SELECT 1 FROM session_lockouts WHERE trading_day = ? AND active = 1", (day_str,)).fetchone():
                return _deny(f"session_lockout_active:{day_str}")

        m = _row_to_dict(db.execute("SELECT * FROM mandates WHERE mandate_id = ?", (mandate_id,)).fetchone())
        if m is None:
            return _deny("mandate_not_found")
        if m["revoked_at"] is not None or m["state"] == "revoked":
            return _deny("mandate_revoked")
        if m["state"] not in {"approved", "active"}:
            return _deny(f"mandate_state_not_executable:{m['state']}")
        body = _signed_mandate_body(m)
        if not hmac.compare_digest(_compute_hmac(key, body), m["signature_hex"]):
            return _deny("invalid_mandate_hmac")
        if at_ts < timestamp(m["issued_at"]):
            return _deny("mandate_not_yet_effective")
        if at_ts >= timestamp(m["expires_at"]):
            return _deny("mandate_expired")
        if intent.get("ir_sha256") != m["ir_sha256"]:
            return _deny("ir_sha256_mismatch")
        allowed_patterns = set(json.loads(m["allowed_patterns_json"]))
        if side == "buy" and pattern_id not in allowed_patterns:
            return _deny(f"pattern_not_allowed:{pattern_id}")

    return {
        "authorized": True,
        "reason": "ok",
        "mandate_id": mandate_id,
        "gate_mode": "offline_mandate_verification",
        "order_authorized": False,
    }
