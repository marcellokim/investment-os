"""Narrow, local Unix-socket interface for the Hermes notification account."""

import argparse
from datetime import timedelta
import json
import os
from pathlib import Path
import re
import socket
import socketserver
import sqlite3

from ops.mnf_delivery import DeliveryQueue
from research import mnf_operations as mnf
from research.scenarios.data import DIGEST, now, read, session, timestamp


MAX_LINE = 16_384
SOCKET = "/run/investment-os.sock"
VIEWS = {"brief", "day", "options", "week"}


def message(file):
    line = file.readline(MAX_LINE + 1)
    if not line.endswith(b"\n") or len(line) > MAX_LINE:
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
            return message(stream)


def configured_identity():
    return {key: os.environ.get(f"MNF_TELEGRAM_{key.upper()}", "") for key in ("user_id", "chat_id")}


def request_summary(row):
    return {**{key: row[key] for key in ("request_id", "scope", "symbol", "deadline", "excluded_options", "cio_record")},
            "has_correction": any(item["kind"] == "correction" for item in row["exceptions"])}


def option_view(row):
    return {**request_summary(row), **{key: row[key] for key in ("options", "allows_other", "order_authorized")},
            "evidence": {key: safe_evidence(item) for key, item in row["evidence"].items()}}


def stage_view(result):
    details = {key: result[key] for key in ("plan_id", "as_of", "prior_plan_id", "prior_post_close_id", "order_authorized")}
    details["entry"] = {key: val for key, val in result["next_checks"]["entry"].items()
                        if key in {"status", "symbol", "phase"}}
    if "changes" in result:
        details["mode"] = result["mode"]
        details["holdings"] = [{"symbol": row["symbol"], "status": row["impact"]}
                               for row in result["holding_impact"]["holdings"]]
        details["pre_open"] = {key: result["changes"][key] for key in ("record_id", "status", "finality")}
        details["pre_open"]["evidence"] = safe_evidence(result["changes"]["evidence"])
    else:
        details["mode"] = result["plan"]["mode"]
        details["pre_open"] = result["pre_open_status"]
        details["intraday_count"] = len(result["intraday"])
        details["intraday"] = [{"record_id": step["record"]["record_id"],
                                 "evidence": safe_evidence(step["record"]["value"]["evidence"]),
                                 "protection": [{key: item[key] for key in ("symbol", "status", "planned_response", "basis")
                                                 if key in item} for item in step["held_protection"]]}
                               for step in result["intraday"][-3:]]
        close = result["post_close"]
        details["post_close"] = {"status": result["post_close_status"],
                                 "record_id": close["record_id"] if close else None,
                                 "metrics": close["value"]["metrics"] if close else None,
                                 "evidence": safe_evidence(close["value"]["evidence"]) if close else None}
        details["holdings"] = [{key: item[key] for key in ("symbol", "status", "planned_response", "basis") if key in item}
                               for item in result["close_protection"]] if close else (
            details["intraday"][-1]["protection"] if details["intraday"] else [])
    details["decision_requests"] = [request_summary(row) for row in result["decision_requests"]]
    details["decision_requests_count"] = len(result["decision_requests"])
    return details


def safe_evidence(evidence):
    if evidence is None:
        return None
    source = evidence["source"]
    public_label = next((name for name in ("KIS", "KRX", "DART", "ECB") if source == name or source.startswith(name + " ")),
                        "원장에 보존된 근거")
    return {"source": public_label, **{key: evidence[key] for key in ("at", "available_at", "finality")}}


class Runtime:
    def __init__(self, store, identity):
        self.store = store
        self.identity = {key: identity[key] for key in ("user_id", "chat_id")}
        if any(not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", value)
               for value in self.identity.values()):
            raise ValueError("expected a configured Telegram user and personal chat ID")
        self.queue = DeliveryQueue(store / "delivery.sqlite3")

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
        day = session(packet["day"])
        at = now()
        if operation == "brief":
            book = read(self.store / "mnf" / "days" / day / "plan.json")
            opening = timestamp(book["plan"]["session"]["open"])
            cutoff = min(timestamp(at), opening - timedelta(seconds=1)).isoformat()
            return stage_view(mnf.briefing(self.store, day, at=packet.get("at", cutoff)))
        if operation == "day":
            return stage_view(mnf.day_view(self.store, day, at=packet.get("at", at)))
        if operation == "week":
            review = mnf.week(self.store, day)
            return {key: review[key] for key in ("monday", "review_id", "metrics", "missing_sessions", "errors",
                                                "order_authorized")}
        request_id = packet["request_id"]
        short_id = isinstance(request_id, str) and re.fullmatch(r"[a-f0-9]{12}", request_id) is not None
        if not isinstance(request_id, str) or not DIGEST.fullmatch(request_id) and not (operation == "options" and short_id):
            raise ValueError("expected the complete request ID")
        if operation == "options":
            selected = mnf.options(self.store, day, request_id, [], at=packet.get("at", at), allow_prefix=short_id)
            view = option_view(selected)
            view["can_record"] = False
            if day == timestamp(at).date().isoformat() and (
                    selected["deadline"] is None or timestamp(at) < timestamp(selected["deadline"])):
                try:
                    current = mnf.options(self.store, day, selected["request_id"], [], at=at)
                except ValueError:
                    pass
                else:
                    view["can_record"] = current["cio_record"] is None
            return view
        reason, choice = packet["reason"].strip(), packet["option_id"]
        if not reason or len(reason) > 500 or not re.fullmatch(r"[a-z_]{1,32}", choice) or "at" in packet:
            raise ValueError("provide a current option and research reason")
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
        if len(payload) > MAX_LINE:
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
