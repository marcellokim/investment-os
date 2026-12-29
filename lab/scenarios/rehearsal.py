"""Deterministic worker rehearsal with a disk-backed fake broker only."""

import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from runtime.core.swing_replay import reconcile_exit
from runtime.core import order_ledger
from .data import SYMBOL, digest, encoded, locked, numeric, read, session, timestamp, write
from runtime.core.fills import protection
from .rules import fraction, integer


class FakeBroker:
    def __init__(self, path, initial):
        self.path = path
        self.initial = initial

    def _load(self):
        return read(self.path) if self.path.exists() else {"orders": {}, "events": []}

    def submit(self, intent, *, fill, timeout):
        with locked(self.path.parent):
            broker = self._load()
            orders = broker["orders"]
            key = intent["client_id"]
            if key in orders:
                if orders[key]["intent"] != intent:
                    raise ValueError("conflicting fake broker idempotency key")
                return
            if timeout == "before_accept":
                raise TimeoutError("fake broker timeout before acceptance")
            quantity = intent["quantity"]
            integer(fill, 0, quantity)
            orders[key] = {"intent": intent, "filled": fill, "canceled": 0, "broker_ref": "fake-" + key}
            write(self.path, broker)
            if timeout == "after_accept":
                raise TimeoutError("fake broker timeout after acceptance")

    def reconcile(self, changes, *, manual_orders=(), event_id=None):
        with locked(self.path.parent):
            broker = self._load()
            orders = broker["orders"]
            if event_id is not None and event_id in broker["events"]:
                changes, manual_orders, event_id = {}, (), None
            for intent in manual_orders:
                key = intent["client_id"]
                if (not key.startswith("manual-") or not SYMBOL.fullmatch(intent["symbol"])
                        or intent["side"] not in {"buy", "sell"}):
                    raise ValueError("invalid synthetic manual order")
                integer(intent["quantity"], 1, 10**9)
                order = orders.setdefault(key, {"intent": intent, "filled": 0, "canceled": 0, "broker_ref": key})
                if order["intent"] != intent:
                    raise ValueError("conflicting synthetic manual order")
            for key, update in changes.items():
                value = orders[key]
                quantity = value["intent"]["quantity"]
                filled, canceled = (integer(update.get(field, value[field]), 0, quantity) for field in ("filled", "canceled"))
                if filled < value["filled"] or canceled < value["canceled"]:
                    raise ValueError("fake broker cumulative state regressed")
                reconcile_exit(quantity, quantity, filled=filled, canceled=canceled)
                value.update(filled=filled, canceled=canceled)
            held = dict(self.initial)
            pending = {}
            for client_id, value in orders.items():
                intent = value["intent"]
                code, quantity = intent["symbol"], intent["quantity"]
                state = reconcile_exit(quantity, quantity, filled=value["filled"], canceled=value["canceled"])
                held[code] = held.get(code, 0) + state["filled"] * (1 if intent["side"] == "buy" else -1)
                if state["active"]:
                    pending[client_id] = state["active"]
            if any(quantity < 0 for quantity in held.values()):
                raise ValueError("negative fake broker balance")
            if event_id is not None:
                broker["events"].append(event_id)
            if event_id is not None or changes or manual_orders:
                write(self.path, broker)
            return {"orders": orders, "positions": held, "pending": pending}


def _scope(plan):
    return {key: plan[key] for key in ("scenario_id", "version", "symbol", "entry_day", "quantity")}


def entry_approval(plan):
    return {**_scope(plan), "account_alias": "synthetic", "plan_sha256": digest(plan),
            "limit_price": plan["limit_price"], "expires_at": plan["expires_at"],
            "stop_loss": plan["stop_loss"], "take_profit": plan["take_profit"]}


def _approved(db, plan, at):
    return db.execute("SELECT 1 FROM approvals WHERE plan_sha256 = ? AND granted_at <= ? AND revoked_at IS NULL",
                      (digest(plan), at.isoformat())).fetchone() is not None and (
        plan["entry_day"] == at.date().isoformat() and at < timestamp(plan["expires_at"]))


def _intent(plan, side, quantity, sequence):
    payload = {**_scope(plan), "side": side, "quantity": quantity, "sequence": sequence, "plan_sha256": digest(plan)}
    return {**payload, "client_id": digest(payload)}


def _active(ledger, code, side):
    return [key for key in ledger["pending"]
            if ledger["orders"][key]["intent"]["symbol"] == code and ledger["orders"][key]["intent"]["side"] == side]


