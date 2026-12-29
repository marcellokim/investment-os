"""Position sizing, plan-draft assembly, spec validation, and artifact persistence."""

from __future__ import annotations

from decimal import Context, localcontext

from datetime import time as clock_time
import json
from runtime.core.mnf_rules import size_long_plan

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from runtime.core import mnf_operations as mnf
from runtime.core import mnf_rules, scenario_ir
from runtime.core.common import SYMBOL, locked, now, numeric, session, timestamp, write
from runtime.ops.mnf_prep.survey import (
    _ACTIONS,
    _BASIS,
    _CONDITION_STATES,
    _DRAFT_MODES,
    _DRAFT_SPEC_FIELDS,
    _FINALITIES,
    _FREEZE_ACTIVE_CANDIDATE_FIELDS,
    _FREEZE_BASE_CANDIDATE_FIELDS,
    _GRADE_TO_PERMISSION,
    _OPS,
    _PERMISSIONS,
    _PREP_ARTIFACT_KINDS,
    _PREP_PASSES,
)

def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_session_info(session_info):
    if not isinstance(session_info, dict):
        raise ValueError("session_info must be an object")
    day = session(session_info["date"])
    if not _text(session_info.get("source")) or not _text(session_info.get("venue")):
        raise ValueError("session_info requires non-empty source and venue")
    prev_close = timestamp(session_info["previous_close"])
    opening = timestamp(session_info["open"])
    closing = timestamp(session_info["close"])
    if (not prev_close.date() < opening.date() == closing.date()
            or opening.date().isoformat() != day or opening >= closing):
        raise ValueError("calendar must give the preceding close and this session's open/close")
    return prev_close, opening, closing


def _validate_market(market):
    if not isinstance(market, dict) or not _text(market.get("context")):
        raise ValueError("market requires an object with non-empty context")
    permission = market.get("permission")
    groups = market.get("groups")
    if permission not in _PERMISSIONS or not isinstance(groups, list) or not all(_text(item) for item in groups):
        raise ValueError("invalid market permission or permitted groups")
    if permission == "selective" and not groups:
        raise ValueError("selective permission requires named groups")
    if "grade" in market and _GRADE_TO_PERMISSION.get(market["grade"]) != permission:
        raise ValueError("market grade does not match the recorded permission")


def _validate_evidence(evidence, *, now_ts):
    if not isinstance(evidence, dict) or not _text(evidence.get("source")):
        raise ValueError("evidence must be an object with a non-empty source")
    if "at" not in evidence or "available_at" not in evidence:
        raise ValueError("evidence requires at and available_at timestamps")
    obs_at = timestamp(evidence["at"])
    avail_at = timestamp(evidence["available_at"])
    if evidence.get("finality") not in _FINALITIES or obs_at > avail_at or avail_at > now_ts:
        raise ValueError("invalid evidence finality or timestamps")
    if "fresh_until" in evidence and timestamp(evidence["fresh_until"]) <= avail_at:
        raise ValueError("freshness must extend beyond availability")
    return obs_at, avail_at


def _validate_condition(condition, label):
    if (not isinstance(condition, dict) or condition.get("basis") not in _BASIS
            or condition.get("op") not in _OPS
            or not numeric(condition.get("price")) or not 0 < condition["price"] < 10**13):
        raise ValueError(f"invalid {label} condition")


def _validate_holdings(rows):
    if not isinstance(rows, (list, tuple)):
        raise ValueError("holdings must be a list of objects")
    normalized = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("symbol"), str) or not SYMBOL.fullmatch(row["symbol"]):
            raise ValueError("holdings entries require a six-digit symbol")
        if not _text(row.get("thesis")) or not _text(row.get("invalidation")):
            raise ValueError("holdings entries require non-empty thesis and invalidation")
        conditions = row.get("conditions")
        if not isinstance(conditions, list) or not conditions:
            raise ValueError("a held scenario requires ordered protection conditions")
        copied_conditions = []
        for cond in conditions:
            _validate_condition(cond, "held protection")
            if cond.get("action") not in _ACTIONS or not _text(cond.get("reason")):
                raise ValueError("invalid held protection action or reason")
            copied_conditions.append(dict(cond))
        normalized.append({**row, "conditions": copied_conditions})
    return normalized


