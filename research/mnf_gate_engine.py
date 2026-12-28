"""Production MNF v1.0.0 3-route / 14-gate / 16-state dispatcher (pure stdlib).

Supports two explicit evaluation modes:
- `canonical_v1`: exact bit-for-bit match with Aside `MNF_rules.json` 57 test vectors.
- `innovative_v2`: preserves hard blocks for physical missing/stale data, while allowing
  declared qualitative ambiguity to route into `REVIEW_EXPLORATORY_RISK` (0.25R cap).

Always returns non-order advisory decisions (`order_authorized: False`).
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
from typing import Any

DEFAULT_RULES_PATH = Path(__file__).resolve().parent / "investor-methods" / "mnf-spec-v1" / "MNF_rules.json"
_ALLOWED_MODES = frozenset({"canonical_v1", "innovative_v2"})
_SIZING_FIELDS = (
    "entry",
    "invalidation",
    "estimated_cost",
    "modeled_slippage",
    "risk_budget",
    "exposure_cap_qty",
    "liquidity_cap_qty",
)


def load_canonical_rules(path: Path | None = None) -> dict[str, Any]:
    """Load canonical MNF_rules.json contract specification."""
    target = DEFAULT_RULES_PATH if path is None else Path(path)
    return json.loads(target.read_text(encoding="utf-8"))


def _check_bool_field(val: Any) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    return "invalid"


def _parse_exploratory_multiplier(raw: Any) -> Decimal:
    if raw is None:
        return Decimal("0.25")
    if isinstance(raw, bool):
        raise ValueError("exploratory_multiplier cannot be boolean")
    try:
        dec = Decimal(str(raw))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("invalid exploratory_multiplier") from exc
    if not dec.is_finite() or not (Decimal(0) < dec <= Decimal(1)):
        raise ValueError("exploratory_multiplier must lie in (0, 1]")
    return dec


def _qualitative_fields(payload: dict[str, Any]) -> frozenset[str]:
    raw = payload.get("qualitative_unknown_fields")
    if not isinstance(raw, (list, tuple, set, frozenset)):
        return frozenset()
    return frozenset(item for item in raw if isinstance(item, str))


def _can_route_exploratory(
    route_name: str,
    payload: dict[str, Any],
    null_fields: list[str],
    *,
    mode: str,
) -> bool:
    if mode != "innovative_v2" or route_name not in {"new_risk", "add_risk"} or not null_fields:
        return False
    if payload.get("allow_exploratory", True) is not True:
        return False
    if payload.get("exploratory_budget_available", True) is not True:
        return False
    qual_fields = _qualitative_fields(payload)
    return all(field in qual_fields for field in null_fields)


def _eval_require_all(
    gate: dict[str, Any],
    payload: dict[str, Any],
    *,
    route_name: str,
    mode: str,
) -> tuple[str | None, bool, list[str]]:
    null_fields: list[str] = []
    has_false = False
    for field in gate["required"]:
        if field not in payload:
            null_fields.append(field)
            continue
        cls = _check_bool_field(payload[field])
        if cls == "invalid":
            return "REJECT_INPUT", False, null_fields
        if cls == "false":
            has_false = True
        elif cls == "null":
            null_fields.append(field)
    if has_false:
        return gate["on_false"], False, null_fields
    if null_fields:
        if _can_route_exploratory(route_name, payload, null_fields, mode=mode):
            return None, True, null_fields
        return gate["on_unknown"], False, null_fields
    return None, False, null_fields


def _eval_pattern_require_all(
    gate: dict[str, Any],
    patterns_by_id: dict[str, dict[str, Any]],
    payload: dict[str, Any],
    *,
    route_name: str,
    mode: str,
) -> tuple[str | None, bool, list[str]]:
    pid = payload.get("pattern_id")
    if not isinstance(pid, str) or pid not in patterns_by_id:
        return gate["on_unknown"], False, ["pattern_id"]

    enabled_cls = _check_bool_field(payload.get("enabled"))
    if enabled_cls == "invalid":
        return "REJECT_INPUT", False, []
    if enabled_cls == "false":
        return gate["on_disabled"], False, []
    if enabled_cls == "null":
        return gate["on_unknown"], False, ["enabled"]

    pattern = patterns_by_id[pid]
    return _eval_require_all(
        {
            "required": pattern["required"],
            "on_false": gate["on_false"],
            "on_unknown": gate["on_unknown"],
        },
        payload,
        route_name=route_name,
        mode=mode,
    )


def _eval_position_size(
    gate: dict[str, Any],
    payload: dict[str, Any],
    *,
    mode: str,
    exploratory: bool,
) -> Any:
    vals: dict[str, int] = {}
    for name in _SIZING_FIELDS:
        if name not in payload or payload[name] is None:
            return gate["on_missing"]
        raw = payload[name]
        if isinstance(raw, bool) or not isinstance(raw, int):
            return gate["on_invalid"]
        vals[name] = raw

    if (
        vals["entry"] <= vals["invalidation"]
        or vals["invalidation"] <= 0
        or vals["estimated_cost"] < 0
        or vals["modeled_slippage"] < 0
        or vals["risk_budget"] < 0
        or vals["exposure_cap_qty"] < 0
        or vals["liquidity_cap_qty"] < 0
    ):
        return gate["on_invalid"]

    unit_risk = (
        vals["entry"]
        - vals["invalidation"]
        + vals["estimated_cost"]
        + vals["modeled_slippage"]
    )
    if unit_risk <= 0:
        return gate["on_invalid"]

    effective_budget = vals["risk_budget"]
    if exploratory:
        try:
            mult = _parse_exploratory_multiplier(payload.get("exploratory_multiplier"))
        except ValueError:
            return gate["on_invalid"]
        effective_budget = int(Decimal(effective_budget) * mult)

    risk_qty = effective_budget // unit_risk
    caps = [risk_qty, vals["exposure_cap_qty"], vals["liquidity_cap_qty"]]

    if mode == "innovative_v2" and "vol_target_cap_qty" in payload and payload["vol_target_cap_qty"] is not None:
        vt_cap = payload["vol_target_cap_qty"]
        if isinstance(vt_cap, bool) or not isinstance(vt_cap, int) or vt_cap < 0:
            return gate["on_invalid"]
        caps.append(vt_cap)

    qty = min(caps)
    if qty <= 0:
        return gate["on_zero"]
    label = "REVIEW_EXPLORATORY_RISK" if exploratory else gate["on_positive"]
    return [label, qty]


def _run_route(
    rules_spec: dict[str, Any],
    route_name: str,
    payload: dict[str, Any],
    *,
    mode: str,
    exploratory: bool,
    trace: list[dict[str, Any]],
) -> tuple[Any, bool]:
    if mode not in _ALLOWED_MODES:
        raise ValueError(f"unsupported gate engine mode: {mode}")
    if route_name not in rules_spec["routes"]:
        return "REJECT_INPUT", exploratory

    fresh_cls = _check_bool_field(payload.get("fresh"))
    if fresh_cls == "invalid":
        return "REJECT_INPUT", exploratory
    if fresh_cls != "true":
        decision = (
            rules_spec["defaults"]["missing_or_stale_holding"]
            if route_name == "existing_position"
            else rules_spec["defaults"]["missing_or_stale_decision"]
        )
        trace.append({"gate": "FRESHNESS", "outcome": decision, "exploratory": False})
        return decision, False

    patterns_by_id = {p["id"]: p for p in rules_spec["patterns"]}
    active_exploratory = exploratory

    for gate in rules_spec["routes"][route_name]:
        kind = gate["kind"]
        gid = gate["id"]
        if kind == "trigger":
            field = gate["field"]
            cls = _check_bool_field(payload.get(field))
            if cls == "invalid":
                trace.append({"gate": gid, "outcome": "REJECT_INPUT", "exploratory": active_exploratory})
                return "REJECT_INPUT", active_exploratory
            if cls == "true":
                trace.append({"gate": gid, "outcome": gate["on_true"], "exploratory": active_exploratory})
                return gate["on_true"], active_exploratory
            if cls == "null":
                if _can_route_exploratory(route_name, payload, [field], mode=mode):
                    active_exploratory = True
                    trace.append({"gate": gid, "outcome": "EXPLORATORY_CONTINUE", "null_fields": [field]})
                    continue
                trace.append({"gate": gid, "outcome": gate["on_unknown"], "exploratory": active_exploratory})
                return gate["on_unknown"], active_exploratory
            trace.append({"gate": gid, "outcome": "CONTINUE"})
        elif kind == "require_all":
            res, exp_flag, null_fields = _eval_require_all(gate, payload, route_name=route_name, mode=mode)
            if res is not None:
                trace.append({"gate": gid, "outcome": res, "null_fields": null_fields})
                return res, active_exploratory
            if exp_flag:
                active_exploratory = True
                trace.append({"gate": gid, "outcome": "EXPLORATORY_CONTINUE", "null_fields": null_fields})
            else:
                trace.append({"gate": gid, "outcome": "CONTINUE"})
        elif kind == "pattern_require_all":
            res, exp_flag, null_fields = _eval_pattern_require_all(
                gate, patterns_by_id, payload, route_name=route_name, mode=mode
            )
            if res is not None:
                trace.append({"gate": gid, "outcome": res, "null_fields": null_fields})
                return res, active_exploratory
            if exp_flag:
                active_exploratory = True
                trace.append({"gate": gid, "outcome": "EXPLORATORY_CONTINUE", "null_fields": null_fields})
            else:
                trace.append({"gate": gid, "outcome": "CONTINUE"})
        elif kind == "position_size":
            result = _eval_position_size(gate, payload, mode=mode, exploratory=active_exploratory)
            trace.append({"gate": gid, "outcome": result, "exploratory": active_exploratory})
            return result, active_exploratory
        elif kind == "delegate":
            trace.append({"gate": gid, "outcome": f"DELEGATE:{gate['route']}"})
            return _run_route(
                rules_spec,
                gate["route"],
                payload,
                mode=mode,
                exploratory=active_exploratory,
                trace=trace,
            )
        else:
            raise ValueError(f"Unknown gate kind: {kind}")

    if route_name == "existing_position":
        decision = rules_spec["defaults"]["existing_position"]
        trace.append({"gate": "DEFAULT", "outcome": decision})
        return decision, active_exploratory
    raise ValueError(f"Route {route_name} terminated without result")


def evaluate_route(
    rules_spec: dict[str, Any],
    route_name: str,
    payload: dict[str, Any],
    *,
    mode: str = "canonical_v1",
) -> Any:
    """Evaluate one MNF route returning the canonical state token or [decision, qty]."""
    decision, _ = _run_route(rules_spec, route_name, payload, mode=mode, exploratory=False, trace=[])
    return decision


def evaluate_route_detailed(
    rules_spec: dict[str, Any],
    route_name: str,
    payload: dict[str, Any],
    *,
    mode: str = "innovative_v2",
) -> dict[str, Any]:
    """Evaluate one MNF route returning structured decision metadata and gate trace."""
    trace: list[dict[str, Any]] = []
    raw_decision, exploratory = _run_route(
        rules_spec, route_name, payload, mode=mode, exploratory=False, trace=trace
    )
    if isinstance(raw_decision, list) and len(raw_decision) == 2:
        decision, qty = raw_decision[0], raw_decision[1]
    else:
        decision, qty = raw_decision, None
    return {
        "route": route_name,
        "mode": mode,
        "decision": decision,
        "quantity": qty,
        "exploratory": exploratory,
        "gate_trace": trace,
        "order_authorized": False,
    }
