"""Shared MNF price and long-plan risk rules used by daily operation and replay."""

from decimal import Decimal, InvalidOperation


def positive_int(value):
    return type(value) is int and value > 0


def nonnegative_decimal(value):
    if not isinstance(value, str):
        raise ValueError("expected decimal string")
    result = Decimal(value)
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
