"""Unit tests for MNF 8-pattern (P01-P08), MTF context, 6-axis market, hybrid stop & event gap options."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
import unittest

from runtime.core import mnf_patterns as mp


def _weekdays(n: int, start: date = date(2026, 6, 1)) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _make_bars_from_closes(closes: list[int], volumes: list[int] | None = None) -> list[dict]:
    days = _weekdays(len(closes))
    vols = volumes or [100_000] * len(closes)
    rows: list[dict] = []
    for d, c, v in zip(days, closes, vols):
        o = max(1, int(c * 0.995))
        h = int(c * 1.01)
        low = max(1, int(c * 0.985))
        rows.append({"date": d, "open": o, "high": h, "low": low, "close": c, "volume": v})
    return rows


def _to_csv(bars: list[dict]) -> bytes:
    lines = [
        f"{b['date'].replace('-', '')},{b['open']},{b['high']},{b['low']},{b['close']},{b['volume']}"
        for b in bars
    ]
    return ("\n".join(lines) + "\n").encode("ascii")


class MnfPatternsTest(unittest.TestCase):
    def test_all_eight_patterns_return_canonical_predicate_sets(self) -> None:
        closes = [10000 + i * 120 for i in range(60)]
        bars = _make_bars_from_closes(closes)
        res = mp.evaluate_all_patterns(bars, end=59)
        self.assertEqual(set(res["patterns"].keys()), set(mp.PATTERN_IDS))
        self.assertFalse(res["order_authorized"])
        # P05 and P06 require external event / sector context -> must report unknown predicates, never fabricate.
        self.assertIn("event_verified", res["patterns"]["P05"]["unknown_predicates"])
        self.assertFalse(res["patterns"]["P05"]["matched"])
        self.assertIn("leader_persists", res["patterns"]["P06"]["unknown_predicates"])
        self.assertFalse(res["patterns"]["P06"]["matched"])

    def test_p01_p02_p03_p05_p06_positive_matches(self) -> None:
        # P01: uptrend then orderly pullback to near MA20 then rebound strong close
        c_p01 = [10000 + i * 100 for i in range(25)] + [12400, 12200, 12000, 11850, 12150]
        b_p01 = _make_bars_from_closes(c_p01)
        b_p01[-1] = {**b_p01[-1], "open": 11900, "high": 12200, "low": 11850, "close": 12180, "volume": 130_000}
        p01 = mp.evaluate_pattern("P01", b_p01)
        self.assertTrue(p01["matched"], msg=p01["predicates"])

        # P02: tight 20-bar box [10000..10500], breakout + retest hold above 10500
        c_p02 = [10200 + (200 if i % 2 == 0 else -150) for i in range(25)] + [10700, 10850, 10600, 10580, 10900]
        b_p02 = _make_bars_from_closes(c_p02)
        b_p02[-1] = {**b_p02[-1], "open": 10600, "high": 10920, "low": 10580, "close": 10900}
        for i in range(-5, -1):
            b_p02[i]["low"] = max(b_p02[i]["low"], 10450)
        p02 = mp.evaluate_pattern("P02", b_p02)
        self.assertTrue(p02["matched"], msg=p02["predicates"])

        # P03: uptrend, pullback with contracted volume, rebound with expanded volume
        v_p03 = [100_000] * 25 + [50_000, 45_000, 40_000, 42_000, 180_000]
        b_p03 = _make_bars_from_closes(c_p01, v_p03)
        b_p03[-1] = {**b_p03[-1], "open": 11900, "high": 12200, "low": 11850, "close": 12180, "volume": 180_000}
        p03 = mp.evaluate_pattern("P03", b_p03)
        self.assertTrue(p03["matched"], msg=p03["predicates"])

        # P05: earnings verified + orderly first pullback + volume expansion
        p05 = mp.evaluate_pattern(
            "P05",
            b_p03,
            context={"event": {"verified": True, "positive_response": True, "support_price_krw": 11500}},
        )
        self.assertTrue(p05["matched"], msg=p05["predicates"])

        # P06: sector rotation leader persists + broadening + positive RS + not extended
        p06 = mp.evaluate_pattern(
            "P06",
            b_p01,
            context={"sector": {"leader_persists": True, "broadening": True, "relative_strength_pp": "4.2"}},
        )
        self.assertTrue(p06["matched"], msg=p06["predicates"])

    def test_strict_pit_zero_lookahead(self) -> None:
        closes = [10000 + i * 80 for i in range(60)]
        bars_a = _make_bars_from_closes(closes)
        bars_b = [dict(b) for b in bars_a]
        # Corrupt all future bars after index 45 violently.
        for i in range(46, 60):
            bars_b[i]["open"] = 100
            bars_b[i]["high"] = 200
            bars_b[i]["low"] = 50
            bars_b[i]["close"] = 150
            bars_b[i]["volume"] = 99_999_999

        res_a = mp.evaluate_all_patterns(bars_a, end=45)
        res_b = mp.evaluate_all_patterns(bars_b, end=45)
        self.assertEqual(res_a, res_b)

        mtf_a = mp.analyze_mtf_context(_to_csv(bars_a), 45)
        mtf_b = mp.analyze_mtf_context(_to_csv(bars_b), 45)
        self.assertEqual(mtf_a, mtf_b)
        self.assertEqual(mtf_a["intraday"]["status"], "daily_confirmed_only")

    def test_mtf_with_intraday_and_six_axes(self) -> None:
        closes = [10000 + i * 100 for i in range(65)]
        bars = _make_bars_from_closes(closes)
        intra = [
            {"open": 16500, "high": 16600, "low": 16480, "close": 16580, "volume": 10_000},
            {"open": 16580, "high": 16620, "low": 16550, "close": 16600, "volume": 12_000},
            {"open": 16600, "high": 16650, "low": 16580, "close": 16640, "volume": 14_000},
            {"open": 16640, "high": 16680, "low": 16610, "close": 16660, "volume": 15_000},
            {"open": 16660, "high": 16720, "low": 16650, "close": 16700, "volume": 20_000},
        ]
        mtf = mp.analyze_mtf_context(_to_csv(bars), 64, intraday_bars=intra)
        self.assertEqual(mtf["weekly"]["trend"], "uptrend")
        self.assertTrue(mtf["intraday"]["opening_5m_settled"])
        self.assertTrue(mtf["intraday"]["above_vwap"])
        self.assertFalse(mtf["order_authorized"])

        six_a = mp.evaluate_market_six_axes({
            "index_trend_ok": True, "breadth_ok": True, "turnover_ok": True,
            "vkospi_ok": True, "leader_defense_ok": True, "setup_follow_through_ok": False,
        })
        self.assertEqual(six_a["suggested_grade"], "A")
        six_miss = mp.evaluate_market_six_axes({"index_trend_ok": True})
        self.assertEqual(six_miss["suggested_grade"], "unknown")
        self.assertEqual(len(six_miss["missing_axes"]), 5)

    def test_hybrid_swing_stop_lifecycle(self) -> None:
        pos_initial = {
            "symbol": "005930",
            "quantity": 10,
            "avg_entry_krw": 50000,
            "stop_price_krw": 48000,
            "stress_exit_krw": 46000,
            "initial_r_per_share_krw": 2000,
        }
        # Below entry / < 0.5R -> INTRADAY stop mode triggers immediately!
        r_init = mp.evaluate_holding_lifecycle(pos_initial, {"current_price_krw": 47900, "is_intraday": True})
        self.assertEqual(r_init["active_stop_mode"], "INTRADAY")
        self.assertEqual(r_init["decision"], "EXIT_REVIEW")

        # Profitable trailing position (>= 0.5R) -> intraday wobble waits for close confirm!
        pos_profit = {
            "symbol": "005930",
            "quantity": 10,
            "avg_entry_krw": 50000,
            "stop_price_krw": 51500,
            "stress_exit_krw": 48500,
            "initial_r_per_share_krw": 2000,
            "trailing_active": True,
            "partial_exit_qty": 4,
        }
        r_hold = mp.evaluate_holding_lifecycle(
            pos_profit, {"current_price_krw": 51200, "confirmed_close_krw": None, "is_intraday": True}
        )
        self.assertEqual(r_hold["active_stop_mode"], "CLOSE_CONFIRMED")
        self.assertEqual(r_hold["decision"], "HOLD_WAIT_CLOSE_CONFIRM")
        self.assertEqual(r_hold["partial_remainder_plan"]["remaining_quantity"], 6)

        # Disaster stop (`stress_exit`) breaks intraday even when trailing is active!
        r_dis = mp.evaluate_holding_lifecycle(
            pos_profit, {"current_price_krw": 48400, "is_intraday": True}
        )
        self.assertEqual(r_dis["decision"], "DISASTER_EXIT_REVIEW")
        self.assertTrue(r_dis["disaster_broken"])

    def test_event_gap_two_options_no_auto_liquidation(self) -> None:
        out = mp.build_event_gap_options(
            {
                "symbol": "005380",
                "quantity": 10,
                "current_price_krw": 200000,
                "avg_entry_krw": 195000,
                "initial_r_per_share_krw": 5000,
            },
            {
                "event_type": "earnings",
                "event_date": "2026-12-29",
                "expected_adverse_gap_pct": "12.0",
                "historical_avg_gap_pct": "6.5",
                "disclosure_summary": "4Q 실적 발표 예정",
                "flow_summary": "외국인 3일 순매수",
                "counter_evidence": "컨센서스 상향 부담",
            },
            equity_krw=10_000_000,
            risk_per_trade_pct=Decimal("1.50"),
        )
        self.assertTrue(out["decision_required"])
        self.assertIsNone(out["auto_action"])
        self.assertFalse(out["order_authorized"])
        self.assertEqual([o["option_id"] for o in out["options"]], ["reduce_to_1r_gap_cap", "hold_full"])
        self.assertGreater(out["options"][0]["trim_quantity"], 0)
        self.assertEqual(out["options"][1]["trim_quantity"], 0)


if __name__ == "__main__":
    unittest.main()
