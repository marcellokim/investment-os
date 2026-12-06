"""Run the MNF index observation stages for an explicitly enrolled calendar."""

import argparse
from datetime import timedelta
from pathlib import Path
import json
import os
import re

from ops.mnf_delivery import DeliveryQueue
from research import mnf_operations as mnf
from research.scenarios.data import digest, locked, now, read, timestamp, write


MARKETS = {"KOSPI": "0001", "KOSDAQ": "1001"}
OBSERVATION_WINDOW = timedelta(minutes=5)


def input_evidence(source, observed_at, available_at, finality):
    return {"source": source, "at": observed_at, "available_at": available_at, "finality": finality}


def calendar_rows(calendar):
    source = calendar["source"]
    if not isinstance(source, str) or not source.strip():
        raise ValueError("approved calendar requires an official source reference")
    dates = set()
    for row in calendar["sessions"]:
        info = {**row, "source": source, "venue": "KRX"}
        day, previous, opening, closing = mnf._session(info)
        if day in dates or closing - opening < timedelta(hours=1):
            raise ValueError("duplicate date or invalid observation window")
        dates.add(day)
        yield info, previous, {"pre_open": opening - timedelta(minutes=10),
                              "intraday": opening + timedelta(hours=1), "post_close": closing + timedelta(minutes=15)}


def ensure_plan(root, session, at):
    path = root / "mnf" / "days" / session["date"] / "plan.json"
    if path.is_file():
        book = read(path)
        for key in ("date", "venue", "open", "close", "previous_close"):
            if book["plan"]["session"][key] != session[key]:
                raise ValueError("frozen plan and approved calendar disagree")
        return book
    return mnf.freeze(root, {
        "mode": "forward", "session": session, "evidence": input_evidence(session["source"], at, at, "final"),
        "prepared_by": "MNF index observation", "market": {"permission": "unknown", "groups": [],
                                                                "context": "장중 지수 자료 검증"},
        "sectors": "업종 입력 미수집", "holdings": [], "candidates": [], "watchlist_limit": 1,
        "entry": None, "no_entry_reason": "지수 관찰용 계획", "prohibitions": ["조회·기록 범위"],
    })


def collect(previous, phase, fetch, clock):
    requested_at = clock()
    replies = {}
    for market, code in MARKETS.items():
        query = {"op": "index_daily", "code": code, "through": previous} if phase == "pre_open" else {
            "op": "index_snapshot", "code": code}
        try:
            replies[market] = fetch(query)
        except (OSError, ValueError) as exc:
            replies[market] = {"status": "error", "error_type": type(exc).__name__}
    return {"requested_at": requested_at, "available_at": clock(), "replies": replies}


def record_stage(root, book, previous, phase, raw, *, deadline):
    day, plan = book["plan"]["session"]["date"], book["plan"]
    requested, available = (raw[k] for k in ("requested_at", "available_at"))
    if timestamp(available) >= deadline:
        return "late", None
    ok = [item for item in raw["replies"].values() if item.get("status") == "ok"]
    finality = "provisional" if len(ok) == len(MARKETS) else "missing"
    if phase == "pre_open":
        finality = "final" if len(ok) == len(MARKETS) and all(
            item.get("bars") and item["bars"][-1].get("date") == previous for item in ok) else "missing"
    evidence = input_evidence(f"KIS 지수/{day}/{phase}", requested, available, finality)
    value = {"evidence": evidence}
    if phase == "pre_open":
        value.update(dict.fromkeys(mnf.PRE_OPEN, "지수 관찰 범위 외 근거는 별도 확인"),
                     domestic_market="전일 지수 일봉 조회", exceptions=[], user_checked=None)
    elif phase == "intraday":
        value.update(checkpoint="holding_structure", checks={}, exceptions=[], user_checked=None)
    else:
        value.update(dict.fromkeys(mnf.POST_CLOSE, "지수 스냅샷과 운용 기록 확인"), checks={}, actions=[],
                     held_decisions={row["symbol"]: {"thesis": "unknown", "decision": "manual_required",
                                                   "reason": "지수 관찰에 종목별 보유 근거가 없음"}
                                     for row in plan["holdings"]}, metrics=dict.fromkeys(mnf.METRICS))
    return finality, mnf.record(root, day, phase, value)["record_id"]


def tick(root, calendar, fetch, *, clock=now, chat_id=None):
    if chat_id is not None and not re.fullmatch(r"[1-9][0-9]{0,19}", chat_id):
        raise ValueError("invalid enrolled Telegram chat ID")
    rows = list(calendar_rows(calendar))
    observed = timestamp(clock())
    queue = None
    results = []
    for session, previous, slots in rows:
        day = session["date"]
        if day > observed.date().isoformat():
            continue
        for phase, opening in slots.items():
            if observed < opening:
                continue
            path = root / "observations" / day / phase
            with locked(path):
                result, raw_path = path / "receipt.json", path / "evidence.json"
                if result.is_file():
                    receipt = read(result)
                else:
                    deadline = opening + OBSERVATION_WINDOW
                    if timestamp(clock()) >= deadline:
                        status, record_id = ("late" if raw_path.is_file() else "missed"), None
                    else:
                        try:
                            book = ensure_plan(root, session, clock())
                            if raw_path.is_file():
                                raw = read(raw_path)
                            else:
                                raw = collect(previous.date().isoformat(), phase, fetch, clock)
                                write(raw_path, raw)
                            status, record_id = record_stage(root, book, previous.date().isoformat(), phase,
                                                             raw, deadline=deadline)
                        except (FileNotFoundError, KeyError, ValueError) as exc:
                            status, record_id = f"blocked_{type(exc).__name__}", None
                    receipt = {"day": day, "phase": phase, "status": status, "record_id": record_id}
                    write(result, receipt)
                if chat_id and (phase != "intraday" or receipt["status"] != "provisional"):
                    queue = queue or DeliveryQueue(root / "delivery.sqlite3")
                    queue.enqueue(digest([chat_id, receipt]), chat_id, f"MNF {day} {phase} · {receipt['status']}\n"
                                  + (f"기록 {receipt['record_id'][:12]} · /mnf_day {day}"
                                     if receipt["record_id"] else "관측·계획 상태 확인 필요"))
                results.append(receipt)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True, type=Path)
    parser.add_argument("--calendar", required=True, type=Path)
    args = parser.parse_args()
    from ops.kis_market_service import ADDRESS, request
    result = tick(args.store, read(args.calendar), lambda query: request(ADDRESS, query),
                  chat_id=os.environ.get("MNF_TELEGRAM_CHAT_ID"))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
