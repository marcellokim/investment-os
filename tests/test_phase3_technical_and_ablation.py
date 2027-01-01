"""Offline unit tests for Phase 3: 33 techniques, look-ahead invariance, MTF, fakeouts, IR v1.1, and promotion gate."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from lab.scenarios import krx_pit_5y, oos_ablation_5y
from runtime.analysis.technical import (
    ALL_TECHNIQUE_IDS,
    TECHNIQUE_CATALOG,
    analyze_symbol_technicals,
    analyze_symbol_technicals_from_pit,
    classify_volume_3stage,
    compute_price_by_volume_zones,
    detect_7_fakeout_signals,
    evaluate_all_33_techniques,
    evaluate_breakout_10s_checklist,
    evaluate_mtf_3role,
    evaluate_pullback_12_checklist,
)
from runtime.core import mnf_patterns, scenario_ir
from runtime.hermes import mnf_mcp


def _build_synthetic_bars(n: int = 160) -> list[dict]:
    from datetime import date, timedelta

    bars = []
    cur = date(2025, 1, 2)
    px = 10000.0
    while len(bars) < n:
        if cur.weekday() < 5:
            px = px * (1.003 if (len(bars) % 7 != 0) else 0.990)
            bars.append({
                "date": cur.isoformat(),
                "open": round(px * 0.995, 2),
                "high": round(px * 1.015, 2),
                "low": round(px * 0.985, 2),
                "close": round(px, 2),
                "volume": 100000.0 + (len(bars) % 5) * 15000.0,
            })
        cur += timedelta(days=1)
    return bars


class Phase3TechnicalAndAblationTests(unittest.TestCase):
    def test_catalog_38_techniques_and_retest_dedup(self) -> None:
        self.assertEqual(set(TECHNIQUE_CATALOG.keys()), set(ALL_TECHNIQUE_IDS))
        self.assertEqual(len(TECHNIQUE_CATALOG), 38)
        self.assertEqual(TECHNIQUE_CATALOG["T18"]["dedup_key"], "retest_prior_high")
        self.assertEqual(TECHNIQUE_CATALOG["T24"]["dedup_key"], "retest_prior_high")
        for tid, spec in TECHNIQUE_CATALOG.items():
            for key in ("family", "regime_fit", "horizon", "trigger_type", "dedup_key"):
                self.assertIn(key, spec, f"missing {key} in {tid}")
        # Legacy P01..P08 map exists
        self.assertEqual(set(mnf_patterns.P01_P08_TO_TECHNIQUE_MAP.keys()), set(mnf_patterns.PATTERN_IDS))

    def test_zero_lookahead_invariance_byte_identical(self) -> None:
        bars = _build_synthetic_bars(150)
        end = 110
        base = evaluate_all_33_techniques(bars, end=end)
        mutated = copy.deepcopy(bars)
        for i in range(end + 1, len(mutated)):
            mutated[i]["open"] *= 10.0
            mutated[i]["high"] *= 15.0
            mutated[i]["low"] *= 0.1
            mutated[i]["close"] *= 8.0
            mutated[i]["volume"] *= 50.0
        after = evaluate_all_33_techniques(mutated, end=end)
        self.assertEqual(
            json.dumps(base, sort_keys=True, ensure_ascii=False),
            json.dumps(after, sort_keys=True, ensure_ascii=False),
        )
        self.assertFalse(base["order_authorized"])

    def test_fakeout_7_volume_3stage_pbv_air_pockets_and_checklists(self) -> None:
        bars = _build_synthetic_bars(80)
        # Engineer a sharp fakeout bar (breaks 20d high intraday, long upper wick, closes weak, high vol)
        res20 = max(b["high"] for b in bars[-21:-1])
        bars[-1] = {
            "date": bars[-1]["date"],
            "open": round(res20 * 1.005, 2),
            "high": round(res20 * 1.06, 2),
            "low": round(res20 * 0.96, 2),
            "close": round(res20 * 0.97, 2),
            "volume": 400000.0,
        }
        fk = detect_7_fakeout_signals(bars, len(bars) - 1, resistance_level=res20, market_weak=True)
        self.assertEqual(len(fk["signals"]), 7)
        self.assertTrue(fk["signals"]["quick_return_below_level"])
        self.assertTrue(fk["signals"]["long_upper_wick_weak_close"])
        self.assertTrue(fk["signals"]["market_sector_retreat"])
        self.assertTrue(fk["hard_fakeout_veto"])

        vol = classify_volume_3stage(bars, len(bars) - 1)
        self.assertEqual(vol["stage"], "EXHAUSTION_CLIMAX")

        # PBV air pocket test (gap between 10000 and 15000 with zero bars in between)
        gap_bars = [
            {"date": f"2026-01-{i:02d}", "open": 10000, "high": 10200, "low": 9800, "close": 10000, "volume": 100000}
            for i in range(1, 10)
        ] + [
            {"date": f"2026-01-{i:02d}", "open": 15000, "high": 15200, "low": 14800, "close": 15000, "volume": 100000}
            for i in range(10, 20)
        ]
        pbv = compute_price_by_volume_zones(gap_bars, len(gap_bars) - 1, bins=20)
        self.assertIsNotNone(pbv["poc_price"])
        self.assertTrue(len(pbv["air_pockets"]) >= 1)

        # Checklists
        bo = evaluate_breakout_10s_checklist(
            market_ok=True, sector_ok=True, symbol_ok=True, structure_breakout=True,
            volume_confirmed=True, no_fakeout_veto=True, entry_within_cap=True,
            invalidation_defined=True, sizing_within_budget=True, mtf_aligned=True,
        )
        self.assertEqual((bo["verdict"], bo["passed_count"]), ("PASS", 10))
        pb = evaluate_pullback_12_checklist(
            market_ok=True, uptrend_structure=True, timeframe_locked=True, support_zone_clear=True,
            selling_volume_dried=True, invalidation_defined=True, resume_trigger_defined=True,
            resume_confirmed=True, rr_acceptable=True, stop_structural=True,
            sizing_recomputed=True, no_mtf_conflict=False,
        )
        self.assertEqual(pb["verdict"], "BLOCK")

    def test_mtf_conflict_wait_and_envelope_hard_veto(self) -> None:
        from datetime import date, timedelta

        # Build 130 trading days trending down first (weekly down), then sudden 15-day daily bounce
        bars = []
        cur = date(2025, 1, 2)
        px = 20000.0
        while len(bars) < 130:
            if cur.weekday() < 5:
                px = px * (0.992 if len(bars) < 126 else 1.012)
                bars.append({
                    "date": cur.isoformat(),
                    "open": round(px * 0.995, 2),
                    "high": round(px * 1.01, 2),
                    "low": round(px * 0.99, 2),
                    "close": round(px, 2),
                    "volume": 120000.0,
                })
            cur += timedelta(days=1)
        mtf = evaluate_mtf_3role(bars, len(bars) - 1, intraday_aligned=True)
        self.assertEqual(mtf["higher_tf_weekly"], "DOWN")
        self.assertEqual(mtf["status"], "MTF_CONFLICT_WAIT")
        env = analyze_symbol_technicals("005930", bars, data_cutoff=bars[-1]["date"], context={"intraday_aligned": True})
        self.assertEqual(env.verdict, "WAIT")
        self.assertEqual(env.routing_tier, "REPORT_ONLY")
        self.assertFalse(env.order_authorized)

    def test_scenario_ir_v1_0_compat_and_v1_1_guards(self) -> None:
        v10 = scenario_ir.validate_ir({
            "schema_version": "1.0",
            "scenario_id": "compat-v10",
            "hypothesis": "keep exact v1.0 schema",
            "invalidation_clause": "close below 20dma",
            "expires_at": "2027-02-01T15:30:00+09:00",
        })
        self.assertEqual(v10["schema_version"], "1.0")
        self.assertNotIn("techniques", v10)

        v11 = scenario_ir.validate_ir({
            "schema_version": "1.1",
            "scenario_id": "phase3-v11",
            "hypothesis": "T12/T18 with MTF & fakeout guards",
            "invalidation_clause": "retest break",
            "expires_at": "2027-02-01T15:30:00+09:00",
            "techniques": ["T12", "T18", "T24"],
            "require_mtf_aligned": True,
            "max_fakeout_signals": 2,
            "fundamental_hard_gate": True,
        })
        self.assertEqual(v11["schema_version"], "1.1")
        q11 = scenario_ir.compile_to_quant(v11)
        self.assertEqual(q11["analysis_guards"]["techniques"], ["T12", "T18", "T24"])
        self.assertTrue(q11["analysis_guards"]["fundamental_hard_gate"])

    def test_promotion_gate_and_mcp_wrapper(self) -> None:
        g_low = oos_ablation_5y.evaluate_promotion_gate(
            {"avg_return_pct": 1.0},
            {"trades": 12, "avg_return_pct": 2.0, "ex_top2_return_pct": 1.5, "profit_factor": 1.5, "expectancy_r": 0.3},
        )
        self.assertFalse(g_low["oos_passed"])
        self.assertEqual(g_low["authority"], "REPORT_ONLY")

        g_neg_ex2 = oos_ablation_5y.evaluate_promotion_gate(
            {"avg_return_pct": 1.0},
            {"trades": 80, "avg_return_pct": 0.5, "ex_top2_return_pct": -0.2, "profit_factor": 1.2, "expectancy_r": 0.15},
        )
        self.assertFalse(g_neg_ex2["oos_passed"])
        self.assertEqual(g_neg_ex2["authority"], "REPORT_ONLY")

        g_rank = oos_ablation_5y.evaluate_promotion_gate(
            {"avg_return_pct": 0.4},
            {"trades": 45, "avg_return_pct": 0.5, "ex_top2_return_pct": 0.2, "profit_factor": 1.15, "expectancy_r": 0.08},
        )
        self.assertTrue(g_rank["oos_passed"])
        self.assertEqual(g_rank["authority"], "ranking")

        g_route = oos_ablation_5y.evaluate_promotion_gate(
            {"avg_return_pct": 0.8},
            {"trades": 120, "avg_return_pct": 1.1, "ex_top2_return_pct": 0.8, "profit_factor": 1.4, "expectancy_r": 0.22},
        )
        self.assertTrue(g_route["oos_passed"])
        self.assertEqual(g_route["authority"], "routing_025r_10r")

        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "pit.sqlite3"
            conn = krx_pit_5y.init_db(db)
            try:
                bars = _build_synthetic_bars(40)
                conn.executemany(
                    "INSERT INTO daily_ohlcv(day, symbol, market, name, section, open, high, low, close, change_krw, change_pct, volume, turnover_krw, mktcap_krw, list_shares, state, adj_factor, adj_open, adj_high, adj_low, adj_close) "
                    "VALUES (?, '005930', 'KOSPI', '삼성전자', '', ?, ?, ?, ?, 0, 0, ?, 1000000000, 1000000, 100, 'traded', 1.0, ?, ?, ?, ?)",
                    [(b["date"], b["open"], b["high"], b["low"], b["close"], int(b["volume"]), b["open"], b["high"], b["low"], b["close"]) for b in bars],
                )
                conn.commit()
            finally:
                conn.close()
            out = mnf_mcp.analyze_symbol_technicals_tool("005930", data_cutoff=bars[-1]["date"], db_path=str(db))
            self.assertEqual(out["status"], "ok")
            self.assertFalse(out["order_authorized"])
            self.assertEqual(mnf_mcp.analyze_symbol_technicals_tool("NOPE")["status"], "invalid_request")
            # Direct PIT call works too
            env = analyze_symbol_technicals_from_pit_check(db, bars[-1]["date"])
            self.assertFalse(env.order_authorized)

    def test_weekly_mtf_combo_promotion_requires_aligned_weekly_up(self) -> None:
        from datetime import date, timedelta

        # Build 130 bars trending steadily UP (weekly UP & ALIGNED)
        up_bars = []
        cur = date(2025, 1, 2)
        px = 10000.0
        while len(up_bars) < 130:
            if cur.weekday() < 5:
                px *= 1.004
                up_bars.append({
                    "date": cur.isoformat(),
                    "open": round(px * 0.996, 2),
                    "high": round(px * 1.003, 2),
                    "low": round(px * 0.994, 2),
                    "close": round(px, 2),
                    "volume": 120000.0,
                })
            cur += timedelta(days=1)

        reg = {
            "version": "v-test",
            "order_authorized": False,
            "features": {
                "technical.T31+weekly_mtf": {"oos_passed": True, "authority": "ranking"},
                "technical.T32+weekly_mtf": {"oos_passed": True, "authority": "routing_025r_10r"},
                "technical.T33+weekly_mtf": {"oos_passed": True, "authority": "ranking"},
            },
        }
        up_env = analyze_symbol_technicals("005930", up_bars, data_cutoff=up_bars[-1]["date"], registry=reg)
        self.assertEqual(up_env.evidence["mtf_3role"]["higher_tf_weekly"], "UP")
        self.assertEqual(up_env.evidence["mtf_3role"]["status"], "ALIGNED")
        self.assertTrue(any(x.endswith("+weekly_mtf") for x in up_env.evidence["promoted_matched_ids"]))

        # Downward bars: weekly MTF NOT UP -> MUST NOT activate +weekly_mtf promotion
        dn_bars = []
        cur = date(2025, 1, 2)
        px = 20000.0
        while len(dn_bars) < 130:
            if cur.weekday() < 5:
                px *= 0.992 if len(dn_bars) < 126 else 1.012
                dn_bars.append({
                    "date": cur.isoformat(),
                    "open": round(px * 0.995, 2),
                    "high": round(px * 1.01, 2),
                    "low": round(px * 0.99, 2),
                    "close": round(px, 2),
                    "volume": 120000.0,
                })
            cur += timedelta(days=1)
        dn_env = analyze_symbol_technicals("005930", dn_bars, data_cutoff=dn_bars[-1]["date"], registry=reg)
        self.assertEqual(dn_env.evidence["promoted_matched_ids"], [])
        self.assertEqual(dn_env.routing_tier, "REPORT_ONLY")


def analyze_symbol_technicals_from_pit_check(db: Path, cutoff: str):
    return analyze_symbol_technicals_from_pit("005930", cutoff, db_path=db)


if __name__ == "__main__":
    unittest.main()
