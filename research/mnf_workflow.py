"""Point-in-time MNF lifecycle replay of local synthetic evidence, never orders.

Run ``python3 -m research.mnf_workflow`` from the repository root. A replay
rebuilds its view from an append-only fixture rather than persisting effects.
Each input is one scenario revision. Changing a frozen plan requires a new
scenario revision; fixture attestations carry no production authority.
"""

import json
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path
from typing import Any

from research.swing_replay import _price, _time, evaluate, reconcile_exit

DEFAULT_FIXTURE = Path(__file__).with_name("synthetic-mnf-lifecycle-v1.json")
KIND = "synthetic-mnf-lifecycle-v1"
STAGES = {
    "MNF-01": "get_market_context",
    "MNF-02": "get_swing_candidates",
    "MNF-03": "evaluate_swing_plan",
    "MNF-04": "get_swing_state",
    "MNF-05": "get_swing_state",
    "MNF-06": "get_swing_review",
}
KINDS = {
    "market", "permit", "candidate", "screen", "selection", "plan", "close", "entry_price",
    "entry_check", "position", "hold", "exit_ledger", "review", "revoke", "risk_conflict", "risk_decision",
}
OUTCOMES = {"position", "hold", "exit_ledger", "review"}
MARKET_METRICS = ("index", "breadth", "turnover", "volatility")
SCREEN_METRICS = ("liquidity", "turnover", "relative_strength")
REVIEW_METRICS = ("minutes", "missed_checks", "false_alarms", "exception_interventions", "plan_deviations", "costs")


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _integer(value):
    return type(value) is int and value > 0


def _number(value):
    if not isinstance(value, str):
        raise ValueError("expected decimal string")
    result = Decimal(value)
    if not result.is_finite() or result < 0:
        raise ValueError("expected finite nonnegative decimal")
    return result


def _status(status, *events, **details) -> dict[str, Any]:
    return dict(status=status, event_ids=list(dict.fromkeys(event["id"] for event in events if event)), **details)


def _data(event):
    return event["data"] if event else {}


def _final(event):
    return event and event["finality"] == "final" and event["quality"] == "ok"


def _observation_issue(event):
    if event and event["quality"] in ("gap", "stale", "unavailable", "conflicting"):
        return event["quality"]
    if event and event["finality"] in ("provisional", "corrected"):
        return event["finality"]
    return "information_missing"


def _latest_slot(rows):
    if not rows:
        return []
    latest = _time(rows[-1]["event_at"])
    return [event for event in rows if _time(event["event_at"]) == latest]


class _View:
    """Normalize provenance after the availability cutoff, not before it."""

    def __init__(self, fixture, decision_at, *, blind=False):
        self.scope = fixture["scope"]
        self.audit = {}
        for raw in fixture["events"]:
            available = raw.get("available_at", raw["event_at"])
            if _time(available) > decision_at:
                continue
            if blind and raw["kind"] in OUTCOMES:
                continue
            event = {
                **raw,
                "source": raw.get("source", "synthetic-fixture"),
                "field": raw.get("field", raw["kind"]),
                "scope": raw.get("scope", self.scope),
                "trading_date": raw.get("trading_date", _time(raw["event_at"]).date().isoformat()),
                "observed_at": raw.get("observed_at", raw["event_at"]),
                "available_at": available,
                "finality": raw.get("finality", "final"),
                "quality": raw.get("quality", "ok"),
                "data_revision": raw.get("data_revision", 1),
                "price_basis": raw.get("price_basis", "synthetic_unadjusted"),
                "unit": raw.get("unit", "fixture_currency"),
            }
            if not (_text(event["id"]) and event["kind"] in KINDS and isinstance(event["data"], dict)
                    and _time(event["event_at"]) <= _time(event["observed_at"]) <= _time(available)):
                raise ValueError("invalid visible MNF event envelope")
            previous = self.audit.setdefault(event["id"], event)
            if previous != event:
                raise ValueError(f"conflicting event id: {event['id']}")
        self.rows = sorted(self.audit.values(), key=lambda e: (_time(e["event_at"]), e["id"]))

    def rows_at(self, kind, at):
        return [event for event in self.rows if event["kind"] == kind and event["scope"] == self.scope
                and _time(event["available_at"]) <= at]

    def latest(self, kind, at):
        return next(iter(reversed(self.rows_at(kind, at))), None)

    def human(self, event, at):
        data = _data(event)
        evidence = self.audit.get(data.get("evidence_id"))
        if not (event and _final(event) and _text(data.get("decided_by")) and _final(evidence)
                and evidence["scope"] == self.scope
                and _time(evidence["available_at"]) <= _time(event["event_at"])):
            return "manual_required"
        try:
            effective_at = _time(data.get("effective_at", event["event_at"]))
            if not _time(event["event_at"]) <= effective_at <= at:
                return "not_due"
            if "expires_at" in data and _time(data["expires_at"]) <= at:
                return "expired"
        except (ValueError, TypeError):
            return "information_missing"
        return "recorded"


