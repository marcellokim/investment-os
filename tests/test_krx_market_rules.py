"""Unit tests for pure-stdlib KRX market micro-rules."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import unittest
from zoneinfo import ZoneInfo

from runtime.core import krx_market_rules as krx

KST = ZoneInfo("Asia/Seoul")


class KrxMarketRulesTest(unittest.TestCase):
    def test_stock_tick_brackets_and_boundaries(self) -> None:
        cases = [
            (1, 1), (1999, 1),
            (2000, 5), (4995, 5),
            (5000, 10), (19990, 10),
            (20000, 50), (49950, 50),
            (50000, 100), (199900, 100),
            (200000, 500), (499500, 500),
            (500000, 1000), (1200000, 1000),
        ]
        for px, expected in cases:
            self.assertEqual(krx.krx_tick_size(px), expected, msg=f"px={px}")
            self.assertTrue(krx.is_valid_krx_tick(px), msg=f"px={px}")

        self.assertFalse(krx.is_valid_krx_tick(2001))
        self.assertFalse(krx.is_valid_krx_tick(5005))
        self.assertFalse(krx.is_valid_krx_tick(50050))
        self.assertFalse(krx.is_valid_krx_tick(500500))
        self.assertEqual(krx.krx_tick_size(1500, instrument_type="etf"), 1)
        self.assertEqual(krx.krx_tick_size(15000, instrument_type="etf"), 5)
        self.assertEqual(krx.krx_tick_size(35000, instrument_type="etn"), 5)

    def test_round_krx_tick_bracket_transitions(self) -> None:
        self.assertEqual(krx.round_krx_tick(1999.9, mode="floor"), 1999)
        self.assertEqual(krx.round_krx_tick(1999.9, mode="ceil"), 2000)
        self.assertEqual(krx.round_krx_tick(4997, mode="floor"), 4995)
        self.assertEqual(krx.round_krx_tick(4997, mode="ceil"), 5000)
        self.assertEqual(krx.round_krx_tick(50010, mode="floor"), 50000)
        self.assertEqual(krx.round_krx_tick(50010, mode="ceil"), 50100)
        self.assertEqual(krx.round_krx_tick(499700, mode="ceil"), 500000)
        self.assertEqual(krx.round_krx_tick(500200, mode="ceil"), 501000)
        self.assertEqual(krx.round_krx_tick(500200, mode="floor"), 500000)

    def test_price_limits_and_cost_ceiling(self) -> None:
        lim = krx.krx_price_limits(10000)
        self.assertEqual(lim["upper_limit_krw"], 13000)
        self.assertEqual(lim["lower_limit_krw"], 7000)
        self.assertTrue(krx.is_valid_krx_tick(lim["upper_limit_krw"]))
        self.assertTrue(krx.is_valid_krx_tick(lim["lower_limit_krw"]))
        self.assertFalse(lim["order_authorized"])

        cost = krx.estimate_krx_roundtrip_cost_krw(50000, side_fee_bps=Decimal("1.5"), sell_tax_bps=Decimal("15.0"))
        self.assertEqual(cost, 90)
        cost_ceil = krx.estimate_krx_roundtrip_cost_krw(50001, side_fee_bps=Decimal("1.5"), sell_tax_bps=Decimal("15.0"))
        self.assertEqual(cost_ceil, 91)

    def test_orderbook_depth_slippage_walk(self) -> None:
        fb = krx.estimate_orderbook_slippage_krw(None, 10, side="buy", ref_price_krw=50000)
        self.assertEqual(fb["basis"], "fallback_bps")
        self.assertIsNone(fb["depth_sufficient"])
        self.assertEqual(fb["slippage_per_share_krw"], 50)
        self.assertFalse(fb["order_authorized"])

        book = {
            "asks": [
                {"price": 50000, "qty": 4},
                {"price": 50100, "qty": 6},
                {"price": 50200, "qty": 5},
            ],
            "bids": [
                {"price": 49900, "qty": 10},
            ],
        }
        walk = krx.estimate_orderbook_slippage_krw(book, 10, side="buy", ref_price_krw=50000)
        self.assertTrue(walk["depth_sufficient"])
        self.assertEqual(walk["max_fillable_qty"], 15)
        self.assertEqual(walk["worst_level_price_krw"], 50100)
        # (4*50000 + 6*50100)/10 = 50060 -> slippage 60 KRW
        self.assertEqual(walk["slippage_per_share_krw"], 60)

        thin = krx.estimate_orderbook_slippage_krw(book, 20, side="buy", ref_price_krw=50000)
        self.assertFalse(thin["depth_sufficient"])
        self.assertEqual(thin["max_fillable_qty"], 15)

    def test_krx_session_phases(self) -> None:
        def _ts(y: int, m: int, d: int, hh: int, mm: int) -> datetime:
            return datetime(y, m, d, hh, mm, tzinfo=KST)

        # 2026-12-28 is Monday
        self.assertEqual(krx.classify_krx_session_phase(_ts(2026, 12, 28, 8, 10)), "pre_market")
        self.assertEqual(krx.classify_krx_session_phase(_ts(2026, 12, 28, 8, 45)), "open_auction")
        self.assertEqual(krx.classify_krx_session_phase(_ts(2026, 12, 28, 9, 0)), "regular")
        self.assertEqual(krx.classify_krx_session_phase(_ts(2026, 12, 28, 15, 19)), "regular")
        self.assertEqual(krx.classify_krx_session_phase(_ts(2026, 12, 28, 15, 25)), "close_auction")
        self.assertEqual(krx.classify_krx_session_phase(_ts(2026, 12, 28, 16, 0)), "after_hours")
        self.assertEqual(krx.classify_krx_session_phase(_ts(2026, 12, 28, 18, 0)), "closed")
        # Sunday
        self.assertEqual(krx.classify_krx_session_phase(_ts(2026, 12, 27, 10, 0)), "closed")
        with self.assertRaises(ValueError):
            krx.classify_krx_session_phase(datetime(2026, 12, 28, 10, 0))


if __name__ == "__main__":
    unittest.main()
