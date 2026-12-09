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
_HOLDING_ALERT_STATUSES = frozenset({"condition_met", "review_required", "missing", "halted", "no_trade"})


def input_evidence(source, observed_at, available_at, finality, *, fresh_until=None):
    data = {"source": source, "at": observed_at, "available_at": available_at, "finality": finality}
    if fresh_until is not None:
        data["fresh_until"] = fresh_until
    return data


def _tracked_symbols(plan):
    symbols = [row["symbol"] for row in plan.get("holdings", [])]
    entry = plan.get("entry")
    if entry and entry.get("symbol"):
        symbols.append(entry["symbol"])
    return list(dict.fromkeys(symbols))


def _plan_slots(root, session, base_slots):
    slots = [("pre_open", "pre_open", base_slots["pre_open"])]
    intraday_slots = [("intraday", "intraday", base_slots["intraday"])]
    plan_file = root / "mnf" / "days" / session["date"] / "plan.json"
    if plan_file.is_file():
        try:
            book = read(plan_file)
            plan = book["plan"]
            opening = timestamp(session["open"])
            closing = timestamp(session["close"])
            entry = plan.get("entry")
            if entry:
                first_check = timestamp(entry["first_check_at"])
                if opening <= first_check < closing and first_check != base_slots["intraday"]:
                    intraday_slots.append(("entry_check", "intraday", first_check))
            has_open_holding = any(
                rule.get("basis") == "open"
                for holding in plan.get("holdings", ())
                for rule in holding.get("conditions", ())
            )
            if has_open_holding and all(item[2] != opening for item in intraday_slots):
                intraday_slots.append(("open_gap", "intraday", opening))
        except (KeyError, OSError, TypeError, ValueError):
            pass
    intraday_slots.sort(key=lambda item: (item[2], item[0]))
    slots.extend(intraday_slots)
    slots.append(("post_close", "post_close", base_slots["post_close"]))
    return slots


def _summarize_market(replies, phase):
    parts = []
    for market in MARKETS:
        item = replies.get(market)
        if not isinstance(item, dict) or item.get("status") != "ok":
            continue
        if phase == "pre_open":
            bars = item.get("bars") or []
            if bars and "index_close" in bars[-1]:
                close = bars[-1]["index_close"]
                day = bars[-1].get("date", "")
                parts.append(f"{market} {close} ({day})")
        else:
            level = item.get("index_level")
            chg = item.get("change_pct")
            if level is not None and chg is not None:
                adv, dec = item.get("advancing"), item.get("declining")
                breadth = f", 상승 {adv}/하락 {dec}" if adv is not None and dec is not None else ""
                parts.append(f"{market} {level} ({chg}%{breadth})")
    if parts:
        return " · ".join(parts)
    return "전일 지수 일봉 조회" if phase == "pre_open" else "지수 스냅샷과 운용 기록 확인"


def _wants_open_basis(plan, symbol, *, checkpoint):
    entry = plan.get("entry")
    if entry and entry.get("symbol") == symbol:
        if (entry.get("confirmation", {}).get("basis") == "open" or entry.get("entry_price_basis") == "open"):
            return checkpoint in {"open_gap", "planned_entry"}
    for holding in plan.get("holdings", ()):
        if holding.get("symbol") == symbol:
            intraday_bases = {rule.get("basis") for rule in holding.get("conditions", ()) if rule.get("basis") != "close"}
            if "open" in intraday_bases:
                return True if "last" not in intraday_bases else checkpoint == "open_gap"
    return False


def _build_checks_and_exceptions(plan, raw, *, checkpoint, closing=False):
    tracked = _tracked_symbols(plan)
    quotes = raw.get("quotes") or {}
    checks = {}
    exceptions = []
    ok_count = 0
    for symbol in tracked:
        reply = quotes.get(symbol)
        wants_open = not closing and _wants_open_basis(plan, symbol, checkpoint=checkpoint)
        basis = "close" if closing else ("open" if wants_open else "last")
        if not isinstance(reply, dict) or reply.get("status") != "ok":
            checks[symbol] = {"venue": "KRX", "basis": basis, "state": "missing", "price": None}
            continue
        raw_excl = reply.get("forced_exclusions", ())
        exclusions = ([flag for flag in raw_excl if isinstance(flag, str) and flag]
                      if isinstance(raw_excl, (list, tuple)) else [])
        tstate = reply.get("trading_state", "traded")
        if tstate == "halted" or "trading_halt" in exclusions:
            checks[symbol] = {"venue": "KRX", "basis": basis, "state": "halted", "price": None}
            ok_count += 1
        elif tstate == "no_trade":
            checks[symbol] = {"venue": "KRX", "basis": basis, "state": "no_trade", "price": None}
            ok_count += 1
        else:
            if wants_open and type(reply.get("open_krw")) is int and reply["open_krw"] > 0:
                px = reply["open_krw"]
            elif wants_open:
                basis = "last"
                px = reply.get("price_krw")
            else:
                px = reply.get("price_krw")
            if type(px) is int and px > 0:
                checks[symbol] = {"venue": "KRX", "basis": basis, "state": "traded", "price": px}
                ok_count += 1
            else:
                checks[symbol] = {"venue": "KRX", "basis": basis, "state": "missing", "price": None}
        if exclusions:
            exceptions.append({
                "kind": "market_warning",
                "scope": symbol,
                "material": None,
                "reason": "KIS 시장경고/제외 신호: " + ", ".join(exclusions),
            })
    return checks, exceptions, ok_count