def _step(db, state, broker, fixture, event):
    at = timestamp(event["at"])
    phase = event["phase"]
    if state["audit"] and at <= timestamp(state["audit"][-1]["at"]):
        raise ValueError("rehearsal event time did not increase")
    if phase not in {"after_close", "pre_open", "intraday", "review"}:
        raise ValueError("unknown worker phase")
    plans = fixture["plans"]
    with db:
        for key in event.get("revoke", []):
            if not db.execute("UPDATE approvals SET revoked_at = COALESCE(revoked_at, ?) WHERE plan_sha256 = ?",
                              (at.isoformat(), key)).rowcount:
                raise ValueError("cannot revoke an unknown synthetic approval")
    ledger = broker.reconcile(event.get("updates", {}), manual_orders=event.get("manual_orders", ()),
                              event_id=at.isoformat())
    known, receipts = state["intents"], ledger["orders"]
    missing = known.keys() - receipts.keys()
    untracked = receipts.keys() - known.keys()
    conflicts = {known[key]["symbol"] for key in missing} | {receipts[key]["intent"]["symbol"] for key in untracked}
    for key in known.keys() & receipts.keys():
        if known[key] != receipts[key]["intent"]:
            raise ValueError("fake broker returned a conflicting intent")
    for key, order in state["ledger"]["orders"].items():
        current = receipts.get(key)
        if current is None or any(current[field] < order[field] for field in ("filled", "canceled")):
            raise ValueError("fake broker state regressed; reconciliation required")
    audit = {"at": at.isoformat(), "phase": phase, "new_risk": None, "protection": [],
             "exceptions": list(event.get("exceptions", [])), "open_orders_reviewed": list(ledger["pending"]),
             "positions_reviewed": dict(ledger["positions"]),
             "user_checked": event.get("user_checked"), "orders": [], "market_permission": event["market_permission"]}
    audit.update(unconfirmed_intents=sorted(missing), untracked_orders=sorted(untracked),
                 revoked_approvals=event.get("revoke", []))
    proposals = []
    candidates = [plan for plan in plans if plan["role"] == "candidate"]
    allowed = event["market_permission"] == "allowed" and not event.get("exceptions")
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
    approved = bool(candidates and _approved(db, candidates[0], at))
    if not allowed or not approved or conflicts:
        cancel = {key: {"canceled": receipts[key]["intent"]["quantity"] - receipts[key]["filled"]}
                  for key in ledger["pending"] if key in known and receipts[key]["intent"]["side"] == "buy"}
        if cancel:
            ledger = broker.reconcile(cancel)
            audit["canceled_new_risk"] = sorted(cancel)
    if phase == "intraday":
        for plan in plans:
            code = plan["symbol"]
            held = ledger["positions"].get(code, 0)
            if held <= 0 or plan["role"] == "observe":
                continue
            if code in conflicts:
                audit["protection"].append([code, "reconciliation_required"])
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
            pending_buys = _active(ledger, code, "buy")
            if pending_buys:
                cancel = {key: {"canceled": receipts[key]["intent"]["quantity"] - receipts[key]["filled"]}
                          for key in pending_buys}
                ledger = broker.reconcile(cancel)
                audit.setdefault("canceled_new_risk", []).extend(pending_buys)
            prior = sum(o["intent"]["symbol"] == code and o["intent"]["side"] == "sell" for o in ledger["orders"].values())
            proposals.append(_intent(plan, "sell", held, prior))
        if not candidates:
            audit["new_risk"] = "no_candidate"
        elif not allowed:
            audit["new_risk"] = "blocked_by_gate"
        elif conflicts:
            audit["new_risk"] = "reconciliation_required"
        else:
            plan = candidates[0]
            if plan["manual_required"] and event.get("human_decision") != digest(plan):
                audit["new_risk"] = "manual_required"
            elif not approved:
                audit["new_risk"] = "approval_missing"
            elif not event.get("entry_trigger"):
                audit["new_risk"] = "condition_pending"
            elif not numeric(event.get("entry_price")) or not 0 < event["entry_price"] <= plan["limit_price"]:
                audit["new_risk"] = "price_outside_approval"
            else:
                proposals.append(_intent(plan, "buy", plan["quantity"], 0))
    if phase == "pre_open":
        audit["new_risk"] = ("manual_required" if any(p["role"] == "candidate" and p["manual_required"]
                                                      and event.get("human_decision") != digest(p) for p in plans)
                             else "pre_open_only")
    timeout = event.get("timeout")
    for intent in proposals:
        key = intent["client_id"]
        if key in known:
            continue
        if intent["side"] == "sell" and ledger["positions"].get(intent["symbol"], 0) != intent["quantity"]:
            audit["protection"].append([intent["symbol"], "reconciliation_required"])
            continue
        injected = event.get("fills", {}).get(intent["symbol"], intent["quantity"])
        integer(injected, 0, intent["quantity"])
        with db:
            db.execute("INSERT INTO intents VALUES (?, ?, ?)", (key, encoded(intent), at.isoformat()))
        known[key] = intent
        try:
            broker.submit(intent, fill=injected, timeout=timeout)
            audit["orders"].append([key, "accepted"])
        except TimeoutError:
            audit["orders"].append([key, "timeout_pending_reconciliation"])
    if phase == "review":
        audit["review"] = {**event["review"], "missed_checks": sum(row["user_checked"] is False for row in state["audit"]),
                           "plan_sha256": [digest(plan) for plan in plans]}
    reconciled = broker.reconcile({})
    audit["unconfirmed_intents"] = sorted(known.keys() - reconciled["orders"].keys())
    with db:
        db.execute("INSERT INTO checkpoints VALUES (?, ?, ?)", (at.isoformat(), encoded(audit), encoded(reconciled)))
    state["ledger"] = reconciled
    state["audit"].append(audit)


