"""Deterministic worker rehearsal with a disk-backed fake broker only."""

from research.swing_replay import reconcile_exit
from .data import digest, locked, numeric, read, session, timestamp, write
from .fills import protection
from .rules import fraction, integer


class FakeBroker:
    def __init__(self, path, initial):
        self.path = path
        self.initial = initial

    def _load(self):
        return read(self.path) if self.path.exists() else {}

    def submit(self, intent, *, fill, timeout):
        with locked(self.path.parent):
            orders = self._load()
            key = intent["client_id"]
            if key in orders:
                if orders[key]["intent"] != intent:
                    raise ValueError("conflicting fake broker idempotency key")
                return
            if timeout == "before_accept":
                raise TimeoutError("fake broker timeout before acceptance")
            quantity = intent["quantity"]
            integer(fill, 0, quantity)
            orders[key] = {"intent": intent, "filled": fill, "canceled": 0}
            write(self.path, orders)
            if timeout == "after_accept":
                raise TimeoutError("fake broker timeout after acceptance")

    def reconcile(self, changes):
        with locked(self.path.parent):
            orders = self._load()
            for key, update in changes.items():
                value = orders[key]
                quantity = value["intent"]["quantity"]
                filled, canceled = (update.get(field, value[field]) for field in ("filled", "canceled"))
                if filled < value["filled"] or canceled < value["canceled"]:
                    raise ValueError("fake broker cumulative state regressed")
                reconcile_exit(quantity, quantity, filled=filled, canceled=canceled)
                value.update(filled=filled, canceled=canceled)
            if changes:
                write(self.path, orders)
            held = dict(self.initial)
            pending = {}
            for client_id, value in orders.items():
                intent = value["intent"]
                code, quantity = intent["symbol"], intent["quantity"]
                state = reconcile_exit(quantity, quantity, filled=value["filled"], canceled=value["canceled"])
                held[code] = held.get(code, 0) + state["filled"] * (1 if intent["side"] == "buy" else -1)
                if held[code] < 0:
                    raise ValueError("negative fake broker balance")
                if state["active"]:
                    pending[client_id] = state["active"]
            return {"orders": orders, "positions": held, "pending": pending}


def _scope(plan):
    return {key: plan[key] for key in ("scenario_id", "version", "symbol", "entry_day", "quantity")}


def _approval(plan, approvals, now):
    return approvals.get(digest(plan)) == _scope(plan) and plan["entry_day"] == now.date().isoformat()


def _intent(plan, side, quantity, sequence):
    payload = {**_scope(plan), "side": side, "quantity": quantity, "sequence": sequence, "plan_sha256": digest(plan)}
    return {**payload, "client_id": digest(payload)}


def _active(ledger, code, side):
    return [key for key in ledger["pending"]
            if ledger["orders"][key]["intent"]["symbol"] == code and ledger["orders"][key]["intent"]["side"] == side]