def _market(view, at):
    markets = _latest_slot(view.rows_at("market", at))
    permits = view.rows_at("permit", at)
    market, permit = (markets[-1] if markets else None), (permits[-1] if permits else None)
    context, policy = _data(market), _data(permit)
    grade = policy.get("grade")
    groups = policy.get("eligible_groups", [])
    human = view.human(permit, at)
    status = human
    hold_policy = policy.get("hold_policy") if human == "recorded" else None
    revisions = [_data(event).get("permit_revision") for event in permits]
    if len(markets) > 1 or len(_latest_slot(permits)) > 1 or not (
        all(map(_integer, revisions)) and all(old < new for old, new in zip(revisions, revisions[1:]))
    ):
        status, hold_policy = "conflicting_observations", None
    elif not _final(market):
        status = _observation_issue(market)
    elif context.get("calendar") == "closed":
        status = "closed"
    elif context.get("calendar") != "open":
        status = "information_missing"
    else:
        try:
            if _time(context["fresh_until"]) <= at:
                status = "stale"
            else:
                for key in MARKET_METRICS:
                    _number(context[key])
        except (KeyError, TypeError, ValueError, InvalidOperation):
            status = "information_missing"
    if status == "recorded":
        if not _integer(policy.get("permit_revision")) or "expires_at" not in policy:
            status = "information_missing"
        elif policy.get("new_risk") in {"allowed", "denied"}:
            status = policy["new_risk"]
        else:
            status = "manual_required"
        if "grade" in policy:
            if (grade not in ("A", "B", "C", "D") or not _text(context.get("regime"))
                    or not isinstance(groups, list) or not all(map(_text, groups))
                    or (grade == "B" and not groups)):
                status = "information_missing"
            elif policy["evidence_id"] != market["id"]:
                status = "manual_required"
            elif status != ("allowed" if grade in ("A", "B") else "denied"):
                status = "conflicting_observations"
    return _status(status, *markets, *permits, hold_policy=hold_policy,
                   permit_revision=policy.get("permit_revision"), decision=policy or None,
                   context=context or None, regime=context.get("regime"), grade=grade,
                   eligible_groups=groups if grade == "B" and status == "allowed" else [])


def _screen_candidate(event, policy, at):
    data = event["data"]
    if not _final(event):
        return "information_missing"
    exclusions = data.get("forced_exclusions")
    if isinstance(exclusions, list) and exclusions:
        return "forced_exclusion"
    if data.get("intraday_attention") is True:
        return "requires_intraday_attention"
    if exclusions != [] or data.get("intraday_attention") is not False:
        return "information_missing"
    if not _text(policy.get("comparison")) or policy["comparison"] != data.get("comparison"):
        return "comparison_missing_or_mismatched"
    try:
        disclosure = data["disclosure"]
        if not (_text(disclosure.get("source")) and _integer(disclosure.get("revision"))
                and _time(disclosure["published_at"]) <= _time(event["available_at"]) <= at):
            return "information_missing"
        if disclosure.get("status") != "current":
            return "disclosure_unresolved"
        checks = [_number(data[key]) >= _number(policy[f"{key}_min"]) for key in SCREEN_METRICS]
    except (KeyError, TypeError, ValueError, AttributeError, InvalidOperation):
        return "information_missing"
    return "eligible" if all(checks) else "below_fixture_threshold"