def _validate_symbol_rows(rows, label, *, expected_role=None, required_fields=()):
    if not isinstance(rows, (list, tuple)):
        raise ValueError(f"{label} must be a list of objects")
    normalized = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("symbol"), str) or not SYMBOL.fullmatch(row["symbol"]):
            raise ValueError(f"{label} entries require a six-digit symbol")
        if "requires_attention" in row and type(row["requires_attention"]) is not bool:
            raise ValueError(f"{label} requires_attention must be a boolean")
        for req_field in required_fields:
            if not _text(row.get(req_field)):
                raise ValueError(f"{label} entries require non-empty {req_field}")
        if expected_role is not None:
            role = row.get("role")
            if role is not None and role != expected_role:
                raise ValueError(f"{label} entries must have role '{expected_role}'")
            normalized.append({**row, "role": expected_role, "requires_attention": row.get("requires_attention", False)})
        else:
            normalized.append(dict(row))
    return normalized


def _validate_technique(technique):
    if technique is None:
        return None
    req_axes = ("family", "reference_zone", "trigger_type", "management")
    if not isinstance(technique, dict) or set(technique) != set(req_axes):
        raise ValueError("entry technique requires family, reference_zone, trigger_type and management")
    if not all(_text(technique.get(axis)) for axis in req_axes):
        raise ValueError("entry technique axes must be non-empty text")
    return {axis: technique[axis].strip() for axis in req_axes}


def _validate_monitoring(monitoring):
    if monitoring is None:
        return None
    if not isinstance(monitoring, dict):
        raise ValueError("monitoring must be an object")
    copied = dict(monitoring)
    if "interval_minutes" in copied:
        iv = copied["interval_minutes"]
        if type(iv) is not int or not 5 <= iv <= 60:
            raise ValueError("monitoring interval_minutes must be an integer in [5, 60]")
    for key in ("afternoon_risk_at", "overnight_risk_at"):
        if key in copied:
            raw = copied[key]
            if not isinstance(raw, str):
                raise ValueError(f"monitoring {key} must be HH:MM")
            parsed_t = clock_time.fromisoformat(raw)
            if parsed_t.tzinfo is not None or parsed_t.second or parsed_t.isoformat(timespec="minutes") != raw:
                raise ValueError(f"monitoring {key} must be HH:MM")
    return copied


def _validate_confirmed_close(observation, *, prev_close, plan_avail, now_ts):
    if not isinstance(observation, dict):
        raise ValueError("confirmed_close must be an object")
    obs_at, obs_avail = _validate_evidence(observation.get("evidence"), now_ts=now_ts)
    state = observation.get("state")
    if state not in _CONDITION_STATES or observation.get("basis") not in _BASIS or not _text(observation.get("venue")):
        raise ValueError("invalid confirmed_close state, basis or venue")
    px = observation.get("price")
    if state == "traded" and not (numeric(px) and 0 < px < 10**13):
        raise ValueError("confirmed_close traded observation requires a valid price")
    if state != "traded" and px is not None:
        raise ValueError("non-traded confirmed_close observation cannot carry a price")
    if obs_at != prev_close or obs_avail > plan_avail:
        raise ValueError("confirmed_close must match previous_close and precede plan availability")
    return {**observation, "evidence": dict(observation["evidence"])}


