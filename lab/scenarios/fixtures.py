"""Synthetic product acceptance inputs."""

from datetime import date, timedelta
import math

from .data import cutoff, digest, packet

EXAMPLE_COVERAGE = {"calendar": "synthetic weekday sessions", "price_basis": "synthetic price-only",
                    "symbols": ["000270", "000660", "005930", "035720"]}
EXAMPLE_CODES = tuple(EXAMPLE_COVERAGE["symbols"])


def snapshots():
    start, end = date(2024, 12, 2), date(2025, 4, 28)
    days = [(start + timedelta(days=n)).isoformat() for n in range((end - start).days + 1)
            if (start + timedelta(days=n)).weekday() < 5]
    output, prior = {}, {}
    for n, day in enumerate(days[:-1]):
        listed, prices, flows = {}, {}, {}
        for i, code in enumerate((*EXAMPLE_CODES, "index:KOSPI", "index:KOSDAQ")):
            close = round(10000 + i * 3800 + n * (45 - i * 8) + (450 + i * 120) * math.sin(n / (2.8 + i) + i))
            opened = prior.get(code, close)
            high = round(max(close, opened) * 1.012)
            low = round(min(close, opened) * .988)
            if i < 4 and day == "2025-03-18":
                high, low = round(opened * 1.15), round(opened * .9)
            if i < 4 and day == "2025-03-27":
                opened = round(opened * .89)
                low = min(low, opened)
            volume = 12000 + (n * (i + 5) % 19) * 180
            bar = {"open": opened, "high": high, "low": low, "close": close, "volume": volume}
            if i < 4:
                listed[code] = {"symbol": code, "market": "KOSPI", "state": "traded", "bar": bar}
                flows[code] = {"foreign_net": (n * (i + 2) % 17 - 7) * 100000,
                               "institution_net": (n * (i + 1) % 19 - 9) * 100000}
            prices[code], prior[code] = bar, close
        next_day = days[n + 1]
        krx = cutoff(next_day, "08:00").isoformat()
        fdr, flow = cutoff(day, "17:00").isoformat(), cutoff(day, "18:00").isoformat()
        output[day] = {"day": day, "kind": "synthetic",
                       "krx": packet(listed, krx, available=krx),
                       "fdr": packet(prices, fdr, available=fdr),
                       "pykrx": packet(flows, flow, available=flow)}
    return output


def worker():
    common = {"version": 1, "entry_day": "2025-03-11", "basis": 100, "quantity": 10,
              "stop_loss": .05, "take_profit": .10, "manual_required": False}
    held = {**common, "scenario_id": "held", "symbol": "005930", "role": "held",
            "entry_day": "2025-03-10", "holding_reason": "추세 가설 유지", "invalidation": "95 이탈"}
    candidate = {**common, "scenario_id": "candidate", "symbol": "000660", "role": "candidate",
                 "manual_required": True, "invalidation": "새 공시 해석"}
    observe = {**common, "scenario_id": "observe", "symbol": "035720", "role": "observe",
               "invalidation": "업종 약화"}
    intent = {"scenario_id": "held", "version": 1, "symbol": "005930", "entry_day": "2025-03-10",
              "side": "sell", "quantity": 10, "sequence": 0, "plan_sha256": digest(held)}
    exit_key = digest(intent)
    hit = {"open": 97, "low": 93, "high": 98, "close": 94}
    return {"kind": "synthetic_fake_broker", "plans": [held, candidate, observe], "approvals": {},
            "events": [
                {"at": "2025-03-10T18:15:00+09:00", "phase": "after_close", "market_permission": "allowed",
                 "sector_theme": "합성 반도체 관찰"},
                {"at": "2025-03-11T08:35:00+09:00", "phase": "pre_open", "market_permission": "allowed",
                 "exceptions": ["공시 재판단 대기"], "user_checked": False},
                {"at": "2025-03-11T09:05:00+09:00", "phase": "intraday", "market_permission": "allowed",
                 "entry_trigger": True, "user_checked": False},
                {"at": "2025-03-11T10:05:00+09:00", "phase": "intraday", "market_permission": "denied",
                 "bars": {"005930": hit}, "timeout": "after_accept", "fills": {"005930": 4}, "user_checked": False},
                {"at": "2025-03-11T10:06:00+09:00", "phase": "intraday", "market_permission": "denied",
                 "bars": {"005930": hit}, "updates": {exit_key: {"filled": 7}}, "user_checked": False},
                {"at": "2025-03-11T10:07:00+09:00", "phase": "intraday", "market_permission": "denied",
                 "bars": {"005930": hit}, "updates": {exit_key: {"filled": 10}}, "user_checked": False},
                {"at": "2025-03-11T18:15:00+09:00", "phase": "review", "market_permission": "denied",
                 "review": {"result": "보호 청산, 신규 진입 보류, 관찰 유지",
                            "pnl": None, "plan_deviations": 0, "exception_interventions": 0,
                            "minutes": None}},
            ]}
