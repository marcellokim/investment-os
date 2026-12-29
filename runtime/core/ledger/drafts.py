"""Single-approval draft lifecycle, validation, signing, revocation, and intent authorization."""

from __future__ import annotations

from runtime.core.ledger.schema import _canonical_bytes, _canonical_str

import hashlib
import hmac
from datetime import datetime

from contextlib import closing
from decimal import Decimal
import json
from pathlib import Path
from typing import Any

from runtime.core.common import DIGEST, KST, SYMBOL, session, timestamp
from runtime.core.ledger.schema import (
    init_ledger,
    _ALLOWED_SIDES,
    _ALLOWED_STATES,
    _append_audit,
    _compute_hmac,
    _connect,
    _positive_dec_str,
    _require_nonempty_str,
    _require_secret,
    _row_to_dict,
    _signed_body_from_values,
)
from runtime.core.ledger.audit import verify_chain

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
