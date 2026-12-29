"""Employee swing routine backed by the local scenario journal. Research only."""

from bisect import bisect_right
from collections import Counter
from datetime import date, time as clock_time, timedelta
from decimal import Decimal, InvalidOperation

from runtime.core import ledger as approval_ledger
from runtime.core import mnf_decisions
from runtime.core.mnf_rules import check_protection_ratchet, plan_risk, price as positive_price
from runtime.core import journal, order_ledger
from runtime.core.common import SYMBOL, digest, locked, now, numeric, read, session, timestamp, write
from runtime.core.common import RELATIONS, integer, text

PRE_OPEN = ("overnight", "domestic_market", "sectors", "holdings", "candidates", "prohibitions")
INTRADAY = ("open_gap", "planned_entry", "holding_structure", "afternoon_risk", "overnight_risk")
POST_CLOSE = ("market_review", "holding_review", "protection_review", "next_candidates", "process_review")
WEEKLY = ("market", "sectors", "entry_quality", "holding_and_exit", "workload_and_emotions", "changes")
STAGES = {"pre_open", "intraday", "post_close", "outcome", "decision"}
MODES = {"forward", "retrospective", "synthetic"}
PERMISSIONS = {"allowed", "selective", "denied", "unknown"}
BASIS = {"open", "last", "close"}
ACTIONS = {"watch", "reduce", "exit"}
CONDITION_STATES = {"traded", "halted", "no_trade", "missing"}
ADHERENCE = {"followed", "adaptation", "deviation", "unknown"}
ALARM_CLASSES = {"market", "structure", "account", "state"}
HOLDING_STATES = {"maintain", "watch", "reduce", "exit"}
ERROR_CODES = {f"{group}{n}" for group, count in
               (("M", 2), ("S", 2), ("P", 2), ("E", 5), ("R", 3), ("L", 3), ("H", 3), ("T", 3), ("O", 4))
               for n in range(1, count + 1)}
METRICS = ("minutes", "missed_checks", "intraday_interventions", "plan_deviations")


def _path(root, day):
    return root / "mnf" / "days" / session(day)


def _required(value, names):
    if not isinstance(value, dict) or not all(text(value.get(name)) for name in names):
        raise ValueError(f"provide text for {', '.join(names)}")


def _texts(values):
    return isinstance(values, list) and all(map(text, values))


def _source(value):
    _required(value, ("source",))
    at = timestamp(value["at"])
    available = timestamp(value["available_at"])
    if at > available or available > timestamp(now()):
        raise ValueError("evidence times must satisfy observed <= available <= now")
    if value["finality"] not in {"final", "provisional", "missing", "conflicting"}:
        raise ValueError("invalid evidence finality")
    if "fresh_until" in value and timestamp(value["fresh_until"]) <= available:
        raise ValueError("freshness must extend beyond availability")
    return at, available


def _session(value):
    day = session(value["date"])
    _required(value, ("source", "venue"))
    previous, opening, closing = (timestamp(value[key]) for key in ("previous_close", "open", "close"))
    if not previous.date() < opening.date() == closing.date() or opening.date().isoformat() != day or opening >= closing:
        raise ValueError("calendar must give the preceding close and this session's open/close")
    return day, previous, opening, closing


def _market(value):
    _required(value, ("context",))
    if value["permission"] not in PERMISSIONS or not _texts(value["groups"]):
        raise ValueError("invalid market permission or permitted groups")
    if value["permission"] == "selective" and not value["groups"]:
        raise ValueError("selective permission requires named groups")
    if "grade" in value and {"A": "allowed", "B": "selective", "C": "denied", "D": "denied"}.get(value["grade"]) != value["permission"]:
        raise ValueError("market grade does not match the recorded permission")


def _symbol(value):
    if not isinstance(value, str) or not SYMBOL.fullmatch(value):
        raise ValueError("expected a KRX short code")
    return value


def _dec(value):
    if isinstance(value, bool):
        raise ValueError("boolean cannot be coerced to Decimal")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, (int, float, str)):
        try:
            result = Decimal(str(value))
        except InvalidOperation as exc:
            raise ValueError("invalid numeric condition value") from exc
    else:
        raise ValueError("expected numeric or Decimal value")
    if not result.is_finite():
        raise ValueError("expected finite Decimal value")
    return result


def _validate_deadline(value):
    if not isinstance(value, str):
        raise ValueError("invalid deadline format")
    try:
        session(value)
        return ("date", value)
    except ValueError:
        return ("ts", timestamp(value))


