"""Narrow, local Unix-socket interface for the Hermes notification account."""

import argparse
from collections import Counter
from datetime import timedelta
import json
import os
from pathlib import Path
import re
import socket
import socketserver
import sqlite3

from runtime.ops.delivery import DeliveryQueue
from runtime.core import mnf_operations as mnf
from runtime.core.mnf_decisions import OPTIONS
from runtime.core.common import DIGEST, now, read, session, timestamp


MAX_LINE = 16_384
MAX_RESPONSE = 131_072
SOCKET = "/run/investment-os.sock"
VIEWS = {"home", "brief", "day", "options", "week", "outcomes", "prep"}
CALENDAR = Path("/etc/investment-os/calendar.json")


def message(file, max_size=MAX_LINE):
    line = file.readline(max_size + 1)
    if not line.endswith(b"\n") or len(line) > max_size:
        raise ValueError("invalid message size or framing")
    result = json.loads(line)
    if not isinstance(result, dict):
        raise ValueError("expected a message object")
    return result


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode() + b"\n"


def call(path, payload):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(5)
        client.connect(str(path))
        client.sendall(encoded(payload))
        with client.makefile("rb") as stream:
            return message(stream, MAX_RESPONSE)


def configured_identity():
    return {key: os.environ.get(f"MNF_TELEGRAM_{key.upper()}", "") for key in ("user_id", "chat_id")}


def _summarize_prep_artifacts(store: Path, day: str) -> dict:
    prep_dir = store / "mnf" / "prep" / day
    artifacts = {}
    for kind in ("survey", "screen", "draft", "ingest"):
        path = prep_dir / f"{kind}.json"
        if not path.is_file():
            continue
        data = read(path)
        if kind == "survey":
            artifacts[kind] = {
                "status": data.get("status"),
                "prep_pass": data.get("prep_pass", "confirmed"),
                "finality": data.get("finality"),
                "top_confirmed_sectors": [row.get("code") for row in data.get("sectors_confirmed_ranked", ())[:5]],
                "top_intraday_sectors": [row.get("code") for row in data.get("sectors_intraday_ranked", ())[:5]],
                "warnings": data.get("warnings", []),
            }
        elif kind == "screen":
            artifacts[kind] = {
                "status": data.get("status"),
                "prep_pass": data.get("prep_pass", "confirmed"),
                "rule_version": data.get("rule_version"),
                "eligible_candidates": data.get("eligible_candidates", []),
                "warnings": data.get("warnings", []),
            }
        elif kind == "draft":
            plan_obj = data.get("plan") or {}
            entry_obj = plan_obj.get("entry") if isinstance(plan_obj, dict) else None
            artifacts[kind] = {
                "status": data.get("status"),
                "execution_mode": data.get("execution_mode"),
                "entry_symbol": entry_obj.get("symbol") if isinstance(entry_obj, dict) else None,
                "needs_cio_approval": data.get("needs_cio_approval", []),
            }
        else:
            artifacts[kind] = {
                "status": data.get("status"),
                "available_at": data.get("available_at"),
                "exception_count": len(data.get("exceptions") or ()),
            }
    return {"day": day, "available_artifacts": sorted(artifacts), "artifacts": artifacts, "order_authorized": False}


def request_summary(row):
    return {**{key: row[key] for key in ("request_id", "scope", "symbol", "excluded_options", "cio_record")},
            "deadline": timestamp(row["deadline"]).isoformat() if row["deadline"] else None,
            "has_correction": any(item["kind"] == "correction" for item in row["exceptions"])}


def option_view(row):
    return {**request_summary(row), **{key: row[key] for key in ("options", "allows_other", "order_authorized")},
            "evidence": {key: safe_evidence(item) for key, item in row["evidence"].items()}}