def _step(state, broker, fixture, event):
    at = timestamp(event["at"])
    phase = event["phase"]
    if state["audit"] and at <= timestamp(state["audit"][-1]["at"]):
        raise ValueError("rehearsal event time did not increase")
    if phase not in {"after_close", "pre_open", "intraday", "review"}:
        raise ValueError("unknown worker phase")
    plans = fixture["plans"]
    ledger = broker.reconcile(event.get("updates", {}))
    audit = {"at": at.isoformat(), "phase": phase, "new_risk": None, "protection": [],
             "exceptions": list(event.get("exceptions", [])), "open_orders_reviewed": list(ledger["pending"]),
             "positions_reviewed": dict(ledger["positions"]),
             "user_checked": event.get("user_checked"), "orders": [], "market_permission": event["market_permission"]}
    working = state["intents"]
    if phase == "after_close":
        audit["next_session_plan"] = {
            "sector_theme": event["sector_theme"], "market_permission": event["market_permission"],
            "candidates": [p["symbol"] for p in plans if p["role"] == "candidate"],
            "observation_only": [p["symbol"] for p in plans if p["role"] == "observe"],
            "held_reasons": {p["symbol"]: p["holding_reason"] for p in plans if p["role"] == "held"},
            "plan_sha256": [digest(p) for p in plans],
        }
        if not audit["next_session_plan"]["candidates"]:
            audit["new_risk"] = "no_candidate"
    if event["market_permission"] != "allowed" or event.get("exceptions"):
        # A vanished gate cancels existing fake BUY remainder before protection evaluates the actual holding.
        cancel = {key: {"canceled": order["intent"]["quantity"] - order["filled"]}
                  for key, order in ledger["orders"].items()
                  if key in ledger["pending"] and order["intent"]["side"] == "buy"}
        if cancel:
            ledger = broker.reconcile(cancel)
            audit["canceled_new_risk"] = list(cancel)
    if phase == "intraday":
        for plan in plans:
            code = plan["symbol"]
            held = ledger["positions"].get(code, 0)
            if held <= 0 or plan["role"] == "observe":
                continue
            quote = event.get("bars", {}).get(code)
            if quote is None:
                audit["protection"].append([code, "information_missing"])
                continue
            hit = protection(quote, plan["basis"], plan, opening=False)
            active = _active(ledger, code, "sell")
            audit["protection"].append([code, "working" if active else hit[1] if hit else "maintain"])
            if not hit or active:
                continue
            prior = sum(o["intent"]["symbol"] == code and o["intent"]["side"] == "sell" for o in ledger["orders"].values())
            intent = _intent(plan, "sell", held, prior)
            working[intent["client_id"]] = intent
        candidates = [plan for plan in plans if plan["role"] == "candidate"]
        if not candidates:
            audit["new_risk"] = "no_candidate"
        elif event["market_permission"] != "allowed" or event.get("exceptions"):
            audit["new_risk"] = "blocked_by_gate"
        else:
            plan = candidates[0]
            if plan["manual_required"] and event.get("human_decision") != digest(plan):
                audit["new_risk"] = "manual_required"
            elif not _approval(plan, fixture["approvals"], at):
                audit["new_risk"] = "approval_missing"
            elif not event.get("entry_trigger"):
                audit["new_risk"] = "condition_pending"
            else:
                intent = _intent(plan, "buy", plan["quantity"], 0)
                working[intent["client_id"]] = intent
    if phase == "pre_open":
        audit["new_risk"] = ("manual_required" if any(p["role"] == "candidate" and p["manual_required"]
                                                      and event.get("human_decision") != digest(p) for p in plans)
                             else "pre_open_only")
    timeout = event.get("timeout")
    for key, intent in sorted(working.items(), key=lambda item: item[1]["side"] != "sell"):
        if key in ledger["orders"]:
            continue
        if phase != "intraday":
            continue
        if intent["side"] == "buy" and audit["new_risk"] is not None:
            continue
        if intent["side"] == "sell" and ledger["positions"].get(intent["symbol"], 0) != intent["quantity"]:
            audit["protection"].append([intent["symbol"], "reconciliation_required"])
            continue
        injected = event.get("fills", {}).get(intent["symbol"], intent["quantity"])
        try:
            broker.submit(intent, fill=injected, timeout=timeout)
            audit["orders"].append([key, "accepted"])
        except TimeoutError:
            audit["orders"].append([key, "timeout_pending_reconciliation"])
    if phase == "review":
        audit["review"] = {**event["review"], "missed_checks": sum(row["user_checked"] is False for row in state["audit"]),
                           "plan_sha256": [digest(plan) for plan in plans]}
    reconciled = broker.reconcile({})
    # Full order and remaining quantity are independently reconstructed from broker state on every step.
    state.update(ledger=reconciled, audit=[*state["audit"], audit])
    return state


def run(root, fixture, *, stop_after=None):
    if fixture["kind"] != "synthetic_fake_broker":
        raise ValueError("worker supports only a synthetic fake broker fixture")
    plans = fixture["plans"]
    if (sum(p["role"] == "candidate" for p in plans) > 1 or len({p["symbol"] for p in plans}) != len(plans)
            or not all(p["role"] in {"held", "candidate", "observe"} for p in plans)):
        raise ValueError("expected at most one new entry scenario and unique symbols")
    for plan in plans:
        session(plan["entry_day"])
        integer(plan["quantity"], 1, 10**9)
        if not numeric(plan["basis"]) or plan["basis"] <= 0:
            raise ValueError("invalid fake holding basis")
        for key in ("stop_loss", "take_profit"):
            if plan[key] is not None:
                fraction(plan[key])
    identity = digest(fixture)
    path = root / "rehearsals" / identity
    initial = {p["symbol"]: p["quantity"] for p in plans if p["role"] == "held"}
    broker = FakeBroker(path / "broker" / "state.json", initial)
    with locked(path):
        current = path / "worker.json"
        state = read(current) if current.exists() else {"rehearsal_id": identity, "audit": [], "intents": {},
                                                         "execution": "fake_broker", "live_orders": 0}
        events = fixture["events"][:stop_after]
        for event in events[len(state["audit"]):]:
            _step(state, broker, fixture, event)
            write(current, state)
        return state