def _deadline_reached(deadline, eval_ts):
    kind, parsed = _validate_deadline(deadline)
    if kind == "date":
        return eval_ts.date().isoformat() >= parsed
    return eval_ts >= parsed


def _condition(value, allowed_bases):
    if (value["basis"] not in allowed_bases or value["op"] not in RELATIONS
            or not numeric(value["price"]) or not 0 < _dec(value["price"]) < Decimal(10**13)):
        raise ValueError("invalid frozen price condition")


def _scenarios(root, rows):
    links = {}
    for row in rows:
        ref = row["scenario"]
        plan = journal.review(root, ref["id"], ref["version"])
        if "plan_sha256" in ref and ref["plan_sha256"] != plan["plan_sha256"]:
            raise ValueError("scenario journal identity differs from the selected hash")
        links[row["symbol"]] = {key: plan[key] for key in ("scenario_id", "version", "plan_sha256", "expires", "frozen_at")}
    return links


def _entry_plan(value, active, previous, opening, closing):
    if not active:
        if value.get("entry") is not None:
            raise ValueError("entry plan requires one active candidate")
        _required(value, ("no_entry_reason",))
        return
    entry = value["entry"]
    if entry["symbol"] != active[0]["symbol"] or type(entry["manual_required"]) is not bool:
        raise ValueError("entry only applies to the selected active candidate")
    _required(entry, ("hypothesis", "invalidation"))
    if "technique" in entry and entry["technique"] is not None:
        tech = entry["technique"]
        keys_req = ("family", "reference_zone", "trigger_type", "management")
        if not isinstance(tech, dict) or set(tech) != set(keys_req):
            raise ValueError("entry technique requires 4 axes: family, reference_zone, trigger_type, management")
        _required(tech, keys_req)
    if "opening_confirm_after_minutes" in entry and entry["opening_confirm_after_minutes"] is not None:
        integer(entry["opening_confirm_after_minutes"], 1, 30)
    conditions = entry["branches"]
    if set(conditions) != {"expected", "stronger", "different"}:
        raise ValueError("freeze A/B/C responses (expected, stronger, different)")
    _required(conditions, ("expected", "stronger", "different"))
    start, expires = timestamp(entry["first_check_at"]), timestamp(entry["expires_at"])
    if not opening <= start < expires <= closing:
        raise ValueError("entry window must lie inside the session")
    risk_status, _ = plan_risk(entry["risk"])
    if risk_status != "valid":
        raise ValueError(f"entry risk: {risk_status}")
    _condition(entry["confirmation"], BASIS)
    if entry["confirmation"]["basis"] == "close":
        observation = entry["confirmed_close"]
        observed, available = _source(observation["evidence"])
        _price_rows({entry["symbol"]: observation})
        if (observed != previous or available > timestamp(value["evidence"]["available_at"])
                or entry["entry_price_basis"] not in {"open", "last"}):
            raise ValueError("freeze the preceding confirmed close and the next session's entry price basis")