def stage_view(result):
    details = {key: result[key] for key in ("plan_id", "as_of", "prior_plan_id", "prior_post_close_id", "order_authorized")}
    details["entry"] = {key: val for key, val in result["next_checks"]["entry"].items()
                        if key in {"status", "symbol", "phase"}}
    plan = result.get("plan")
    if plan is None:
        details["mode"] = result["mode"]
        details["holdings"] = [{"symbol": row["symbol"], "status": row["impact"]}
                               for row in result["holding_impact"]["holdings"]]
        details["pre_open"] = {key: result["changes"][key] for key in ("record_id", "status", "finality")}
        details["pre_open"]["evidence"] = safe_evidence(result["changes"]["evidence"])
        plan = result["candidates_and_prohibitions"]
        details["market_permission"] = plan["market_plan"]["permission"]
    else:
        details["mode"] = plan["mode"]
        details["market_permission"] = next((step["record"]["value"]["permission"]
                                             for step in reversed(result["intraday"])
                                             if "permission" in step["record"]["value"]), plan["market"]["permission"])
        details["intraday_permission_changed"] = any("permission" in step["record"]["value"]
                                                      for step in result["intraday"])
        details["stop_today"] = any(step["record"]["value"].get("stop_today") is True
                                    for step in result["intraday"])
        details["pre_open"] = result["pre_open_status"]
        details["intraday_count"] = len(result["intraday"])
        details["intraday"] = [{"record_id": step["record"]["record_id"],
                                 "evidence": safe_evidence(step["record"]["value"]["evidence"]),
                                 "entry": {key: val for key, val in step["entry"].items()
                                           if key in {"status", "symbol", "phase"}},
                                 "protection": [{key: item[key] for key in ("symbol", "status", "planned_response", "basis")
                                                 if key in item} for item in step["held_protection"]]}
                               for step in result["intraday"][-3:]]
        close = result["post_close"]
        value = close["value"] if close else None
        details["post_close"] = {"status": result["post_close_status"],
                                 "record_id": close["record_id"] if close else None,
                                 "metrics": value["metrics"] if value else None,
                                 "evidence": safe_evidence(value["evidence"]) if value else None,
                                 "adherence": dict(Counter(row["adherence"] for row in value["actions"])) if value else {},
                                 "assessment": {symbol: {"thesis": row["thesis"], "decision": row["decision"]}
                                                for symbol, row in value["held_decisions"].items()} if value else {}}
        details["holdings"] = [{key: item[key] for key in ("symbol", "status", "planned_response", "basis") if key in item}
                               for item in result["close_protection"]] if close else (
            [dict(item) for item in details["intraday"][-1]["protection"]] if details["intraday"] else [
                {"symbol": row["symbol"], "status": "information_missing"} for row in plan["holdings"]])
        details["deferred_candidates"] = [row["symbol"] for row in result["deferred_candidates"]]
        if details["intraday"] and not close:
            latest = result["intraday"][-1]["record"]["value"]["evidence"]
            details["holding_observation"] = safe_evidence(latest)
            if latest.get("fresh_until") and timestamp(result["as_of"]) >= timestamp(latest["fresh_until"]):
                for holding in details["holdings"]:
                    if holding["status"] in {"condition_met", "conditions_unmet"}:
                        holding["status"] = "stale"
                        holding.pop("planned_response", None)
    details["candidates"] = [{key: row[key] for key in ("symbol", "role")} for row in plan["candidates"]]
    details["prohibition_count"] = len(plan["prohibitions"])
    details["plan_evidence"] = safe_evidence(result.get("plan_evidence", plan.get("evidence")))
    details["decision_requests"] = [request_summary(row) for row in result["decision_requests"]]
    details["decision_requests_count"] = len(result["decision_requests"])
    details["decisions"] = [{"symbol": row["request"]["symbol"], "scope": row["request"]["scope"],
                             "choice": choice_label(row["value"]["option_id"]),
                             "at": timestamp(row["value"]["evidence"]["at"]).isoformat()} for row in result["decisions"]]
    details["accepted_corrections"] = len(plan.get("weekly_correction", {}).get("accepted", []))
    return details


def safe_evidence(evidence):
    if evidence is None:
        return None
    source = evidence["source"]
    public_label = next((name for name in ("KIS", "KRX", "DART", "ECB") if source == name or source.startswith(name + " ")),
                        "원장에 보존된 근거")
    return {"source": public_label, "finality": evidence["finality"],
            **{key: timestamp(evidence[key]).isoformat() for key in ("at", "available_at")}}


def choice_label(option):
    return OPTIONS.get(option, ("다른 의견",))[0]