def _record_prior_outcome(root, previous, raw):
    prior_path = root / "mnf" / "days" / previous
    plan_file = prior_path / "plan.json"
    if not plan_file.is_file() or not any((prior_path / "post_close").glob("*.json")):
        return
    try:
        prior_book = read(plan_file)
        prior_close = prior_book["plan"]["session"]["close"]
        summary = _summarize_market(raw["replies"], "pre_open")
        mnf.record(root, previous, "outcome", {
            "evidence": input_evidence(f"KIS 지수/{previous}/confirmed_daily", prior_close, raw["available_at"], "final"),
            "summary": f"익일 장전 확정 지수 일봉 대조: {summary}",
        })
    except (FileNotFoundError, KeyError, OSError, TypeError, ValueError):
        return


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


def collect(previous, phase, fetch, clock, *, symbols=()):
    requested_at = clock()
    replies = {}
    for market, code in MARKETS.items():
        query = {"op": "index_daily", "code": code, "through": previous} if phase == "pre_open" else {
            "op": "index_snapshot", "code": code}
        try:
            replies[market] = fetch(query)
        except (OSError, ValueError) as exc:
            replies[market] = {"status": "error", "error_type": type(exc).__name__}
    payload = {"requested_at": requested_at, "available_at": clock(), "replies": replies}
    if phase != "pre_open" and symbols:
        quotes = {}
        for symbol in symbols:
            try:
                quotes[symbol] = fetch({"op": "quote", "symbol": symbol})
            except (OSError, ValueError) as exc:
                quotes[symbol] = {"status": "error", "error_type": type(exc).__name__}
        payload["quotes"] = quotes
        payload["available_at"] = clock()
    if timestamp(payload["available_at"]) < timestamp(payload["requested_at"]):
        payload["requested_at"] = payload["available_at"]
    return payload