def _candidates(view, at, market):
    screen, choice = view.latest("screen", at), view.latest("selection", at)
    rows = {row["data"]["asset"]: row for row in view.rows_at("candidate", at) if _text(row["data"].get("asset"))}
    policy = _data(screen)
    screen_status = view.human(screen, at)
    if screen_status == "recorded" and "expires_at" not in policy:
        screen_status = "information_missing"
    evidence = {asset: {"event_id": row["id"], "reason": _screen_candidate(row, policy, at)
                        if screen_status == "recorded" else screen_status}
                for asset, row in sorted(rows.items())}
    if "grade" in (market["decision"] or {}):
        for asset, result in evidence.items():
            if result["reason"] != "eligible":
                continue
            if market["status"] != "allowed":
                result["reason"] = "market_gate_unavailable"
            elif market["grade"] == "B":
                groups = rows[asset]["data"].get("groups")
                if not isinstance(groups, list) or not groups or not all(map(_text, groups)):
                    result["reason"] = "market_scope_missing"
                elif not any(group in market["eligible_groups"] for group in groups):
                    result["reason"] = "outside_market_scope"
    eligible = [asset for asset in evidence if evidence[asset]["reason"] == "eligible"]
    status = view.human(choice, at) if screen_status == "recorded" else screen_status
    selected = _data(choice).get("asset")
    if status == "recorded":
        if "expires_at" not in choice["data"] or "asset" not in choice["data"]:
            status = "information_missing"
        elif selected is None:
            status = "no_trade"
        elif _text(selected) and selected in eligible and choice["data"]["evidence_id"] == rows[selected]["id"]:
            status = "selected"
        else:
            status = "candidate_blocked"
    return _status(status, screen, choice, *rows.values(), selected=selected if status == "selected" else None,
                   alternatives=[asset for asset in eligible if asset != selected], candidates=evidence,
                   decision=_data(choice) or None)


def _risk(plan):
    """Synthetic long case; directions, fees and limits are not production defaults."""
    try:
        quantity, tranches = plan["quantity"], plan["tranches"]
        if not (_integer(quantity) and isinstance(tranches, list) and all(map(_integer, tranches))
                and sum(tranches) == quantity):
            return "invalid_quantity", None
        trigger, cap, protect, target, stress = (_price(plan[k]) for k in ("trigger", "cap", "protect", "target", "stress_exit"))
        if not stress <= protect < trigger <= cap < target:
            return "invalid_price_constraints", None
        fees = _number(plan["cost_per_unit"])
        risk, stress_risk, exposure = (cap - protect + fees) * quantity, (cap - stress + fees) * quantity, cap * quantity
        budget, concentration, total = (_price(plan[k]) for k in ("risk_budget", "max_position_value", "max_total_exposure"))
        if risk > budget or stress_risk > budget or exposure > concentration or exposure + _number(plan["existing_exposure"]) > total:
            return "risk_limit_blocked", format(risk.normalize(), "f")
        return "valid", format(risk.normalize(), "f")
    except (KeyError, ValueError, TypeError, InvalidOperation):
        return "manual_required", None


