"""Run the MNF index observation stages for an explicitly enrolled calendar."""

import argparse
from datetime import timedelta
from pathlib import Path
import json
import os
import re

from ops.mnf_delivery import DeliveryQueue
from ops.mnf_gateway import observation_status, stage_snapshot
from ops.hermes_mnf.presentation import OBSERVATIONS, PHASES, entry_line, holding_line, priority, scope, timing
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
    holidays = calendar.get("holidays", [])
    if not isinstance(holidays, list) or len(set(holidays)) != len(holidays):
        raise ValueError("list explicit confirmed holidays without duplicates")
    for day in holidays:
        mnf.session(day)
    for row in calendar["sessions"]:
        info = {**row, "source": source, "venue": "KRX"}
        day, previous, opening, closing = mnf._session(info)
        if day in dates or day in holidays or closing - opening < timedelta(hours=1):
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


def enqueue_notices(queue, root, chat_id, day, receipts, at, closing):
    try:
        snapshot = stage_snapshot(root, day, at)
    except FileNotFoundError:
        snapshot = None
    for receipt in receipts:
        phase, status = receipt["phase"], receipt["status"]
        if phase == "intraday":
            continue
        label = "장전 점검" if phase == "pre_open" else "장후 복기"
        text = [f"{day} · Investment OS · {label} · {at[11:16]} KST 확인"]
        if status in OBSERVATIONS or status.startswith("blocked_"):
            text.append(OBSERVATIONS.get(status, "운용 점검 필요 · 고정 계획 또는 자료를 확인해 주세요."))
        elif status == "provisional":
            text.append("잠정 자료로 기록했어요. 확정 판정은 근거 확인 뒤에 표시돼요.")
        elif status == "final":
            text.append("관측 자료를 기록했어요.")
        if snapshot and snapshot["phase"] == phase:
            urgent = [holding_line(row) for row in snapshot["holdings"]
                      if row["status"] in {"condition_met", "review_required"}]
            text[1:1] = urgent[:2]
            if len(urgent) > 2:
                text.append(f"보유 보호 확인 {len(urgent)}건")
            text.append(entry_line(snapshot))
            pending = [row for row in snapshot["decision_requests"] if not row["cio_record"]]
            if pending:
                first = min(pending, key=priority)
                text.append(f"CIO 검토 {len(pending)}건 · {scope(first)} {first['symbol']}{timing(first)}")
        text += ["", "/invest 오늘 · 검토와 근거 보기", f"/invest_day {day} 거래일 기록"]
        legacy = {key: val for key, val in receipt.items() if key != "available_at"}
        queue.enqueue(digest([chat_id, legacy]), chat_id, "\n".join(text))

    if timestamp(at) >= closing or snapshot and snapshot["phase"] != "intraday":
        return
    observations = observation_status(root, day, at)
    labels = []
    if (status := observations.get("intraday")) in OBSERVATIONS or status and status.startswith("blocked_"):
        labels.append(f"장중 관측 · {OBSERVATIONS.get(status, '계획 또는 자료 확인 필요')}")
    if snapshot:
        labels[0:0] = sorted(holding_line(row) for row in snapshot["holdings"]
                             if row["status"] in {"condition_met", "review_required"})
        if snapshot["intraday_permission_changed"] and snapshot["entry"]["status"] == "new_risk_blocked":
            labels.append(entry_line(snapshot))
        if snapshot.get("holding_observation", {}).get("finality") == "conflicting":
            labels.append("장중 자료 상충 · 오늘 기록에서 근거 확인")
        active = sorted((row for row in snapshot["decision_requests"] if not row["cio_record"] and
                         (row["deadline"] is None or timestamp(at) < timestamp(row["deadline"]))), key=priority)
        labels += [f"CIO 검토 · {scope(row)} {row['symbol']}{timing(row)}" +
                   (" · 정정 영향 확인" if row["has_correction"] else " · 미해결 예외"
                    if row["excluded_options"].get("confirm_candidate") == "unresolved_exception" else "")
                   for row in active]
    lines = labels[:4] or ["직전 확인 항목이 현재 목록에서 해제됐어요. 처리 내역은 오늘 기록에서 확인하세요."]
    if len(labels) > 4:
        lines.append(f"외 {len(labels) - 4}건 · 오늘 기록에서 보기")
    text = "\n".join([f"{day} · Investment OS · 장중 상태 변경 · {at[11:16]} KST", *lines, "", "/invest 현재 검토 열기"])
    queue.transition(day, chat_id, json.dumps(labels, ensure_ascii=False), text)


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
        stage_receipts = []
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
                    receipt = {"day": day, "phase": phase, "status": status, "record_id": record_id,
                               "available_at": clock()}
                    write(result, receipt)
                stage_receipts.append(receipt)
                results.append({key: val for key, val in receipt.items() if key != "available_at"})
        if chat_id and day == observed.date().isoformat():
            queue = queue or DeliveryQueue(root / "delivery.sqlite3")
            enqueue_notices(queue, root, chat_id, day, stage_receipts, clock(), timestamp(session["close"]))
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