def record_stage(root, book, previous, phase, raw, *, deadline, slot_name=None):
    day, plan = book["plan"]["session"]["date"], book["plan"]
    requested, available = (raw[k] for k in ("requested_at", "available_at"))
    req_ts, avail_ts = timestamp(requested), timestamp(available)
    now_ts = timestamp(mnf.now())
    if avail_ts > now_ts:
        avail_ts = now_ts
        available = avail_ts.isoformat()
    if req_ts > avail_ts:
        req_ts = avail_ts
        requested = req_ts.isoformat()
    if avail_ts >= deadline:
        return "late", None
    ok = [item for item in raw["replies"].values() if item.get("status") == "ok"]
    tracked = _tracked_symbols(plan)
    checks, exceptions, ok_quotes = {}, [], 0
    checkpoint = "holding_structure"
    fresh_until = None

    if phase == "pre_open":
        finality = "final" if len(ok) == len(MARKETS) and all(
            item.get("bars") and item["bars"][-1].get("date") == previous for item in ok) else "missing"
    elif phase == "intraday":
        entry = plan.get("entry")
        if slot_name == "open_gap":
            checkpoint = "open_gap"
        elif slot_name == "entry_check":
            checkpoint = ("open_gap" if entry and timestamp(entry["first_check_at"]) == timestamp(plan["session"]["open"])
                          else "planned_entry")
        elif (entry and timestamp(entry["first_check_at"]) <= req_ts < timestamp(entry["expires_at"])):
            checkpoint = "planned_entry"
        if tracked:
            checks, exceptions, ok_quotes = _build_checks_and_exceptions(plan, raw, checkpoint=checkpoint)
            if len(ok) < len(MARKETS):
                exceptions.append({
                    "kind": "data_missing",
                    "scope": "market",
                    "material": True,
                    "reason": "장중 지수 스냅샷 미수신",
                })
            finality = "final" if ok_quotes > 0 else "missing"
            fresh_until = (avail_ts + OBSERVATION_WINDOW).isoformat()
        else:
            finality = "provisional" if len(ok) == len(MARKETS) else "missing"
    else:
        if tracked:
            checks, exceptions, _ = _build_checks_and_exceptions(plan, raw, checkpoint="post_close", closing=True)
        finality = "provisional" if len(ok) == len(MARKETS) else "missing"

    source_tag = slot_name or phase
    source_label = f"KIS 시세/{day}/{source_tag}" if tracked and phase != "pre_open" else f"KIS 지수/{day}/{source_tag}"
    evidence = input_evidence(source_label, requested, available, finality, fresh_until=fresh_until)
    value = {"evidence": evidence}
    market_note = _summarize_market(raw["replies"], phase)
    if phase == "pre_open":
        value.update(dict.fromkeys(mnf.PRE_OPEN, "지수 관찰 범위 외 근거는 별도 확인"),
                     domestic_market=market_note, exceptions=[], user_checked=None)
    elif phase == "intraday":
        value.update(checkpoint=checkpoint, checks=checks, exceptions=exceptions, user_checked=None)
    else:
        warn_by_symbol = {}
        for item in exceptions:
            warn_by_symbol.setdefault(item["scope"], []).append(item["reason"])
        value.update(dict.fromkeys(mnf.POST_CLOSE, market_note), checks=checks, actions=[],
                     held_decisions={row["symbol"]: {"thesis": "unknown", "decision": "manual_required",
                                                   "reason": ("장후 확정 종가 및 보유 가설 별도 확인"
                                                              + (f" ({'; '.join(warn_by_symbol[row['symbol']])})"
                                                                 if row["symbol"] in warn_by_symbol else ""))}
                                     for row in plan["holdings"]}, metrics=dict.fromkeys(mnf.METRICS))
    record_id = mnf.record(root, day, phase, value)["record_id"]
    if phase == "pre_open" and finality == "final":
        _record_prior_outcome(root, previous, {**raw, "available_at": available})
    return finality, record_id


def enqueue_notices(queue, root, chat_id, day, receipts, at, closing):
    try:
        snapshot = stage_snapshot(root, day, at)
    except FileNotFoundError:
        snapshot = None
    for receipt in receipts:
        phase, status = receipt["phase"], receipt["status"]
        if phase not in {"pre_open", "post_close"}:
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
    for obs_slot in ("open_gap", "entry_check", "intraday"):
        if (status := observations.get(obs_slot)) in OBSERVATIONS or status and status.startswith("blocked_"):
            labels.append(f"{PHASES[obs_slot]} 관측 · {OBSERVATIONS.get(status, '계획 또는 자료 확인 필요')}")
    if snapshot:
        last_intra = snapshot["intraday"][-1] if snapshot.get("intraday") else None
        last_prot = {item["symbol"]: item for item in last_intra["protection"]} if last_intra else {}
        holding_alerts = []
        for row in snapshot["holdings"]:
            if row["status"] in _HOLDING_ALERT_STATUSES:
                holding_alerts.append(holding_line(row))
            elif row["status"] == "stale":
                prior = last_prot.get(row["symbol"])
                if prior and prior["status"] in _HOLDING_ALERT_STATUSES:
                    holding_alerts.append(holding_line(prior))
        labels[0:0] = sorted(holding_alerts)
        entry_status = snapshot["entry"]["status"]
        if entry_status == "condition_met":
            labels.append(entry_line(snapshot))
        elif (entry_status == "stale" and last_intra
              and last_intra.get("entry", {}).get("status") == "condition_met"):
            labels.append(entry_line({**snapshot, "entry": last_intra["entry"]}))
        elif snapshot["intraday_permission_changed"] and entry_status == "new_risk_blocked":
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
    for session, previous, base_slots in rows:
        day = session["date"]
        if day > observed.date().isoformat():
            continue
        stage_receipts = []
        for slot_name, phase, opening in _plan_slots(root, session, base_slots):
            if observed < opening:
                continue
            path = root / "observations" / day / slot_name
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
                            tracked = _tracked_symbols(book["plan"])
                            if raw_path.is_file():
                                raw = read(raw_path)
                            else:
                                raw = collect(previous.date().isoformat(), phase, fetch, clock, symbols=tracked)
                                write(raw_path, raw)
                            status, record_id = record_stage(root, book, previous.date().isoformat(), phase,
                                                             raw, deadline=deadline, slot_name=slot_name)
                        except (FileNotFoundError, KeyError, ValueError) as exc:
                            status, record_id = f"blocked_{type(exc).__name__}", None
                    receipt = {"day": day, "phase": slot_name, "status": status, "record_id": record_id,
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
