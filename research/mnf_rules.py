"""Shared MNF price and long-plan risk rules used by daily operation and replay."""

from decimal import Context, Decimal, InvalidOperation, localcontext
from fractions import Fraction


def positive_int(value):
    return type(value) is int and value > 0


def nonnegative_decimal(value):
    if not isinstance(value, str):
        raise ValueError("expected decimal string")
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("invalid nonnegative decimal") from exc
    if not result.is_finite() or result < 0:
        raise ValueError("expected finite nonnegative decimal")
    return result


def price(value):
    if not isinstance(value, str):
        raise ValueError("fixture prices must be decimal strings")
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("invalid fixture price") from exc
    if not result.is_finite() or result <= 0:
        raise ValueError("fixture prices must be finite and positive")
    return result


def _fmt(value: Decimal, places: str | None = None) -> str:
    if places is not None:
        value = value.quantize(Decimal(places))
        return format(value, "f")
    normalized = value.normalize()
    return "0" if normalized == 0 else format(normalized, "f")


def plan_risk(plan):
    """Validate the frozen long plan against its own budget and exposure limits."""
    try:
        quantity, tranches = plan["quantity"], plan["tranches"]
        if not (positive_int(quantity) and isinstance(tranches, list) and all(map(positive_int, tranches))
                and sum(tranches) == quantity):
            return "invalid_quantity", None
        trigger, cap, protect, target, stress = (
            price(plan[key]) for key in ("trigger", "cap", "protect", "target", "stress_exit")
        )
        if not stress <= protect < trigger <= cap < target:
            return "invalid_price_constraints", None
        fees = nonnegative_decimal(plan["cost_per_unit"])
        risk = (cap - protect + fees) * quantity
        stress_risk = (cap - stress + fees) * quantity
        exposure = cap * quantity
        budget = price(plan["risk_budget"])
        concentration = price(plan["max_position_value"])
        total = price(plan["max_total_exposure"])
        blocked = (risk > budget or stress_risk > budget or exposure > concentration
                   or exposure + nonnegative_decimal(plan["existing_exposure"]) > total)
        return ("risk_limit_blocked" if blocked else "valid"), format(risk.normalize(), "f")
    except (KeyError, ValueError, TypeError, InvalidOperation):
        return "manual_required", None


def size_long_plan(spec):
    """Convert MNF price boundaries and risk limits into an exact freeze-ready quantity.

    Never relaxes structural protection or stress exit to fit a target share count.
    """
    if not isinstance(spec, dict):
        raise ValueError("risk sizing specification must be an object")
    tranche_count = spec.get("tranche_count", 1)
    if not (positive_int(tranche_count) and tranche_count <= 4):
        raise ValueError("tranche_count must be an integer between 1 and 4")
    trigger, cap, protect, target, stress = (
        price(spec[key]) for key in ("trigger", "cap", "protect", "target", "stress_exit")
    )
    if not stress <= protect < trigger <= cap < target:
        raise ValueError("invalid_price_constraints: require stress_exit <= protect < trigger <= cap < target")
    fees = nonnegative_decimal(spec["cost_per_unit"])
    budget = price(spec["risk_budget"])
    concentration = price(spec["max_position_value"])
    total = price(spec["max_total_exposure"])
    existing = nonnegative_decimal(spec.get("existing_exposure", "0"))

    unit_risk = cap - protect + fees
    unit_stress_risk = cap - stress + fees
    reward_per_unit = target - cap - fees
    remaining_exposure = max(Decimal(0), total - existing)
    for val in (trigger, cap, protect, target, stress, fees, budget, concentration, total, existing):
        if val != 0 and not -18 <= val.adjusted() <= 40:
            raise ValueError("risk sizing value out of representable range")

    qty_by_risk = int(Fraction(budget) // Fraction(unit_stress_risk))
    qty_by_position = int(Fraction(concentration) // Fraction(cap))
    qty_by_total = int(Fraction(remaining_exposure) // Fraction(cap))
    limits = {
        "risk_budget": qty_by_risk,
        "max_position_value": qty_by_position,
        "max_total_exposure": qty_by_total,
    }
    quantity = min(limits.values())
    binding = [name for name, value in limits.items() if value == quantity]

    try:
        with localcontext(Context(prec=50)):
            r_multiple = _fmt(reward_per_unit / unit_risk, "0.01")
            stress_r_multiple = _fmt(reward_per_unit / unit_stress_risk, "0.01")
            protect_distance_pct = _fmt((cap - protect) / cap * Decimal(100), "0.01")
            stress_distance_pct = _fmt((cap - stress) / cap * Decimal(100), "0.01")
            stress_risk_fmt = _fmt(unit_stress_risk * quantity) if quantity > 0 else "0"
            exposure_fmt = _fmt(cap * quantity) if quantity > 0 else "0"
    except InvalidOperation as exc:
        raise ValueError("risk sizing value out of representable range") from exc

    base = {
        "quantity": quantity,
        "unit_risk": _fmt(unit_risk),
        "unit_stress_risk": _fmt(unit_stress_risk),
        "reward_per_unit": _fmt(reward_per_unit),
        "r_multiple": r_multiple,
        "stress_r_multiple": stress_r_multiple,
        "distance_to_protect_pct": protect_distance_pct,
        "distance_to_stress_pct": stress_distance_pct,
        "limits": limits,
        "binding_limits": binding,
        "order_authorized": False,
    }
    if quantity <= 0:
        return {**base, "status": "zero_capacity", "tranches": [], "planned_risk": "0",
                "stress_risk": "0", "exposure": "0", "risk": None}

    parts = min(tranche_count, quantity)
    even, extra = divmod(quantity, parts)
    tranches = [even + (1 if idx < extra else 0) for idx in range(parts)]
    risk_payload = {
        "quantity": quantity,
        "tranches": tranches,
        "trigger": spec["trigger"],
        "cap": spec["cap"],
        "protect": spec["protect"],
        "target": spec["target"],
        "stress_exit": spec["stress_exit"],
        "cost_per_unit": spec["cost_per_unit"],
        "risk_budget": spec["risk_budget"],
        "max_position_value": spec["max_position_value"],
        "max_total_exposure": spec["max_total_exposure"],
        "existing_exposure": spec.get("existing_exposure", "0"),
    }
    check_status, planned_risk = plan_risk(risk_payload)
    if check_status != "valid":
        raise ValueError(f"sized plan failed risk verification: {check_status}")
    return {
        **base,
        "status": "sized",
        "tranches": tranches,
        "planned_risk": planned_risk,
        "stress_risk": stress_risk_fmt,
        "exposure": exposure_fmt,
        "risk": risk_payload,
    }