def build_plan_draft(
    *,
    session_info,
    market,
    sectors,
    candidate=None,
    entry_params=None,
    risk_spec=None,
    holdings=(),
    observe=(),
    excluded=(),
    prohibitions=("계획 밖 추격 매수 금지", "근거 없는 손절 유예 금지"),
    prepared_by="Investment OS AI draft",
    evidence=None,
    mode="forward",
    no_entry_reason=None,
    technique=None,
    opening_confirm_after_minutes=None,
    monitoring=None,
    structural_constraints=None,
    clock=now,
):
    """Assemble an unapproved, freeze-compatible Stage-1 MNF plan draft with exact risk sizing."""
    if not isinstance(mode, str) or mode not in _DRAFT_MODES:
        raise ValueError("invalid plan draft mode")
    if not _text(prepared_by) or not _text(sectors):
        raise ValueError("prepared_by and sectors must be non-empty text")
    prev_close, opening, closing = _validate_session_info(session_info)
    _validate_market(market)
    if not isinstance(prohibitions, (list, tuple)) or not all(_text(item) for item in prohibitions):
        raise ValueError("prohibitions must be a sequence of non-empty strings")
    validated_monitoring = _validate_monitoring(monitoring)
    if structural_constraints is not None:
        if not isinstance(structural_constraints, (list, tuple)) or not all(
            isinstance(item, (str, dict)) for item in structural_constraints
        ):
            raise ValueError("structural_constraints must be a list of strings or objects")

    holding_rows = _validate_holdings(holdings)
    observe_rows = _validate_symbol_rows(
        observe, "observe", expected_role="observe", required_fields=_FREEZE_BASE_CANDIDATE_FIELDS
    )
    excluded_rows = _validate_symbol_rows(
        excluded, "excluded", expected_role="excluded", required_fields=_FREEZE_BASE_CANDIDATE_FIELDS
    )

    now_ts = timestamp(clock())
    if evidence is not None:
        _, plan_avail = _validate_evidence(evidence, now_ts=now_ts)
        if not prev_close <= plan_avail < opening:
            raise ValueError("plan evidence must lie between previous_close and open")
        plan_evidence = dict(evidence)
    else:
        if mode == "forward" and now_ts >= opening:
            raise ValueError("forward plan draft must be prepared before session opening")
        avail = min(now_ts, opening - timedelta(seconds=1))
        if avail < prev_close:
            raise ValueError("explicit evidence required before previous_close")
        plan_avail = avail
        stamp = avail.isoformat()
        plan_evidence = {
            "source": "Investment OS AI plan draft",
            "at": stamp,
            "available_at": stamp,
            "finality": "final",
        }

    # Branch A: entry: null (cash/hold-only plan)
    if candidate is None:
        if entry_params is not None or risk_spec is not None:
            raise ValueError("cash/hold-only plan requires entry_params=None and risk_spec=None when candidate is None")
        if not _text(no_entry_reason):
            raise ValueError("no_entry_reason is required when candidate is None")
        all_candidates = [*observe_rows, *excluded_rows]
        seen_symbols = [row["symbol"] for row in [*holding_rows, *all_candidates]]
        if len(set(seen_symbols)) != len(seen_symbols):
            raise ValueError("a symbol may have only one role in a drafted session plan")
        watchlist_limit = max(len([row for row in all_candidates if row.get("role") != "excluded"]), 1)
        if watchlist_limit > 100:
            raise ValueError("day watchlist exceeds its declared capacity")
        plan = {
            "mode": mode,
            "session": dict(session_info),
            "evidence": plan_evidence,
            "prepared_by": prepared_by,
            "market": {**market, "groups": list(market["groups"])},
            "sectors": sectors,
            "holdings": holding_rows,
            "candidates": all_candidates,
            "watchlist_limit": watchlist_limit,
            "prohibitions": list(prohibitions),
            "entry": None,
            "no_entry_reason": no_entry_reason,
        }
        if validated_monitoring is not None:
            plan["monitoring"] = validated_monitoring
        if structural_constraints is not None:
            plan["structural_constraints"] = list(structural_constraints)
        json.dumps(plan, allow_nan=False)
        return {
            "status": "draft_unapproved",
            "review_status": "unreviewed",
            "order_authorized": False,
            "execution_mode": "cash_or_holdings_only",
            "sizing": None,
            "plan": plan,
            "needs_cio_approval": [
                "verify_market_permission_and_sector_groups",
                "verify_event_and_disclosure_risk",
                "freeze_linked_scenario_markdown_and_hash",
            ],
        }

    # Branch B: active entry candidate draft
    if market["permission"] in {"denied", "unknown"}:
        raise ValueError("cannot draft an active entry when market permission is denied or unknown")
    if not isinstance(candidate, dict) or not isinstance(candidate.get("symbol"), str) or not SYMBOL.fullmatch(candidate["symbol"]):
        raise ValueError("candidate requires a six-digit symbol")
    for req_field in _FREEZE_ACTIVE_CANDIDATE_FIELDS:
        if not _text(candidate.get(req_field)):
            raise ValueError(f"active candidate missing freeze-required field: {req_field}")
    if market["permission"] == "selective" and candidate["group"] not in market["groups"]:
        raise ValueError("active candidate group is outside selective market groups")
    req_attn = candidate.get("requires_attention", False)
    if type(req_attn) is not bool:
        raise ValueError("candidate requires_attention must be a boolean")
    if req_attn:
        raise ValueError("active candidate cannot require attention during working hours")
    if (candidate.get("role") == "excluded"
            or candidate.get("disposition") in {"screened_out", "insufficient_data", "unavailable"}
            or bool(candidate.get("forced_exclusions"))):
        raise ValueError("candidate is excluded or ineligible for an active entry plan")
    if not isinstance(entry_params, dict):
        raise ValueError("entry_params must be an object")
    if risk_spec is None:
        raise ValueError("risk_spec is required for an active entry draft")
    for req_key in ("hypothesis", "invalidation", "first_check_at", "expires_at", "branches"):
        if req_key not in entry_params:
            raise ValueError(f"entry_params missing required field: {req_key}")
    if not _text(entry_params["hypothesis"]) or not _text(entry_params["invalidation"]):
        raise ValueError("entry_params hypothesis and invalidation must be non-empty text")
    branches = entry_params["branches"]
    if (not isinstance(branches, dict) or set(branches) != {"expected", "stronger", "different"}
            or not all(_text(branches[k]) for k in branches)):
        raise ValueError("entry_params branches must provide expected, stronger and different text")
    start = timestamp(entry_params["first_check_at"])
    expires = timestamp(entry_params["expires_at"])
    if not opening <= start < expires <= closing:
        raise ValueError("entry window must lie inside the session")

    manual_required = entry_params.get("manual_required", False)
    if type(manual_required) is not bool:
        raise ValueError("manual_required must be a boolean")
    validated_technique = _validate_technique(entry_params.get("technique", technique))
    settle_mins = entry_params.get("opening_confirm_after_minutes", opening_confirm_after_minutes)
    if settle_mins is not None and (type(settle_mins) is not int or not 1 <= settle_mins <= 30):
        raise ValueError("opening_confirm_after_minutes must be an integer in [1, 30]")

    active_row = {**candidate, "role": "active", "requires_attention": False}
    all_candidates = [active_row, *observe_rows, *excluded_rows]
    seen_symbols = [row["symbol"] for row in [*holding_rows, *all_candidates]]
    if len(set(seen_symbols)) != len(seen_symbols):
        raise ValueError("a symbol may have only one role in a drafted session plan")
    watchlist_limit = max(len([row for row in all_candidates if row.get("role") != "excluded"]), 1)
    if watchlist_limit > 100:
        raise ValueError("day watchlist exceeds its declared capacity")

    if "confirmation" in entry_params and entry_params["confirmation"] is not None:
        _validate_condition(entry_params["confirmation"], "entry confirmation")
        confirmation = dict(entry_params["confirmation"])
    else:
        confirmation = None

    confirmed_close = None
    entry_price_basis = None
    if confirmation is not None and confirmation["basis"] == "close":
        confirmed_close = _validate_confirmed_close(
            entry_params.get("confirmed_close"),
            prev_close=prev_close,
            plan_avail=plan_avail,
            now_ts=now_ts,
        )
        basis_next = entry_params.get("entry_price_basis")
        if basis_next not in {"open", "last"}:
            raise ValueError("close-basis confirmation requires entry_price_basis 'open' or 'last'")
        entry_price_basis = basis_next
    else:
        if "confirmed_close" in entry_params and entry_params["confirmed_close"] is not None:
            confirmed_close = _validate_confirmed_close(
                entry_params["confirmed_close"],
                prev_close=prev_close,
                plan_avail=plan_avail,
                now_ts=now_ts,
            )
        if "entry_price_basis" in entry_params and entry_params["entry_price_basis"] is not None:
            if entry_params["entry_price_basis"] not in {"open", "last"}:
                raise ValueError("entry_price_basis must be 'open' or 'last'")
            entry_price_basis = entry_params["entry_price_basis"]

    sizing = size_long_plan(risk_spec)
    if sizing["status"] != "sized":
        return {
            "status": "zero_capacity",
            "review_status": "unreviewed",
            "order_authorized": False,
            "sizing": sizing,
            "plan": None,
            "needs_cio_approval": ["risk_budget_or_exposure_capacity_exhausted"],
        }

    if confirmation is None:
        trigger_dec = Decimal(str(risk_spec["trigger"]))
        if not (Decimal(0) < trigger_dec < Decimal(10**13)):
            raise ValueError("trigger price out of freeze-compatible numeric range")
        trigger_num = int(trigger_dec) if trigger_dec == trigger_dec.to_integral_value() else float(trigger_dec)
        if not numeric(trigger_num) or Decimal(str(trigger_num)) != trigger_dec or not 0 < trigger_num < 10**13:
            raise ValueError("trigger price cannot be represented exactly without Decimal drift")
        confirmation = {
            "basis": "last",
            "op": "ge",
            "price": trigger_num,
        }

    with localcontext(Context(prec=38)):
        conf_dec = Decimal(str(confirmation["price"]))
        protect_dec = Decimal(sizing["risk"]["protect"])
        cap_dec = Decimal(sizing["risk"]["cap"])
        target_dec = Decimal(sizing["risk"]["target"])
        if not (protect_dec < conf_dec <= cap_dec < target_dec):
            raise ValueError("entry confirmation price must satisfy protect < confirmation.price <= cap < target")

    entry = {
        "symbol": candidate["symbol"],
        "hypothesis": entry_params["hypothesis"],
        "invalidation": entry_params["invalidation"],
        "manual_required": manual_required,
        "first_check_at": entry_params["first_check_at"],
        "expires_at": entry_params["expires_at"],
        "confirmation": confirmation,
        "branches": dict(branches),
        "risk": sizing["risk"],
    }
    if confirmed_close is not None:
        entry["confirmed_close"] = confirmed_close
    if entry_price_basis is not None:
        entry["entry_price_basis"] = entry_price_basis
    if validated_technique is not None:
        entry["technique"] = validated_technique
    if settle_mins is not None:
        entry["opening_confirm_after_minutes"] = settle_mins

    plan = {
        "mode": mode,
        "session": dict(session_info),
        "evidence": plan_evidence,
        "prepared_by": prepared_by,
        "market": {**market, "groups": list(market["groups"])},
        "sectors": sectors,
        "holdings": holding_rows,
        "candidates": all_candidates,
        "watchlist_limit": watchlist_limit,
        "prohibitions": list(prohibitions),
        "entry": entry,
    }
    if validated_monitoring is not None:
        plan["monitoring"] = validated_monitoring
    if structural_constraints is not None:
        plan["structural_constraints"] = list(structural_constraints)
    json.dumps(plan, allow_nan=False)
    return {
        "status": "draft_unapproved",
        "review_status": "unreviewed",
        "order_authorized": False,
        "execution_mode": "pre_open_reconfirm_required" if manual_required else "auto_condition_check_after_cio_freeze",
        "sizing": sizing,
        "plan": plan,
        "needs_cio_approval": [
            "verify_market_permission_and_sector_groups",
            "verify_event_and_disclosure_risk",
            "freeze_linked_scenario_markdown_and_hash",
            "approve_symbol_trading_day_and_risk_budget",
        ],
    }