def freeze(root, value):
    day, previous, opening, closing = _session(value["session"])
    _, available = _source(value["evidence"])
    if not previous <= available < opening or value["mode"] not in MODES:
        raise ValueError("freeze must use prior post-close evidence and a declared mode")
    _required(value, ("prepared_by", "sectors"))
    _market(value["market"])
    if not _texts(value["prohibitions"]):
        raise ValueError("prohibitions must be dated text rules")
    holdings, candidates = value["holdings"], value["candidates"]
    if not isinstance(holdings, list) or not isinstance(candidates, list):
        raise ValueError("holdings and candidates must be lists")
    symbols = [_symbol(row["symbol"]) for row in holdings + candidates]
    if len(set(symbols)) != len(symbols):
        raise ValueError("a symbol may have only one role in a session")
    for holding in holdings:
        _required(holding, ("thesis", "invalidation"))
        if "quantity" in holding:
            integer(holding["quantity"], 1, 10**9)
        if "entry_date" in holding:
            session(holding["entry_date"])
        if "initial_r_krw" in holding:
            positive_price(holding["initial_r_krw"])
        if "state" in holding and holding["state"] not in HOLDING_STATES:
            raise ValueError("invalid held lifecycle state")
        if "stop_mode" in holding and holding["stop_mode"] not in {"hybrid_swing", "intraday", "close_confirmed"}:
            raise ValueError("invalid held stop_mode")
        if holding.get("add_on_requested") is True and holding.get("state") == "watch":
            raise ValueError(f"{holding['symbol']}: cannot add to a holding in watch state")
        if "reaction_deadline" in holding and holding["reaction_deadline"] is not None:
            _validate_deadline(holding["reaction_deadline"])
        if "group" in holding:
            _required(holding, ("group",))
        if "new_structural_support" in holding:
            _required(holding, ("new_structural_support",))
        if not isinstance(holding["conditions"], list) or not holding["conditions"]:
            raise ValueError("a held scenario requires ordered protection conditions")
        for condition in holding["conditions"]:
            _condition(condition, BASIS)
            if condition["action"] not in ACTIONS:
                raise ValueError("invalid held protection action")
            _required(condition, ("reason",))
    if "monitoring" in value and value["monitoring"] is not None:
        mon = value["monitoring"]
        if not isinstance(mon, dict):
            raise ValueError("monitoring configuration must be an object")
        if "interval_minutes" in mon:
            integer(mon["interval_minutes"], 5, 60)
        for key in ("afternoon_risk_at", "overnight_risk_at"):
            if key in mon:
                if not isinstance(mon[key], str):
                    raise ValueError(f"monitoring {key} must be HH:MM")
                parsed_t = clock_time.fromisoformat(mon[key])
                if parsed_t.tzinfo is not None or parsed_t.second or parsed_t.isoformat(timespec="minutes") != mon[key]:
                    raise ValueError(f"monitoring {key} must be HH:MM")
    for row in candidates:
        _required(row, ("group", "reason", "next_check"))
        if row["role"] not in {"active", "observe", "excluded"} or type(row["requires_attention"]) is not bool:
            raise ValueError("invalid candidate role or management requirement")
        if row["role"] == "active" and row["requires_attention"]:
            raise ValueError("candidate requires attention during working hours")
        if row["role"] == "active":
            _required(row, ("liquidity", "structure", "location", "flow", "event_risk"))
    active = [row for row in candidates if row["role"] == "active"]
    if len(active) > 1:
        raise ValueError("only one active research entry scenario per trading day")
    if sum(row["role"] != "excluded" for row in candidates) > integer(value["watchlist_limit"], 1, 100):
        raise ValueError("day watchlist exceeds its declared capacity")
    _entry_plan(value, active, previous, opening, closing)
    root_day = _path(root, day)
    with locked(root_day):
        file = root_day / "plan.json"
        if file.exists():
            stored = read(file)
            if digest(value) != digest(stored["plan"]):
                raise ValueError("session plan is frozen; preserve it and prepare a successor session")
            return stored
        recorded_at = timestamp(now())
        if value["mode"] == "forward" and recorded_at >= opening:
            raise ValueError("forward plan must be recorded before opening")
        links = _scenarios(root, holdings + [row for row in candidates if row["role"] != "excluded"])
        if active and timestamp(links[active[0]["symbol"]]["expires"]) < timestamp(value["entry"]["expires_at"]):
            raise ValueError("active entry outlives its frozen scenario")
        if value["mode"] == "forward" and any(timestamp(link["frozen_at"]) > recorded_at for link in links.values()):
            raise ValueError("linked scenario must already be frozen")
        previous_path = _path(root, previous.date().isoformat())
        previous_plan = read(previous_path / "plan.json") if (previous_path / "plan.json").exists() else None
        previous_close = None
        if previous_plan:
            _check_cutoff(previous_plan, available)
            prior = _closing_review(previous_path, previous_plan, available)
            previous_close = prior["record_id"] if prior else None
            old_holdings = {row["symbol"]: row for row in previous_plan["plan"]["holdings"]}
            new_holdings = {row["symbol"]: row for row in holdings}
            resolutions = value.get("closed_holdings", {})
            for code in old_holdings.keys() - new_holdings.keys():
                if code not in resolutions:
                    raise ValueError(f"{code}: prior holding needs a sourced disposition or must carry forward")
                _required(resolutions[code], ("source", "reason"))
            for code in old_holdings.keys() & new_holdings.keys():
                old, new = old_holdings[code], new_holdings[code]
                old_ref = previous_plan["scenarios"][code]["plan_sha256"]
                if (old_ref == links[code]["plan_sha256"] and
                        any(old[key] != new[key] for key in ("thesis", "invalidation", "conditions"))):
                    raise ValueError(f"{code}: changing held protection requires a new scenario version")
                ratchet = check_protection_ratchet(old, new)
                if not ratchet["allowed"]:
                    raise ValueError(f"{code}: cannot loosen held protection without new_structural_support")
        correction = value.get("weekly_correction")
        if correction is not None:
            review = week(root, correction["monday"])
            accepted = correction["accepted"]
            if (date.fromisoformat(review["monday"]) + timedelta(days=7) > date.fromisoformat(day)
                    or review["review_id"] != correction["review_id"] or not _texts(accepted)
                    or set(accepted) - set(review["next_week_proposed_prohibitions"])
                    or set(accepted) - set(value["prohibitions"])):
                raise ValueError("weekly corrections must link to a prior review and the frozen prohibitions")
        payload = {"plan": value, "scenarios": links, "prior_plan_id": previous_plan["plan_id"] if previous_plan else None,
                   "prior_post_close_id": previous_close}
        stored = {**payload, "plan_id": digest(payload), "recorded_at": recorded_at.isoformat(), "order_authorized": False}
        write(file, stored)
        return stored


