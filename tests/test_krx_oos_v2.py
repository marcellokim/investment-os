"""Unit tests for Phase 3 krx_dataset v2 OOS (regime, causal weekly MTF, hybrid_swing exits)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
import unittest

from lab.scenarios import krx_dataset


def _weekdays(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


class KrxOosV2Tests(unittest.TestCase):
    def test_regime_filter_blocks_bear_trend_below_sma20_and_sma60(self):
        days = _weekdays(date(2025, 1, 2), 80)
        bars = [{"date": d, "close": 1000 - i * 5} for i, d in enumerate(days)]
        regime = krx_dataset._build_regime_map(bars)
        self.assertTrue(regime[days[0]])
        self.assertFalse(regime[days[-1]])

    def test_completed_weekly_mtf_has_zero_intraweek_lookahead(self):
        # Build 25 rising weeks, then insert a massive crash INSIDE the current week AFTER signal_idx
        days = _weekdays(date(2025, 1, 6), 130)
        bars = [{"date": d, "open": 100 + i, "high": 102 + i, "low": 99 + i, "close": 100 + i, "volume": 1000} for i, d in enumerate(days)]
        sig = 122  # mid-week
        before = krx_dataset._completed_weekly_mtf_ok(bars, sig)
        # Mutate the final day of the SAME week (after sig) dramatically downward
        mutated = [dict(b) for b in bars]
        mutated[sig + 1]["close"] = 1
        after = krx_dataset._completed_weekly_mtf_ok(mutated, sig)
        self.assertTrue(before)
        self.assertEqual(before, after)

        # In a steady downtrend over 25 weeks, MTF must reject
        down_bars = [{"date": d, "open": 500 - i, "high": 502 - i, "low": 498 - i, "close": 500 - i, "volume": 1000} for i, d in enumerate(days)]
        self.assertFalse(krx_dataset._completed_weekly_mtf_ok(down_bars, 125))

    def test_hybrid_swing_initial_intraday_stop_and_trailing_close_and_cost(self):
        # Case 1: intraday low hits initial stop -> immediate stop exit minus 0.23% cost
        bars_stop = [
            {"date": "2026-01-02", "open": 100, "high": 102, "low": 94, "close": 99, "volume": 100},
            {"date": "2026-01-05", "open": 99, "high": 101, "low": 98, "close": 100, "volume": 100},
        ]
        net, reason = krx_dataset._simulate_hybrid_swing_exit(bars_stop, 0, stop_px=Decimal("95"), round_trip_cost_pct=Decimal("0.23"))
        self.assertEqual(reason, "initial_stop")
        self.assertEqual(net, Decimal("-5.23"))

        # Case 2: rallies >= +0.5R, raises trailing stop, then closes <= trailing -> trailing_close
        bars_trail = [
            {"date": "2026-01-02", "open": 100, "high": 106, "low": 99, "close": 105, "volume": 100},
            {"date": "2026-01-05", "open": 105, "high": 110, "low": 104, "close": 109, "volume": 100},
            {"date": "2026-01-06", "open": 108, "high": 108, "low": 98, "close": 98, "volume": 100},
        ]
        net_t, reason_t = krx_dataset._simulate_hybrid_swing_exit(bars_trail, 0, stop_px=Decimal("95"), max_hold_bars=10, round_trip_cost_pct=Decimal("0.23"))
        self.assertEqual(reason_t, "trailing_close")
        self.assertEqual(net_t, Decimal("-2.23"))


if __name__ == "__main__":
    unittest.main()