def run(root, fixture, *, stop_after=None, book=None):
    if fixture["kind"] != "synthetic_fake_broker":
        raise ValueError("worker supports only a synthetic fake broker fixture")
    plans = fixture["plans"]
    if (sum(p["role"] == "candidate" for p in plans) > 1 or len({p["symbol"] for p in plans}) != len(plans)
            or not all(p["role"] in {"held", "candidate", "observe"} for p in plans)):
        raise ValueError("expected at most one new entry scenario and unique symbols")
    for plan in plans:
        session(plan["entry_day"])
        if not SYMBOL.fullmatch(plan["symbol"]):
            raise ValueError("invalid synthetic instrument")
        integer(plan["quantity"], 1, 10**9)
        if not numeric(plan["basis"]) or plan["basis"] <= 0:
            raise ValueError("invalid fake holding basis")
        for key in ("stop_loss", "take_profit"):
            if plan[key] is not None:
                fraction(plan[key])
    reference = {"fixture_sha256": digest(fixture)}
    event_times = [timestamp(event["at"]) for event in fixture["events"]]
    if not event_times or event_times != sorted(set(event_times)):
        raise ValueError("rehearsal requires strictly increasing events")
    if book is not None:
        plan = book["plan"]
        day = plan["session"]["date"]
        roles = {row["symbol"]: "held" for row in plan["holdings"]}
        roles.update({row["symbol"]: "candidate" if row["role"] == "active" else row["role"]
                      for row in plan["candidates"]})
        if (plan["mode"] != "synthetic" or any(roles.get(p["symbol"]) != p["role"] for p in plans) or any(
                timestamp(e["at"]).date().isoformat() != day for e in fixture["events"] if e["phase"] != "after_close")):
            raise ValueError("rehearsal requires a matching synthetic MNF session and symbols")
        reference.update(plan_id=book["plan_id"], day=day, plan_evidence=book["plan"]["evidence"], scenarios=book["scenarios"])
    identity = digest(reference)
    path = order_ledger.directory(root.resolve(), identity)
    candidate = next((p for p in plans if p["role"] == "candidate"), None)
    approvals = fixture["approvals"]
    if approvals:
        if not candidate or approvals != {digest(candidate): entry_approval(candidate)}:
            raise ValueError("synthetic approval differs from the frozen candidate scope")
        if (not numeric(candidate["limit_price"]) or candidate["limit_price"] <= 0 or
                timestamp(candidate["expires_at"]).date().isoformat() != candidate["entry_day"]):
            raise ValueError("invalid synthetic approval price or expiry")
    initial = {p["symbol"]: p["quantity"] for p in plans if p["role"] == "held"}
    broker = FakeBroker(path / "broker" / "state.json", initial)
    with locked(path), order_ledger.connect(path, reference=reference) as db:
        with db:
            db.executemany("INSERT OR IGNORE INTO approvals(plan_sha256, scope, granted_at) VALUES (?, ?, ?)",
                           ((key, encoded(scope), event_times[0].isoformat()) for key, scope in approvals.items()))
        events = fixture["events"][:stop_after]
        state = order_ledger.as_of(db)
        for event in events[len(state["audit"]):]:
            _step(db, state, broker, fixture, event)
        return {**state, "rehearsal_id": identity, "reference": reference,
                "execution": "fake_broker", "live_orders": 0}


def backup(root, identity, target_root):
    source = order_ledger.directory(root.resolve(), identity)
    target = order_ledger.directory(target_root.resolve(), identity)
    if target == source:
        raise ValueError("restore into a separate store")
    with locked(source), order_ledger.connect(source) as db, locked(target.parent):
        if target.exists():
            raise ValueError("restore target already exists")
        with TemporaryDirectory(dir=target.parent) as folder:
            staged = Path(folder) / "restore"
            staged.mkdir(mode=0o700)
            with closing(sqlite3.connect(staged / "ledger.sqlite3")) as snapshot:
                db.backup(snapshot)
                if snapshot.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                    raise ValueError("rehearsal backup failed integrity check")
            if (source / "broker" / "state.json").exists():
                write(staged / "broker" / "state.json", read(source / "broker" / "state.json"))
            staged.rename(target)
    return target