def _price_rows(checks):
    if not isinstance(checks, dict):
        raise ValueError("checks must be keyed by symbol")
    for symbol, row in checks.items():
        _symbol(symbol)
        state = row["state"]
        if state not in CONDITION_STATES or row["basis"] not in BASIS:
            raise ValueError("invalid price evidence state or basis")
        _required(row, ("venue",))
        price = row.get("price")
        if state == "traded" and not (numeric(price) and 0 < price < 10**13):
            raise ValueError("traded price required")
        if state != "traded" and price is not None:
            raise ValueError("non-traded observations cannot carry an execution price")


def _record_shape(phase, value, plan):
    if phase in {"pre_open", "intraday"}:
        if value.get("user_checked") is not None and type(value["user_checked"]) is not bool:
            raise ValueError("user_checked must be true, false or unknown")
        if phase == "pre_open":
            _required(value, PRE_OPEN)
            if value.get("confirmed_symbol") is not None:
                _required(value, ("confirmed_by",))
                if (value.get("user_checked") is not True or not plan.get("entry")
                        or value["confirmed_symbol"] != plan["entry"]["symbol"]):
                    raise ValueError("pre-open confirmation is for a different plan")
        if phase == "intraday":
            if value["checkpoint"] not in INTRADAY:
                raise ValueError("unknown intraday checkpoint")
            if "permission" in value and value["permission"] not in {"denied", "unknown"}:
                raise ValueError("intraday amendments can only reduce permission")
            if "stop_today" in value and type(value["stop_today"]) is not bool:
                raise ValueError("stop_today must be a boolean")
            for discovery in value.get("discoveries", []):
                _symbol(discovery["symbol"])
                _required(discovery, ("reason", "next_check"))
        for exception in value["exceptions"]:
            _required(exception, ("kind", "reason"))
            if exception["scope"] != "market":
                _symbol(exception["scope"])
            if exception["material"] is not None and type(exception["material"]) is not bool:
                raise ValueError("exception materiality must be true, false or pending (null)")
            if "alarm_class" in exception and exception["alarm_class"] not in ALARM_CLASSES:
                raise ValueError("invalid exception alarm_class")
        _price_rows(value.get("checks", {}))
    if phase == "post_close":
        _required(value, POST_CLOSE)
        _price_rows(value.get("checks", {}))
        holding_review = value["held_decisions"]
        if set(holding_review) != {row["symbol"] for row in plan["holdings"]}:
            raise ValueError("assess each planned holding")
        for row in holding_review.values():
            if row["thesis"] not in {"intact", "weakening", "invalidated", "unknown"}:
                raise ValueError("invalid held thesis assessment")
            if row["decision"] not in {*ACTIONS, "maintain", "manual_required"}:
                raise ValueError("invalid held decision")
            _required(row, ("reason",))
        for action in value["actions"]:
            _symbol(action["symbol"])
            _required(action, ("reported_action", "reason"))
            if action["adherence"] not in ADHERENCE or set(action["error_codes"]) - ERROR_CODES:
                raise ValueError("invalid process judgment or MNF error codes")
        if set(value["metrics"]) != set(METRICS):
            raise ValueError("report all operating metrics; use null for unknown values")
        for measured in value["metrics"].values():
            if measured is not None:
                integer(measured, 0, 10**6)
    if phase == "outcome":
        _required(value, ("summary",))
        if "confirmed_close_checks" in value:
            _price_rows(value["confirmed_close_checks"])
        if "confirmed_close_protection" in value:
            if not isinstance(value["confirmed_close_protection"], list) or not all(
                isinstance(item, dict) for item in value["confirmed_close_protection"]
            ):
                raise ValueError("confirmed_close_protection must be a list of objects")