def _risk_priority(view, at, plan_event):
    """A priority selects which pending intent to observe; existing exposure is never waived."""
    conflicts = _latest_slot([e for e in view.rows_at("risk_conflict", at) if _data(e).get("plan_id") == plan_event["id"]])
    if not conflicts:
        return "eligible_observation", []
    if len(conflicts) != 1 or not _final(conflicts[0]):
        return "information_missing", conflicts
    conflict = conflicts[0]
    plan = _data(plan_event)
    try:
        competing = _number(_data(conflict)["competing_exposure"])
        if _price(plan["cap"]) * plan["quantity"] + _number(plan["existing_exposure"]) + competing <= _price(plan["max_total_exposure"]):
            return "eligible_observation", conflicts
    except (KeyError, ValueError, TypeError, InvalidOperation):
        return "information_missing", conflicts
    decisions = _latest_slot([e for e in view.rows_at("risk_decision", at) if _data(e).get("plan_id") == plan_event["id"]])
    evidence = conflicts + decisions
    if len(decisions) == 1 and view.human(decisions[0], at) == "recorded":
        data = _data(decisions[0])
        if data.get("evidence_id") == conflict["id"] and "expires_at" in data:
            if data.get("choice") == "defer_plan":
                return "risk_conflict_blocked", evidence
            if data.get("choice") == "observe_plan":
                return "eligible_observation", evidence
    return "manual_required", evidence


def _entry(view, at):
    market = _market(view, at)
    candidates = _candidates(view, at, market)
    plans = view.rows_at("plan", at)
    if len(plans) > 1:
        raise ValueError("frozen plan cannot be replaced within a scenario revision")
    plan_event = plans[0] if plans else None
    plan = _data(plan_event)
    context = [view.audit[eid] for eid in market["event_ids"] + candidates["event_ids"]]
    details = {"frozen_plan": plan or None, "plan_hash": _digest(plan) if plan else None, "planned_risk": None}
    if plan_event:
        revocations = [event for event in view.rows_at("revoke", at) if _data(event).get("plan_id") == plan_event["id"]]
        for event in revocations:
            if view.human(event, at) == "recorded":
                return _status("revoked", *context, plan_event, event, **details)
        if any(view.human(event, at) != "not_due" for event in revocations):
            return _status("blocked", *context, plan_event, *revocations, reason="revocation_unconfirmed", **details)
    if market["status"] != "allowed":
        return _status("new_risk_blocked", *context, plan_event, reason=market["status"], **details)
    if candidates["status"] != "selected":
        return _status(candidates["status"], *context, plan_event, **details)
    status = view.human(plan_event, at)
    if status != "recorded" or plan_event is None:
        return _status(status, *context, plan_event, **details)
    choice = view.latest("selection", at)
    if (type(plan.get("permit_revision")) is not int or plan["permit_revision"] != market["permit_revision"]
            or plan.get("asset") != candidates["selected"] or not choice or plan.get("evidence_id") != choice["id"]
            or any(plan.get(k) != view.scope[k] for k in ("venue", "session"))):
        return _status("blocked", *context, plan_event, reason="plan_scope_or_revision_mismatch", **details)
    status, details["planned_risk"] = _risk(plan)
    if status != "valid" or not _text(plan.get("thesis")):
        return _status(status if status != "valid" else "manual_required", *context, plan_event, **details)
    try:
        start, close_at, slot, end, hold_end = (_time(plan[key]) for key in (
            "valid_from", "bar_end", "first_fill_at", "valid_until", "hold_until",
        ))
    except (KeyError, ValueError, TypeError):
        return _status("manual_required", *context, plan_event, **details)
    if not _time(plan_event["available_at"]) <= start <= close_at < slot < end <= hold_end:
        return _status("blocked", *context, plan_event, reason="invalid_plan_chronology", **details)
    if at >= end:
        return _status("expired", *context, plan_event, **details)
    closes = [e for e in view.rows_at("close", at) if _data(e).get("asset") == plan["asset"]
              and start <= _time(e["event_at"]) <= close_at]
    prices = [e for e in view.rows_at("entry_price", at) if _data(e).get("asset") == plan["asset"]
              and _time(e["event_at"]) == slot]
    closes, prices = _latest_slot(closes), _latest_slot(prices)
    if len(closes) > 1 or len(prices) > 1:
        return _status("conflicting_observations", *context, plan_event, *closes, *prices, **details)
    close, price = closes[0] if closes else None, prices[0] if prices else None
    for event in (close, price):
        if event and not _final(event) and (event is price or event["finality"] != "provisional" or event["quality"] != "ok"):
            return _status(_observation_issue(event), *context, plan_event, close, price, **details)
    scope = {key: plan[key] for key in ("asset", "venue", "session")}
    bar = None if close is None else dict(scope, price=_data(close).get("price"), final=bool(_final(close)),
                                           observed_at=close["event_at"], available_at=close["available_at"])
    fill = dict(scope, price=_data(price).get("price"), at=price["event_at"], available_at=price["available_at"]) if price and _final(price) else None
    try:
        evaluation = evaluate(dict(plan, market_permission="allowed"), at.isoformat(), bar, fill=fill)
    except (KeyError, ValueError, TypeError, InvalidOperation):
        evaluation = "information_missing"
    status = {"eligible_fixture_price": "eligible_observation", "not_confirmed": "no_signal",
              "not_yet_valid": "not_due", "confirmed_no_fill": "awaiting_first_observation"}.get(evaluation, evaluation)
    if evaluation == "confirmed_no_fill" and at >= slot:
        status = "information_missing"
    risk_events = []
    if status == "eligible_observation":
        status, risk_events = _risk_priority(view, at, plan_event)
    return _status(status, *context, plan_event, close, price, *risk_events, **details)


