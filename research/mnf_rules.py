"""Shared MNF price and long-plan risk rules used by daily operation and replay."""

from decimal import Context, Decimal, InvalidOperation, localcontext
from fractions import Fraction


DEFAULT_RISK_POLICY = {
    "scope": "stage1_research_default_override_by_cio",
    "max_portfolio_open_risk_krw": None,
    "max_total_exposure_krw": None,
    "max_group_exposure_krw": None,
    "max_adv_participation_pct": "5.00",
    "daily_loss_limit_krw": None,
    "max_consecutive_losses": 3,
    "max_drawdown_pct": "10.00",
    "reentry_cooldown_minutes": 30,
}

EXIT_PRIORITY_ORDER = (
    (1, "structure_protection"),
    (2, "multi_layer_damage"),
    (3, "uncontrollable_event"),
    (4, "time_and_rs_loss"),
    (5, "target_or_overheat"),
)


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
    mult = price(spec["structural_risk_multiplier"]) if "structural_risk_multiplier" in spec else Decimal(1)
    if mult > Decimal(1):
        raise ValueError("structural_risk_multiplier must lie in (0, 1]")
    effective_budget = budget * mult
    concentration = price(spec["max_position_value"])
    total = price(spec["max_total_exposure"])
    existing = nonnegative_decimal(spec.get("existing_exposure", "0"))

    unit_risk = cap - protect + fees
    unit_stress_risk = cap - stress + fees
    reward_per_unit = target - cap - fees
    remaining_exposure = max(Decimal(0), total - existing)
    checked_vals = [trigger, cap, protect, target, stress, fees, budget, effective_budget, concentration, total, existing]

    qty_by_risk = int(Fraction(effective_budget) // Fraction(unit_stress_risk))
    qty_by_position = int(Fraction(concentration) // Fraction(cap))
    qty_by_total = int(Fraction(remaining_exposure) // Fraction(cap))
    limits = {
        "risk_budget": qty_by_risk,
        "max_position_value": qty_by_position,
        "max_total_exposure": qty_by_total,
    }
    if "max_portfolio_open_risk" in spec:
        max_open = price(spec["max_portfolio_open_risk"])
        existing_open = nonnegative_decimal(spec.get("existing_open_risk", "0"))
        checked_vals.extend((max_open, existing_open))
        limits["max_portfolio_open_risk"] = int(
            Fraction(max(Decimal(0), max_open - existing_open)) // Fraction(unit_stress_risk)
        )
    if "max_group_exposure" in spec:
        max_group = price(spec["max_group_exposure"])
        existing_group = nonnegative_decimal(spec.get("existing_group_exposure", "0"))
        checked_vals.extend((max_group, existing_group))
        limits["max_group_exposure"] = int(
            Fraction(max(Decimal(0), max_group - existing_group)) // Fraction(cap)
        )
    adv = None
    if "avg_daily_turnover_krw" in spec:
        adv = price(spec["avg_daily_turnover_krw"])
        max_adv_pct = price(spec.get("max_adv_participation_pct", DEFAULT_RISK_POLICY["max_adv_participation_pct"]))
        if max_adv_pct > Decimal(100):
            raise ValueError("max_adv_participation_pct must be in (0, 100]")
        max_adv_value = adv * max_adv_pct / Decimal(100)
        checked_vals.extend((adv, max_adv_pct, max_adv_value))
        limits["max_adv_participation"] = int(Fraction(max_adv_value) // Fraction(cap))

    for val in checked_vals:
        if val != 0 and not -18 <= val.adjusted() <= 40:
            raise ValueError("risk sizing value out of representable range")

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
            adv_pct_fmt = _fmt((cap * quantity) / adv * Decimal(100), "0.01") if (adv is not None and quantity > 0) else None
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
        "effective_risk_budget": _fmt(effective_budget),
        "structural_risk_multiplier": _fmt(mult),
        "limits": limits,
        "binding_limits": binding,
        "adv_participation_pct": adv_pct_fmt,
        "order_authorized": False,
    }
    if quantity <= 0:
        return {**base, "status": "zero_capacity", "tranches": [], "planned_risk": "0",
                "initial_r_krw": "0", "stress_risk": "0", "exposure": "0", "risk": None}

    parts = min(tranche_count, quantity)
    even, extra = divmod(quantity, parts)
    tranches = [even + (1 if idx < extra else 0) for idx in range(parts)]
    budget_for_freeze = _fmt(effective_budget) if mult != Decimal(1) else spec["risk_budget"]
    risk_payload = {
        "quantity": quantity,
        "tranches": tranches,
        "trigger": spec["trigger"],
        "cap": spec["cap"],
        "protect": spec["protect"],
        "target": spec["target"],
        "stress_exit": spec["stress_exit"],
        "cost_per_unit": spec["cost_per_unit"],
        "risk_budget": budget_for_freeze,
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
        "initial_r_krw": planned_risk,
        "stress_risk": stress_risk_fmt,
        "exposure": exposure_fmt,
        "risk": risk_payload,
    }


def _dec_any(value) -> Decimal:
    if isinstance(value, bool):
        raise ValueError("boolean is not a decimal number")
    if isinstance(value, Decimal):
        val = value
    elif isinstance(value, (int, str)):
        try:
            val = Decimal(str(value))
        except InvalidOperation as exc:
            raise ValueError("invalid numeric field") from exc
    else:
        raise ValueError("expected int or decimal string")
    if not val.is_finite() or val < 0:
        raise ValueError("expected finite nonnegative number")
    return val


def check_protection_ratchet(prior_holding, next_holding):
    """Prevent loosening stop-loss thresholds across held sessions without new structural support."""
    if not isinstance(prior_holding, dict) or not isinstance(next_holding, dict):
        raise ValueError("holdings entries must be objects")
    support = next_holding.get("new_structural_support")
    has_new_support = isinstance(support, str) and bool(support.strip())
    prior_conds = prior_holding.get("conditions") or ()
    next_conds = next_holding.get("conditions") or ()

    prior_by_pair: dict[tuple[str, str], Decimal] = {}
    prior_exit_max: Decimal | None = None
    for cond in prior_conds:
        if cond.get("op") not in {"lt", "le"}:
            continue
        px = Decimal(str(cond["price"]))
        key = (str(cond.get("basis", "")), str(cond.get("action", "")))
        prior_by_pair[key] = max(prior_by_pair.get(key, px), px)
        if cond.get("action") == "exit":
            prior_exit_max = px if prior_exit_max is None else max(prior_exit_max, px)

    next_by_pair: dict[tuple[str, str], Decimal] = {}
    next_exit_max: Decimal | None = None
    for cond in next_conds:
        if cond.get("op") not in {"lt", "le"}:
            continue
        px = Decimal(str(cond["price"]))
        key = (str(cond.get("basis", "")), str(cond.get("action", "")))
        next_by_pair[key] = max(next_by_pair.get(key, px), px)
        if cond.get("action") == "exit":
            next_exit_max = px if next_exit_max is None else max(next_exit_max, px)

    for (basis, action), prior_px in prior_by_pair.items():
        if (basis, action) in next_by_pair and next_by_pair[(basis, action)] < prior_px and not has_new_support:
            return {
                "allowed": False,
                "reason": "protection_loosening_blocked",
                "basis": basis,
                "action": action,
                "prior_price": _fmt(prior_px),
                "next_price": _fmt(next_by_pair[(basis, action)]),
            }
    if prior_exit_max is not None and (next_exit_max is None or next_exit_max < prior_exit_max) and not has_new_support:
        return {
            "allowed": False,
            "reason": "exit_protection_loosened_or_removed",
            "prior_price": _fmt(prior_exit_max),
            "next_price": _fmt(next_exit_max) if next_exit_max is not None else None,
        }
    return {"allowed": True}


def portfolio_risk_summary(
    holdings,
    *,
    proposed_entry=None,
    policy=None,
    daily_loss_krw="0",
    consecutive_losses=0,
    drawdown_pct="0",
    intraday_violation_halt=False,
):
    """Aggregate portfolio Open R, common-factor exposure, and circuit-breaker limits."""
    if not isinstance(holdings, (list, tuple)):
        raise ValueError("holdings must be a sequence")
    if type(consecutive_losses) is not int or consecutive_losses < 0:
        raise ValueError("consecutive_losses must be a nonnegative integer")
    if type(intraday_violation_halt) is not bool:
        raise ValueError("intraday_violation_halt must be a boolean")
    active_policy = {**DEFAULT_RISK_POLICY, **(policy or {})}
    daily_loss = nonnegative_decimal(str(daily_loss_krw))
    drawdown = nonnegative_decimal(str(drawdown_pct))

    total_open_risk = Decimal(0)
    total_exposure = Decimal(0)
    group_exposures: dict[str, Decimal] = {}
    group_open_risk: dict[str, Decimal] = {}

    def _accumulate(row):
        nonlocal total_open_risk, total_exposure
        if not isinstance(row, dict):
            raise ValueError("portfolio position must be an object")
        group = str(row.get("group") or "unclassified")
        r_val = _dec_any(row.get("open_risk_krw", row.get("initial_r_krw", row.get("planned_risk", "0"))))
        exp_val = _dec_any(row.get("exposure_krw", row.get("exposure", "0")))
        if exp_val == 0 and "quantity" in row and "price" in row:
            exp_val = _dec_any(row["quantity"]) * _dec_any(row["price"])
        total_open_risk += r_val
        total_exposure += exp_val
        group_exposures[group] = group_exposures.get(group, Decimal(0)) + exp_val
        group_open_risk[group] = group_open_risk.get(group, Decimal(0)) + r_val

    for item in holdings:
        _accumulate(item)
    if proposed_entry is not None:
        _accumulate(proposed_entry)

    breaches = []
    cb_reasons = []
    if active_policy["max_portfolio_open_risk_krw"] is not None:
        cap_r = price(str(active_policy["max_portfolio_open_risk_krw"]))
        if total_open_risk > cap_r:
            breaches.append("max_portfolio_open_risk_exceeded")
    if active_policy["max_total_exposure_krw"] is not None:
        cap_exp = price(str(active_policy["max_total_exposure_krw"]))
        if total_exposure > cap_exp:
            breaches.append("max_total_exposure_exceeded")
    if active_policy["max_group_exposure_krw"] is not None:
        cap_grp = price(str(active_policy["max_group_exposure_krw"]))
        for grp, amt in sorted(group_exposures.items()):
            if amt > cap_grp:
                breaches.append(f"group_exposure_exceeded:{grp}")
    if active_policy["daily_loss_limit_krw"] is not None:
        daily_cap = price(str(active_policy["daily_loss_limit_krw"]))
        if daily_loss >= daily_cap:
            cb_reasons.append("daily_loss_limit_reached")
    if consecutive_losses >= int(active_policy["max_consecutive_losses"]):
        cb_reasons.append("consecutive_losses_circuit_breaker")
    max_dd = price(str(active_policy["max_drawdown_pct"]))
    if drawdown >= max_dd:
        cb_reasons.append("max_drawdown_circuit_breaker")
    if intraday_violation_halt:
        cb_reasons.append("intraday_rule_violation_halt")

    stop_today = bool(cb_reasons)
    new_entry_blocked = bool(stop_today or breaches)
    constraints = []
    if consecutive_losses >= int(active_policy["max_consecutive_losses"]) or drawdown >= max_dd:
        constraints.append({
            "kind": "structural_risk_multiplier",
            "multiplier": "0.5",
            "reason": "연속 손실/낙폭 임계 도달로 후속 계획 비중 상한 50% 축소",
        })
    if intraday_violation_halt or daily_loss > 0 and active_policy["daily_loss_limit_krw"] is not None:
        constraints.append({
            "kind": "reentry_cooldown_minutes",
            "minutes": int(active_policy["reentry_cooldown_minutes"]),
            "reason": "손실/위반 후 감정적 재진입 방지 냉각 시간 적용",
        })

    return {
        "total_open_risk_krw": _fmt(total_open_risk),
        "total_exposure_krw": _fmt(total_exposure),
        "group_exposures_krw": {k: _fmt(v) for k, v in sorted(group_exposures.items())},
        "group_open_risk_krw": {k: _fmt(v) for k, v in sorted(group_open_risk.items())},
        "limit_breaches": breaches,
        "circuit_breaker": {
            "stop_today": stop_today,
            "new_entry_blocked": new_entry_blocked,
            "reasons": [*cb_reasons, *breaches],
            "alarm_class": "account" if new_entry_blocked else None,
            "structural_constraints": constraints,
            "existing_protection_independent": True,
        },
        "policy": active_policy,
        "order_authorized": False,
    }


def classify_exit_priority(signals):
    """Evaluate MNF 5-level exit hierarchy cleanly in strict priority order."""
    if not isinstance(signals, dict):
        raise ValueError("exit signals must be an object")
    active = {
        "structure_protection": bool(signals.get("structure_broken")),
        "multi_layer_damage": bool(
            signals.get("market_damaged") and (signals.get("sector_damaged") or signals.get("leader_broken"))
        ),
        "uncontrollable_event": bool(signals.get("uncontrollable_event")),
        "time_and_rs_loss": bool(signals.get("time_stop_due") and signals.get("relative_strength_lost")),
        "target_or_overheat": bool(signals.get("target_reached") or signals.get("overheated")),
    }
    matched = [
        {"priority": prio, "category": name}
        for prio, name in EXIT_PRIORITY_ORDER
        if active[name]
    ]
    top = matched[0] if matched else None
    return {
        "priority": top["priority"] if top else None,
        "category": top["category"] if top else None,
        "matched": matched,
        "order_authorized": False,
    }