def record(root, day, phase, value, *, one_cio_reply=False):
    if phase not in STAGES:
        raise ValueError("unknown MNF phase")
    path = _path(root, day)
    with locked(path):
        book = read(path / "plan.json")
        plan = book["plan"]
        if phase == "intraday" and plan.get("enforce_intraday_readonly") is True and value.get("strategy_mutation_requested") is True:
            approval_ledger.assert_strategy_write_allowed(value["evidence"]["at"], market_open_day=True)
        if one_cio_reply:
            if phase != "decision":
                raise ValueError("one_cio_reply requires a research decision")
            for saved in (read(file) for file in (path / phase).glob("*.json")):
                prior = saved["value"]
                if prior["request_id"] != value["request_id"]:
                    continue
                if all(prior[key] == value[key] for key in ("decided_by", "option_id", "reason")):
                    return saved
                raise ValueError("a research reply is already recorded for this request")
        _, _, opening, closing = _session(plan["session"])
        observed, available = _source(value["evidence"])
        if (observed.date().isoformat() != day
                or phase == "pre_open" and not available < opening
                or phase == "intraday" and not opening <= observed < closing
                or phase in {"post_close", "outcome"} and not observed >= closing):
            raise ValueError("record is outside its trading date or phase")
        if plan["mode"] == "forward" and available < timestamp(book["recorded_at"]):
            raise ValueError("record was available before this forward plan was frozen")
        _record_shape(phase, value, plan)
        payload = {"phase": phase, "value": value, "plan_id": book["plan_id"]}
        record_id = digest(payload)
        target = path / phase / f"{record_id}.json"
        if target.exists():
            return read(target)
        receipt = {**payload, "record_id": record_id, "recorded_at": now()}
        if phase == "decision":
            if value["evidence"]["finality"] != "final":
                raise ValueError("record an explicit CIO decision, or leave the request pending")
            cutoff = _event_time(receipt, plan["mode"])
            if cutoff.date().isoformat() != day:
                raise ValueError("decision must be available on its trading date")
            view, _ = _day_summary(path, book, cutoff)
            receipt["request"] = mnf_decisions.validate(view["decision_requests"], value)
            deadline = receipt["request"]["deadline"]
            if one_cio_reply and deadline is not None and cutoff >= timestamp(deadline):
                raise ValueError("the research request expired")
            receipt["order_authorized"] = False
        for existing in (path / phase).glob("*.json"):
            prior = read(existing)["value"]
            if phase == "decision" and prior["request_id"] != value["request_id"]:
                continue
            if timestamp(prior["evidence"]["available_at"]) == available:
                raise ValueError("another immutable event already occupies this phase and availability time")
        write(target, receipt)
        return receipt


def _event_time(row, mode):
    available = timestamp(row["value"]["evidence"]["available_at"])
    return max(available, timestamp(row["recorded_at"])) if mode == "forward" else available


def _visible(path, phase, at, book):
    mode = book["plan"]["mode"]
    rows = map(read, (path / phase).glob("*.json"))
    visible = (row for row in rows if row["plan_id"] == book["plan_id"] and _event_time(row, mode) <= at)
    return sorted(visible, key=lambda row: (timestamp(row["value"]["evidence"]["available_at"]), row["record_id"]))


def _condition_result(condition, value, evidence, venue):
    if not value or evidence["finality"] != "final" or value["venue"] != venue:
        return "information_missing"
    if value["state"] != "traded":
        return value["state"]
    if condition["basis"] != value["basis"]:
        return "different_basis"
    return "met" if RELATIONS[condition["op"]](_dec(value["price"]), _dec(condition["price"])) else "unmet"


def _protection(plan, event, *, closing=False, at=None):
    checks = event.get("checks", {})
    eval_ts = timestamp(at) if isinstance(at, str) else (at if at is not None else timestamp(event["evidence"]["at"]))
    reports = []
    for holding in plan["holdings"]:
        stop_mode = holding.get("stop_mode")
        if stop_mode == "intraday" and not closing:
            conditions = list(holding["conditions"])
        elif stop_mode == "close_confirmed" and not closing:
            conditions = []
        else:
            conditions = [rule for rule in holding["conditions"] if closing == (rule["basis"] == "close")]
        deadline = holding.get("reaction_deadline")
        due = _deadline_reached(deadline, eval_ts) if deadline is not None else False
        if not conditions:
            item = {"symbol": holding["symbol"], "status": "awaiting_close" if not closing else "no_close_condition"}
            if due:
                item["time_stop_due"] = True
            reports.append(item)
            continue
        value = checks.get(holding["symbol"])
        states = [(rule, _condition_result(rule, value, event["evidence"], plan["session"]["venue"])) for rule in conditions]
        first = next(((rule, state) for rule, state in states if state == "met"), None)
        if first:
            rule, _ = first
            item = {"symbol": holding["symbol"], "status": "condition_met", "planned_response": rule["action"],
                    "basis": rule["basis"], "reason": rule["reason"]}
        else:
            states_only = [state for _, state in states]
            status = "conditions_unmet" if "unmet" in states_only else states_only[0]
            item = {"symbol": holding["symbol"], "status": status}
        if due:
            item["time_stop_due"] = True
        reports.append(item)
    return reports