def draft_plan_from_spec(spec, *, clock=now):
    """Validate a JSON draft specification object and build an unapproved Stage-1 plan draft."""
    if not isinstance(spec, dict):
        raise ValueError("plan draft specification must be an object")
    unknown = set(spec) - _DRAFT_SPEC_FIELDS
    if unknown:
        raise ValueError(f"unknown plan draft field(s): {', '.join(sorted(unknown))}")
    if "session_info" in spec and "session" in spec:
        raise ValueError("provide session_info or session, not both")
    session_info = spec["session_info"] if "session_info" in spec else spec.get("session")
    if session_info is None:
        raise ValueError("plan draft missing required field: session_info")
    for key in ("market", "sectors"):
        if key not in spec:
            raise ValueError(f"plan draft missing required field: {key}")
    is_cash_only = ("candidate" in spec and spec["candidate"] is None) or (
        "candidate" not in spec and "no_entry_reason" in spec
    )
    if not is_cash_only:
        for key in ("candidate", "entry_params", "risk_spec"):
            if key not in spec:
                raise ValueError(f"plan draft missing required field: {key}")
    kwargs = {
        "session_info": session_info,
        "market": spec["market"],
        "sectors": spec["sectors"],
        "candidate": spec.get("candidate"),
        "entry_params": spec.get("entry_params"),
        "risk_spec": spec.get("risk_spec"),
        "clock": clock,
    }
    for key in (
        "holdings", "observe", "excluded", "prohibitions", "prepared_by", "evidence", "mode",
        "no_entry_reason", "technique", "opening_confirm_after_minutes", "monitoring", "structural_constraints",
    ):
        if key in spec:
            kwargs[key] = spec[key]
    return build_plan_draft(**kwargs)


def save_prep_artifact(root, day, kind, payload):
    """Persist a precomputed read-only Stage-1 prep JSON artifact for non-blocking gateway access."""
    day_iso = session(day)
    if kind not in _PREP_ARTIFACT_KINDS:
        raise ValueError(f"invalid prep artifact kind: {kind}")
    if not isinstance(payload, dict) or payload.get("order_authorized") is not False:
        raise ValueError("prep artifact requires an object with order_authorized=False")
    json.dumps(payload, allow_nan=False)
    prep_dir = Path(root) / "mnf" / "prep" / day_iso
    with locked(prep_dir):
        target = prep_dir / f"{kind}.json"
        write(target, payload)
    return target


def draft_ir_from_spec(spec):
    """Build and validate a canonical Executable Scenario IR document from a user spec."""
    return scenario_ir.validate_ir(spec)