def _holding(view, at, plan, position):
    if not position:
        return _status("not_due", history=[]), None
    history, events, trigger = [], [], None
    status = "information_missing"
    for event in view.rows_at("hold", at):
        data = event["data"]
        event_time = _time(event["event_at"])
        if _time(position["available_at"]) > event_time or data.get("asset") != plan["asset"]:
            continue
        events.append(event)
        try:
            low, high, price = (_price(data[k]) for k in ("low", "high", "price"))
            if not (_final(event) and low <= price <= high):
                raise ValueError("unreliable holding observation")
            reasons = [reason for reason, touched in (("protection", low <= _price(plan["protect"])),
                       ("target", high >= _price(plan["target"])),
                       ("time", event_time >= _time(plan["hold_until"]))) if touched]
            if len(reasons) > 1:
                priority = plan.get("exit_priority")
                favored = {"protection_first": "protection", "target_first": "target", "time_first": "time"}.get(priority)
                if favored not in reasons:
                    history.append(dict(event_id=event["id"], status="manual_required"))
                    return _status("manual_required", position, *events, history=history), None
                reasons = [favored]
            if reasons:
                status = "exit_condition"
                trigger = event, reasons[0]
            elif data.get("new_event") is True:
                status = "watch"
            else:
                status = "maintain"
        except (KeyError, TypeError, ValueError, InvalidOperation):
            status = "information_missing"
        history.append(dict(event_id=event["id"], status=status))
        if trigger:
            break
    return _status(status, position, *events, history=history), trigger


def _exit(view, at, trigger, position):
    if not trigger:
        return _status("not_due", reconciliation=None)
    trigger, reason = trigger
    initial = position["data"]["quantity"]
    rows = [event for event in view.rows_at("exit_ledger", at) if event["data"].get("hold_id") == trigger["id"]]
    result = None
    status = "exit_observed"
    if rows:
        status = "unconfirmed"
        previous = None
        try:
            if any(not _integer(row["data"].get("sequence")) for row in rows):
                raise ValueError("invalid exit ledger sequence")
            sequence = sorted(rows, key=lambda e: e["data"]["sequence"])
            for index, event in enumerate(sequence, 1):
                data = event["data"]
                if not (_final(event) and _integer(data.get("sequence")) and data["sequence"] == index
                        and _text(data.get("case_id")) and _time(trigger["available_at"]) <= _time(event["event_at"])):
                    raise ValueError("unconfirmed exit ledger")
                if previous and (any(data[k] != previous[k] for k in ("case_id", "quantity"))
                                 or any(data[k] < previous[k] for k in ("filled", "canceled"))):
                    raise ValueError("inconsistent cumulative exit ledger")
                result = reconcile_exit(initial, data["quantity"], filled=data["filled"], canceled=data["canceled"])
                previous = data
            status = "reconciled" if previous and previous["state"] == "confirmed" else "pending"
        except (KeyError, ValueError, TypeError):
            result = None
    return _status(status, trigger, position, *rows, reconciliation=result, reason=reason,
                   observed_price=trigger["data"]["price"], actual_fill_price=None)