def _entry_block(plan, pre, intra):
    entry = plan["entry"]
    code = entry["symbol"]
    candidate = next(row for row in plan["candidates"] if row["role"] == "active")
    permission = plan["market"]["permission"]
    if (permission in {"denied", "unknown"} or permission == "selective" and candidate["group"] not in plan["market"]["groups"]
            or any(row["value"].get("permission") in {"denied", "unknown"} for row in intra)
            or any(row["value"].get("stop_today") is True for row in intra)):
        return {"status": "new_risk_blocked", "symbol": code}
    if not pre:
        return {"status": "pre_open_missing", "symbol": code}
    prior = pre[-1]["value"]
    if plan["evidence"]["finality"] != "final" or prior["evidence"]["finality"] != "final":
        return {"status": "information_missing", "symbol": code}
    exceptions = [item for _, item in mnf_decisions.exceptions((*pre, *intra), code)]
    if exceptions:
        return {"status": "manual_required", "symbol": code, "exceptions": exceptions}
    if entry["manual_required"] and prior.get("confirmed_symbol") != code:
        return {"status": "manual_required", "symbol": code}


def _entry_view(plan, pre, intraday, at):
    entry = plan.get("entry")
    if entry is None:
        return {"status": "no_entry_plan", "reason": plan["no_entry_reason"]}
    code = entry["symbol"]
    _, _, opening, _ = _session(plan["session"])
    if at < opening:
        return {"status": "awaiting_open", "symbol": code}
    if at >= timestamp(entry["expires_at"]):
        return {"status": "expired", "symbol": code}
    block = _entry_block(plan, pre, intraday)
    if block is not None:
        return block
    first = timestamp(entry["first_check_at"])
    settle_mins = entry.get("opening_confirm_after_minutes")
    effective_first = (
        max(first, opening + timedelta(minutes=settle_mins))
        if settle_mins is not None and entry["confirmation"]["basis"] == "last"
        else first
    )
    if at < first:
        return {"status": "not_due", "symbol": code}
    if at < effective_first:
        return {"status": "not_due", "symbol": code, "reason": "opening_settle_window"}
    eligible = [row["value"] for row in intraday
                if row["value"]["checkpoint"] in {"open_gap", "planned_entry"}
                and timestamp(row["value"]["evidence"]["at"]) >= effective_first
                and code in row["value"].get("checks", {})]
    if not eligible:
        return {"status": "information_missing", "symbol": code}
    event = max(eligible, key=lambda row: (timestamp(row["evidence"]["at"]),
                                          timestamp(row["evidence"]["available_at"])))
    value = event["checks"][code]
    observation = event["evidence"]
    if plan["mode"] == "forward" and (
            "fresh_until" not in observation or at >= timestamp(observation["fresh_until"])):
        return {"status": "stale", "symbol": code}
    condition = entry["confirmation"]
    venue = plan["session"]["venue"]
    if condition["basis"] == "close":
        observed = entry["confirmed_close"]
        confirmation = _condition_result(condition, observed, observed["evidence"], venue)
        if confirmation != "met":
            return {"status": confirmation, "symbol": code, "phase": "previous_close"}
        condition = {"basis": entry["entry_price_basis"], "op": "le", "price": Decimal(entry["risk"]["cap"])}
    state = _condition_result(condition, value, event["evidence"], venue)
    if state == "met":
        price_dec = _dec(value["price"])
        if price_dec <= Decimal(entry["risk"]["protect"]):
            state = "price_at_or_below_protection"
        elif price_dec > Decimal(entry["risk"]["cap"]):
            state = "price_cap_exceeded"
        else:
            state = "condition_met"
    elif state == "unmet" and entry["confirmation"]["basis"] == "close":
        state = "price_cap_exceeded"
    return {"status": state, "symbol": code}


def _check_cutoff(book, at):
    plan = book["plan"]
    effective = timestamp(book["recorded_at"] if plan["mode"] == "forward" else plan["evidence"]["available_at"])
    if effective > at:
        raise ValueError("plan did not yet exist at the cutoff")


