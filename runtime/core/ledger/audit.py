"""Kill-switch controls and tamper-evident HMAC/hash-chain verification."""

from __future__ import annotations

import sqlite3
from runtime.core.common import SYMBOL
from runtime.core.ledger.schema import _canonical_str, _row_to_dict

import hashlib
from datetime import datetime

from contextlib import closing
from decimal import Decimal
import hmac
import json
from pathlib import Path
from typing import Any

from runtime.core.common import timestamp
from runtime.core.ledger.schema import (
    init_ledger,
    _ALLOWED_RESERVATION_MODES,
    _ALLOWED_SIDES,
    _ALLOWED_STATES,
    _GENESIS_HASH,
    _append_audit,
    _compute_chain_hash,
    _compute_hmac,
    _connect,
    _require_nonempty_str,
    _require_secret,
    _signed_body_from_values,
    _signed_mandate_body,
)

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