def _review(view, at, stages, blind):
    no_trade = stages["MNF-03"]["status"] == "no_trade"
    review = None if blind else view.latest("review", at)
    if no_trade and review:
        selection = view.latest("selection", at)
        if not selection or _data(review).get("evidence_id") != selection["id"]:
            review = None
    decision = _data(review)
    status = view.human(review, at)
    if status == "recorded" and decision.get("choice") not in {"keep", "discard", "one_variable_experiment"}:
        status = "manual_required"
    return _status("outcome_blind" if blind else status,
                   *(view.audit[eid] for stage in stages.values() for eid in stage["event_ids"]), review,
                   decision=decision if status == "recorded" else None,
                   outcome=None if blind else "no_trade" if no_trade else stages["MNF-05"]["status"],
                   metrics={metric: decision.get("metrics", {}).get(metric) for metric in REVIEW_METRICS}, pnl=None)


def replay(fixture, decision_at=None, *, blind=False) -> dict[str, Any]:
    """Return six auditable stage views and a deterministic result ID, without mutating input."""
    if fixture.get("kind") != KIND or not _integer(fixture.get("revision")):
        raise ValueError("only versioned synthetic MNF input is supported")
    cutoff = fixture["decision_at"] if decision_at is None else decision_at
    at = _time(cutoff)
    view = _View(fixture, at, blind=blind)
    current = _entry(view, at)
    checks = {event["id"]: _entry(view, _time(event["event_at"])) for event in view.rows_at("entry_check", at) if _final(event)}
    entry = dict(next(reversed(checks.values())) if checks else current)
    plan = entry["frozen_plan"]
    position = view.latest("position", at)
    if position:
        data = position["data"]
        check_id = data.get("entry_check_id")
        if not (_final(position) and plan and check_id in checks and checks[check_id]["status"] == "eligible_observation"
                and _time(view.audit[check_id]["available_at"]) <= _time(position["event_at"])
                and data.get("asset") == plan["asset"] and _integer(data.get("quantity")) and data["quantity"] <= plan["quantity"]):
            position = None
    entry["current_gate"] = {key: current[key] for key in ("status", "event_ids", "reason") if key in current}
    entry["checks"] = [{"event_id": eid, **{key: result[key] for key in ("status", "event_ids", "reason") if key in result}}
                       for eid, result in checks.items()]
    entry["event_ids"] = list(dict.fromkeys([
        *entry["event_ids"], *current["event_ids"], *checks,
        *(eid for result in checks.values() for eid in result["event_ids"]),
    ]))
    holding, trigger = _holding(view, at, plan, position)
    exit_state = _status("outcome_hidden", reconciliation=None) if blind else _exit(view, at, trigger, position)
    market = _market(view, at)
    stages = dict(zip(STAGES, (market, _candidates(view, at, market), entry, holding, exit_state)))
    stages["MNF-06"] = _review(view, at, stages, blind)
    for name, stage in stages.items():
        stage.update(scenario_id=fixture["scenario_id"], revision=fixture["revision"], interface=STAGES[name])
    result = dict(kind="synthetic-no-order", order_authorized=False, decision_at=cutoff,
                  scenario_id=fixture["scenario_id"], revision=fixture["revision"], review_id=fixture["review_id"],
                  scope=fixture["scope"], stages=stages,
                  audit={event["id"]: {k: v for k, v in event.items() if k != "data"} for event in view.rows})
    return deepcopy(dict(result, result_id=_digest(result)))


def main():
    fixture = json.loads(DEFAULT_FIXTURE.read_text(encoding="utf-8"))
    print(json.dumps(replay(fixture), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