def stage_snapshot(store, day, at):
    book = read(store / "mnf" / "days" / day / "plan.json")
    _, _, opening, closing = mnf._session(book["plan"]["session"])
    current = timestamp(at)
    phase = "pre_open" if current < opening else "intraday" if current < closing else "post_close"
    load = mnf.briefing if phase == "pre_open" else mnf.day_view
    snapshot = stage_view(load(store, day, at=at))
    snapshot["phase"] = phase
    return snapshot


def observation_status(store, day, at):
    receipts = {}
    slots = ["pre_open", "open_gap", "entry_check", "intraday", "afternoon_risk", "overnight_risk", "post_close"]
    obs_dir = store / "observations" / day
    if obs_dir.is_dir():
        for extra in sorted(obs_dir.glob("intraday_*/receipt.json")):
            if extra.parent.name not in slots:
                slots.append(extra.parent.name)
    for phase in slots:
        try:
            row = read(obs_dir / phase / "receipt.json")
        except FileNotFoundError:
            continue
        if row.get("available_at") is None or timestamp(row["available_at"]) <= timestamp(at):
            receipts[phase] = row["status"]
    return receipts


class Runtime:
    def __init__(self, store, identity, calendar=CALENDAR):
        self.store = store
        self.calendar = calendar
        self.identity = {key: identity[key] for key in ("user_id", "chat_id")}
        if any(not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", value)
               for value in self.identity.values()):
            raise ValueError("expected a configured Telegram user and personal chat ID")
        self.queue = DeliveryQueue(store / "delivery.sqlite3")

    def home(self, day, at):
        current = timestamp(at)
        today = current.date().isoformat()
        calendar = read(self.calendar) if self.calendar.is_file() else {}
        enrolled = next((row for row in calendar.get("sessions", []) if row["date"] == day), None)
        try:
            snapshot = stage_snapshot(self.store, day, at)
        except FileNotFoundError:
            snapshot = None
        except ValueError:
            if day <= today:
                raise
            snapshot = None
        if snapshot:
            state = "ready"
        elif day in calendar.get("holidays", []):
            state = "holiday"
        elif day > today:
            return {"state": "future", "day": day, "as_of": at}
        else:
            state = "missing_plan" if enrolled else "unknown_calendar"
        plans = list((self.store / "mnf" / "days").glob("*/plan.json"))
        history = [path.parent.name for path in plans if path.parent.name < min(day, today)
                   and any((path.parent / "post_close").glob("*.json"))]
        weeks = [path.parent.name for path in (self.store / "mnf" / "weeks").glob("*/review.json")
                 if path.parent.name <= min(day, today)]
        successor = None
        if snapshot and snapshot["phase"] == "post_close":
            for path in sorted(plans):
                if path.parent.name <= day:
                    continue
                book = read(path)
                if book["prior_plan_id"] == snapshot["plan_id"]:
                    try:
                        mnf._check_cutoff(book, current)
                    except ValueError:
                        continue
                    successor = path.parent.name
                    break
        return {"state": state, "day": day, "as_of": at, "snapshot": snapshot,
                "opening": timestamp(enrolled["open"]).isoformat() if enrolled and "open" in enrolled else None,
                "read_only": day != today or bool(snapshot and snapshot["mode"] != "forward"),
                "observations": observation_status(self.store, day, at),
                "delivery": self.queue.activity(self.identity["chat_id"], day),
                "recent_day": max(history, default=None), "recent_week": max(weeks, default=None),
                "successor": successor}

    def dispatch(self, packet):
        operation = packet["op"]
        if operation == "delivery_claim":
            if set(packet) != {"op"}:
                raise ValueError("invalid delivery claim")
            return self.queue.claim(self.identity["chat_id"])
        if operation == "delivery_finish":
            values = {key: value for key, value in packet.items() if key != "op"}
            return self.queue.finish(self.identity["chat_id"], **values)
        if any(packet.get(key) != val for key, val in self.identity.items()):
            raise ValueError("unrecognized Telegram identity")
        if operation not in VIEWS | {"decide"}:
            raise ValueError("method is outside the operation interface")
        at = now()
        try:
            day = session(packet.get("day", at[:10]) if operation == "home" else packet["day"])
        except ValueError as exc:
            raise ValueError("expected an ISO trading date") from exc
        if operation == "home":
            return self.home(day, at)
        if operation == "prep":
            return _summarize_prep_artifacts(self.store, day)
        if operation == "brief":
            book = read(self.store / "mnf" / "days" / day / "plan.json")
            opening = timestamp(book["plan"]["session"]["open"])
            cutoff = min(timestamp(at), opening - timedelta(seconds=1)).isoformat()
            return stage_view(mnf.briefing(self.store, day, at=packet.get("at", cutoff)))
        if operation == "day":
            return stage_view(mnf.day_view(self.store, day, at=packet.get("at", at)))
        if operation == "outcomes":
            result = mnf.day_view(self.store, day, at=at, reveal=True)
            return {"mode": result["plan"]["mode"],
                    "evidence": [safe_evidence(row["value"]["evidence"]) for row in result["outcomes"]]}
        if operation == "week":
            review = mnf.week(self.store, day)
            return {**{key: review[key] for key in ("monday", "review_id", "metrics", "missing_sessions", "errors",
                                                   "order_authorized")},
                    "sessions": [{key: row[key] for key in ("day", "mode")} for row in review["sessions"]],
                    "correction_count": len(review["next_week_proposed_prohibitions"])}
        request_id = packet["request_id"]
        short_id = isinstance(request_id, str) and re.fullmatch(r"[a-f0-9]{12}", request_id) is not None
        if not isinstance(request_id, str) or not DIGEST.fullmatch(request_id) and not (operation == "options" and short_id):
            raise ValueError("expected the complete request ID")
        if operation == "options":
            selected = mnf.options(self.store, day, request_id, [], at=packet.get("at", at), allow_prefix=short_id)
            view = option_view(selected)
            book = read(self.store / "mnf" / "days" / day / "plan.json")
            view["mode"] = book["plan"]["mode"]
            view["can_record"] = False
            if view["mode"] == "forward" and day == timestamp(at).date().isoformat() and (
                    selected["deadline"] is None or timestamp(at) < timestamp(selected["deadline"])):
                try:
                    current = mnf.options(self.store, day, selected["request_id"], [], at=at)
                except ValueError:
                    pass
                else:
                    view["can_record"] = current["cio_record"] is None
            if selected["cio_record"]:
                saved = read(self.store / "mnf" / "days" / day / "decision" / f"{selected['cio_record']}.json")
                view["saved_choice"] = choice_label(saved["value"]["option_id"])
            return view
        reason, choice = packet["reason"].strip(), packet["option_id"]
        if not reason or len(reason) > 500 or not re.fullmatch(r"[a-z_]{1,32}", choice) or "at" in packet:
            raise ValueError("provide a current option and research reason")
        book = read(self.store / "mnf" / "days" / day / "plan.json")
        if book["plan"]["mode"] != "forward":
            raise ValueError("only a forward plan can accept a Telegram research reply")
        receipt = mnf.record(self.store, day, "decision", {
            "request_id": request_id, "option_id": choice, "reason": reason, "decided_by": "CIO · Telegram DM",
            "evidence": {"source": "인증된 Telegram CIO 연구 답변", "at": at, "available_at": at, "finality": "final"},
        }, one_cio_reply=True)
        return {"status": "research_reply_saved", "record_id": receipt["record_id"], "order_authorized": False}


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        try:
            result = self.server.runtime.dispatch(message(self.rfile))
            response = {"ok": True, "result": result}
        except ValueError as exc:
            reason = str(exc) if type(exc) is ValueError else "잘못된 요청"
            response = {"ok": False, "reason": reason}
        except (OSError, sqlite3.Error, KeyError, TypeError, AttributeError):
            response = {"ok": False, "reason": "자료가 없거나 요청을 처리할 수 없습니다."}
        payload = encoded(response)
        if len(payload) > MAX_RESPONSE:
            payload = encoded({"ok": False, "reason": "조회 범위가 너무 큽니다. 개별 요청을 조회하세요."})
        self.wfile.write(payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True, type=Path)
    args = parser.parse_args()
    if os.environ.get("LISTEN_PID") != str(os.getpid()) or os.environ.get("LISTEN_FDS") != "1":
        parser.error("requires the private systemd socket")
    gateway = socketserver.UnixStreamServer(SOCKET, Handler, bind_and_activate=False)
    with gateway:
        gateway.socket.close()
        gateway.socket = socket.socket(fileno=3)
        gateway.runtime = Runtime(args.store, configured_identity())
        gateway.serve_forever()


if __name__ == "__main__":
    main()