def _read_day(root, day, at):
    path = _path(root, day)
    at = timestamp(at or now())
    if at > timestamp(now()):
        raise ValueError("cannot view a future decision")
    book = read(path / "plan.json")
    _check_cutoff(book, at)
    return path, book, at


def _closing_review(path, book, at):
    rows = _visible(path, "post_close", at, book)
    return rows[-1] if rows else None


def _day_summary(path, book, at):
    plan = book["plan"]
    _, _, opening, closing = _session(plan["session"])
    pre = _visible(path, "pre_open", at, book)
    intra = _visible(path, "intraday", at, book) if at >= opening else []
    intra.sort(key=lambda event: _event_time(event, plan["mode"]))
    if plan["mode"] == "forward":
        pre = [row for row in pre if timestamp(row["recorded_at"]) < opening]
    pre_open = pre[-1] if pre else None
    closing_review = _closing_review(path, book, at) if at >= closing else None
    decisions = _visible(path, "decision", at, book)
    exceptions = [item for _, item in mnf_decisions.exceptions(pre)]
    if pre_open:
        exceptions.extend(item for item in pre_open["value"]["exceptions"] if item["material"] is False)
    entry = _entry_view(plan, pre, intra, at)
    if plan.get("entry") and at < opening:
        pre_entry = _entry_block(plan, pre, ()) or entry
    else:
        pre_entry = entry
    return {
        **book, "as_of": at.isoformat(), "pre_open": pre_open,
        "pre_open_status": "recorded" if pre_open else "missed" if at >= opening else "pending",
        "pre_open_exceptions": exceptions, "entry": entry, "next_checks": {"entry": pre_entry},
        "decision_requests": mnf_decisions.requests(book["plan_id"], plan, pre_entry, pre, intra,
                                                   closing_review, decisions, at),
        "decisions": decisions, "post_close": closing_review,
        "post_close_status": "recorded" if closing_review else "missing" if at >= closing else "pending",
    }, (pre, intra)


def day_view(root, day, *, at=None, reveal=False, rehearsal=None):
    path, book, at = _read_day(root, day, at)
    result, (pre, intra) = _day_summary(path, book, at)
    plan = book["plan"]
    closing_review = result["post_close"]
    checkpoints = [_event_time(event, plan["mode"]) for event in intra]
    discoveries = {item["symbol"]: {**item, "record_id": event["record_id"]}
                   for event in intra for item in event["value"].get("discoveries", [])}
    result.update(
        pre_open_checklist=list(PRE_OPEN), intraday_checkpoints=list(INTRADAY), post_close_checklist=list(POST_CLOSE),
        intraday=[{"record": event, "held_protection": _protection(plan, event["value"], at=tick),
                   "entry": _entry_view(plan, pre, intra[:bisect_right(checkpoints, tick)], tick)}
                  for event, tick in zip(intra, checkpoints)],
        deferred_candidates=list(discoveries.values()),
        close_protection=_protection(plan, closing_review["value"], closing=True, at=at) if closing_review else [],
        review="outcome_blind",
    )
    if reveal:
        if not closing_review:
            raise ValueError("record the process review before viewing outcomes")
        outcomes = _visible(path, "outcome", at, book)
        result.update(review="outcomes_revealed", outcomes=outcomes)
        with_confirmed = [row for row in outcomes if "confirmed_close_checks" in row["value"]]
        if with_confirmed:
            latest_out = with_confirmed[-1]
            result["confirmed_close_protection"] = _protection(
                plan,
                {"evidence": latest_out["value"]["evidence"], "checks": latest_out["value"]["confirmed_close_checks"]},
                closing=True,
                at=at,
            )
    if rehearsal:
        result["rehearsal"] = order_ledger.status(root, rehearsal, book["plan_id"], at.isoformat())
    return result


def options(root, day, request_id, focus, *, at=None, rehearsal=None, allow_prefix=False):
    path, book, at = _read_day(root, day, at)
    view, _ = _day_summary(path, book, at)
    if allow_prefix:
        matches = [row["request_id"] for row in view["decision_requests"] if row["request_id"].startswith(request_id)]
        if len(matches) > 1:
            raise ValueError("ambiguous request ID; use the full ID")
        if matches:
            request_id = matches[0]
    result = mnf_decisions.compare(view["decision_requests"], request_id, focus)
    if rehearsal:
        result["rehearsal"] = order_ledger.status(root, rehearsal, book["plan_id"], at.isoformat())
    return result


