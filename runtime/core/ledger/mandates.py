"""Autonomous mandate lifecycle, session lockout, budget reservation, and policy allocation."""

from __future__ import annotations

from runtime.core.ledger.schema import HardLockoutError, KST, _ALLOWED_SIDES, _canonical_bytes, _canonical_str

import hashlib
import hmac
from datetime import datetime

from contextlib import closing
from decimal import Decimal
import json
from pathlib import Path
from typing import Any

from runtime.core.common import DIGEST, SYMBOL, session, timestamp
from runtime.core.ledger.audit import verify_chain
from runtime.core.ledger.schema import (
    init_ledger,
    _ALLOWED_RESERVATION_MODES,
    _append_audit,
    _compute_hmac,
    _connect,
    _require_nonempty_str,
    _require_secret,
    _row_to_dict,
    _signed_mandate_body,
)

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