def briefing(root, day, *, at=None, rehearsal=None):
    path, book, at = _read_day(root, day, at)
    plan = book["plan"]
    if at >= timestamp(plan["session"]["open"]):
        raise ValueError("briefing cutoff must precede session opening; use --at to replay")
    view, _ = _day_summary(path, book, at)

    record = view["pre_open"]
    observed = record["value"] if record else {}
    evidence = observed.get("evidence")
    finality = evidence["finality"] if evidence else "missing"
    exceptions = view["pre_open_exceptions"]
    holdings = []
    for holding in plan["holdings"]:
        material = [item for item in exceptions if item["material"] is not False
                    and item["scope"] in {"market", holding["symbol"]}]
        impact = "no_material_exception_recorded" if finality == "final" else "unknown"
        if material:
            impact = "review_required"
        holdings.append({**holding, "impact": impact, "exceptions": material})

    entry = plan.get("entry")
    result = {
        "session": plan["session"], "mode": plan["mode"], "as_of": view["as_of"],
        "plan_id": view["plan_id"], "plan_evidence": plan["evidence"], "scenarios": view["scenarios"],
        "prior_plan_id": view["prior_plan_id"], "prior_post_close_id": view["prior_post_close_id"],
        "changes": {"record_id": record["record_id"] if record else None, "status": view["pre_open_status"],
                    "finality": finality, "evidence": evidence,
                    "observations": {field: observed.get(field) for field in ("overnight", "domestic_market", "sectors")},
                    "exceptions": exceptions},
        "holding_impact": {"observation": observed.get("holdings"), "holdings": holdings},
        "candidates_and_prohibitions": {"market_plan": plan["market"], "sector_plan": plan["sectors"],
                                        "candidates": plan["candidates"],
                                        "prohibitions": plan["prohibitions"], "entry_plan": entry,
                                        "candidate_observation": observed.get("candidates"),
                                        "prohibition_observation": observed.get("prohibitions")},
        "next_checks": {"entry": view["next_checks"]["entry"], "user_checked": observed.get("user_checked"),
                        "confirmed_symbol": observed.get("confirmed_symbol"),
                        "first_check_at": entry["first_check_at"] if entry else None},
        "decision_requests": view["decision_requests"], "decisions": view["decisions"], "order_authorized": False,
    }
    if rehearsal:
        result["rehearsal"] = order_ledger.status(root, rehearsal, book["plan_id"], at.isoformat())
    return result


def week(root, monday, value=None):
    start = date.fromisoformat(session(monday))
    if start.weekday() != 0:
        raise ValueError("week starts on Monday")
    path = root / "mnf" / "weeks" / monday
    if value is None:
        return read(path / "review.json")
    _required(value, (*WEEKLY[:-1], "calendar_source"))
    _, at = _source(value["evidence"])
    trading_days = value["trading_days"]
    if (not isinstance(trading_days, list) or not trading_days or trading_days != sorted(set(trading_days))
            or any(not start <= date.fromisoformat(session(day)) <= start + timedelta(days=6) for day in trading_days)):
        raise ValueError("supply this week's known exchange sessions")
    if at.date().isoformat() < trading_days[-1]:
        raise ValueError("weekly review must follow the declared sessions")
    changes = value["changes"]
    if not _texts(changes) or len(changes) > 2:
        raise ValueError("record up to two concrete corrections, or an empty list")
    rows, missing, codes = [], [], Counter()
    measured = {key: [] for key in METRICS}
    for day in trading_days:
        try:
            day_path, book, _ = _read_day(root, day, at.isoformat())
        except FileNotFoundError:
            missing.append(day)
            continue
        if at < timestamp(book["plan"]["session"]["close"]):
            raise ValueError("weekly review precedes the last declared close")
        review = _closing_review(day_path, book, at)
        if review is None:
            missing.append(day)
            continue
        rows.append({"day": day, "plan_id": book["plan_id"], "review_id": review["record_id"], "mode": book["plan"]["mode"]})
        codes.update(code for action in review["value"]["actions"] for code in action["error_codes"])
        for key, item in review["value"]["metrics"].items():
            if item is not None:
                measured[key].append(item)
    payload = {"monday": monday, "review": value, "sessions": rows, "missing_sessions": missing,
               "errors": dict(codes), "metrics": {key: {"sum": sum(entries) if entries else None, "measured_days": len(entries)}
                                                     for key, entries in measured.items()},
               "next_week_proposed_prohibitions": changes, "order_authorized": False}
    reviewed = {**payload, "review_id": digest(payload)}
    with locked(path):
        target = path / "review.json"
        if target.exists() and read(target) != reviewed:
            raise ValueError("week review is already frozen")
        if not target.exists():
            write(target, reviewed)
    return reviewed
