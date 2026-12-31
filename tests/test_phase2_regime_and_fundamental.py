"""Offline unit tests for Phase 2 Market/Macro Regime & Fundamental/Valuation Hard Gate engines."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from lab.scenarios import krx_pit_5y
from runtime.analysis.fundamental import (
    analyze_symbol_fundamentals,
    analyze_symbol_fundamentals_from_pit,
    build_event_4part_packet,
    run_dcf_3scenario,
)
from runtime.analysis.market_regime import (
    analyze_market_regime,
    analyze_market_regime_from_pit,
    evaluate_macro_7step_packet,
    evaluate_tactical_6axis_and_8class,
)
from runtime.hermes import mnf_mcp


def _mk_bars(closes: list[float], start_day_idx: int = 1) -> list[dict]:
    return [
        {
            "day": f"2026-10-{start_day_idx + i:02d}" if start_day_idx + i <= 30 else f"2026-11-{start_day_idx + i - 30:02d}",
            "open": c,
            "high": c * 1.01,
            "low": c * 0.99,
            "close": c,
            "volume": 1000,
        }
        for i, c in enumerate(closes)
    ]


class Phase2RegimeAndFundamentalTests(unittest.TestCase):
    def test_macro_7step_packet_and_missing_fields(self) -> None:
        macro = {
            "DGS10": {"value": 4.2, "prior_60d": {"value": 4.0}},
            "DGS2": {"value": 3.8, "prior_60d": {"value": 3.9}},
            "T10Y2Y": {"value": 0.4},
            "DTWEXBGS": {"value": 120.0, "prior_60d": {"value": 119.0}},
            "VIXCLS": {"value": 15.0},
            "BAMLC0A0CM": {"value": 0.95},
            "CPIAUCSL": {"value": 320.0, "prior_365d": {"value": 312.0}},
            "UNRATE": {"value": 4.0, "prior_365d": {"value": 3.9}},
            "ECOS_BASE_RATE": {"value": 3.0},
            "ECOS_KTB3Y": {"value": 2.9},
            "ECOS_KTB10Y": {"value": 3.2},
            "ECOS_USDKRW": {"value": 1350.0, "prior_60d": {"value": 1340.0}},
            "ECOS_CPI": {"value": 118.0, "prior_365d": {"value": 115.5}},
            # ECOS_M2 intentionally missing
        }
        pkt = evaluate_macro_7step_packet(macro, data_cutoff="2026-12-29")
        self.assertEqual(pkt["macro_cycle_state"], "EXPANSION")
        self.assertEqual(pkt["steps"]["3_rates_and_curve"]["us_kr_10y_spread_pp"], 1.0)
        self.assertEqual(pkt["missing_fields"], ["macro:ECOS_M2"])

    def test_tactical_8class_illusion_locks_transition_and_report_only_gate(self) -> None:
        up_closes = [100.0 + i * 0.8 for i in range(65)]
        bull_data = {
            "indices": {"KS11": _mk_bars(up_closes), "KQ11": _mk_bars(up_closes)},
            "breadth_series": [
                {"day": f"2026-11-{i:02d}", "advancing": 1200, "declining": 700, "total_turnover_krw": 100, "breadth_ratio": 0.63}
                for i in range(1, 10)
            ] + [
                {"day": "2026-11-10", "advancing": 1300, "declining": 600, "total_turnover_krw": 140, "breadth_ratio": 0.68, "top10_turnover_share": 0.22}
            ],
            "sector_leaders_history": [
                {"day": "2026-11-08", "top_sectors": [{"sector_name": "전기·전자"}]},
                {"day": "2026-11-09", "top_sectors": [{"sector_name": "전기·전자"}]},
                {"day": "2026-11-10", "top_sectors": [{"sector_name": "전기·전자"}]},
            ],
            "macro": {"DGS10": {"value": 4.0}, "VIXCLS": {"value": 14.0}, "UNRATE": {"value": 4.0}},
        }
        env = analyze_market_regime(bull_data, data_cutoff="2026-12-29", registry={"version": "v0", "features": {}, "order_authorized": False})
        self.assertEqual(env.verdict, "PASS")
        self.assertEqual(env.evidence["tactical_regime"], "STRONG_DIFFUSION_BULL")
        self.assertEqual(env.routing_tier, "REPORT_ONLY")  # unpromoted -> REPORT_ONLY
        self.assertFalse(env.order_authorized)

        # Promoted registry unlocks 1.0R
        promoted_reg = {
            "version": "v1",
            "features": {"market_regime.routing": {"oos_passed": True, "authority": "routing_025r_10r"}},
            "order_authorized": False,
        }
        env_p = analyze_market_regime(bull_data, data_cutoff="2026-12-29", registry=promoted_reg)
        self.assertEqual(env_p.routing_tier, "1.0R")

        # 2-fail breakout lock blocks chart entry gate until 2 consecutive successes
        locked = evaluate_tactical_6axis_and_8class(
            bull_data,
            state_history={"breakout_fail_count": 2, "consecutive_breakout_success_days": 1},
        )
        self.assertIn("BREAKOUT_2FAIL_LOCK", locked["active_locks"])
        self.assertFalse(locked["chart_entry_gate_open"])

        unlocked = evaluate_tactical_6axis_and_8class(
            bull_data,
            state_history={"breakout_fail_count": 2, "consecutive_breakout_success_days": 2},
        )
        self.assertNotIn("BREAKOUT_2FAIL_LOCK", unlocked["active_locks"])
        self.assertTrue(unlocked["chart_entry_gate_open"])

        # 2-day leader rotation lock -> CHAOTIC_ROTATION + EXHAUSTION theme
        rot_data = dict(bull_data)
        rot_data["sector_leaders_history"] = [
            {"day": "2026-11-08", "top_sectors": [{"sector_name": "반도체"}]},
            {"day": "2026-11-09", "top_sectors": [{"sector_name": "조선"}]},
            {"day": "2026-11-10", "top_sectors": [{"sector_name": "바이오"}]},
        ]
        rot = evaluate_tactical_6axis_and_8class(rot_data)
        self.assertEqual(rot["tactical_regime"], "CHAOTIC_ROTATION")
        self.assertEqual(rot["theme_stage"], "EXHAUSTION")
        self.assertIn("LEADER_ROTATION_2DAY_LOCK", rot["active_locks"])

        # D1 bounce observation
        d1 = evaluate_tactical_6axis_and_8class(bull_data, state_history={"bounce_days_since_low": 1})
        self.assertEqual(d1["tactical_regime"], "POST_CRASH_RECOVERY_DAY1")
        self.assertEqual(d1["transition_stage"], "D1_BOUNCE_OBSERVATION")
        self.assertFalse(d1["chart_entry_gate_open"])

        # INDEX_CONCENTRATED_ILLUSION (KS11 up >0.25%, breadth < 0.45)
        ill_closes = [100.0 + i * 0.1 for i in range(64)] + [108.0]
        ill_data = dict(bull_data)
        ill_data["indices"] = {"KS11": _mk_bars(ill_closes), "KQ11": _mk_bars(ill_closes)}
        ill_data["breadth_series"] = bull_data["breadth_series"][:-1] + [
            {"day": "2026-11-10", "advancing": 500, "declining": 1400, "total_turnover_krw": 110, "breadth_ratio": 0.26, "top10_turnover_share": 0.42}
        ]
        ill = evaluate_tactical_6axis_and_8class(ill_data)
        self.assertEqual(ill["tactical_regime"], "INDEX_CONCENTRATED_ILLUSION")

    def test_fundamental_pit_filtering_cfs_fallback_and_hard_gates(self) -> None:
        # Strict PIT filtering drops future filings + CFS preferred over OFS
        payload = {
            "meta": {"name": "테스트", "market": "KOSPI", "is_financial": False, "ever_managed": False, "is_delisted": False},
            "financials": [
                # Future filing that MUST be blocked!
                {"bsns_year": 2026, "reprt_code": "11011", "fs_div": "CFS", "rcept_dt": "2027-03-10", "total_equity": -100.0, "paid_in_capital": 100.0, "audit_opinion": "부적정"},
                # Valid CFS & OFS on cutoff day -> CFS wins
                {"bsns_year": 2025, "reprt_code": "11011", "fs_div": "OFS", "rcept_dt": "2026-03-09", "revenue": 900.0, "operating_profit": 90.0, "net_income": 70.0, "total_equity": 500.0, "paid_in_capital": 100.0, "total_liabilities": 200.0, "ocf": 100.0},
                {"bsns_year": 2025, "reprt_code": "11011", "fs_div": "CFS", "rcept_dt": "2026-03-10", "revenue": 1000.0, "operating_profit": 100.0, "net_income": 80.0, "total_equity": 600.0, "paid_in_capital": 100.0, "total_liabilities": 250.0, "ocf": 120.0},
            ],
            "latest_price": {"mktcap_krw": 1200.0, "list_shares": 100.0},
            "peer_medians": {"per": 12.0, "pbr": 1.8, "psr": 1.0, "peer_count": 10},
            "audit_opinion": "적정",
        }
        env = analyze_symbol_fundamentals("005930", payload, data_cutoff="2026-12-29")
        self.assertEqual(env.verdict, "WATCH")
        self.assertEqual(env.hard_veto_reasons, ())
        self.assertEqual(env.evidence["warnings"], ["dcf_terminal_value_over_75pct"])
        self.assertEqual(env.evidence["latest_period"]["fs_div"], "CFS")
        self.assertEqual(env.evidence["pit_filtered_future_rows"], 1)
        self.assertEqual(env.routing_tier, "REPORT_ONLY")
        self.assertFalse(env.order_authorized)

        # Hard Gate 1: non-clean audit opinion
        hg_audit = analyze_symbol_fundamentals(
            "000001",
            {**payload, "audit_opinion": "한정"},
            data_cutoff="2026-12-29",
        )
        self.assertEqual((hg_audit.verdict, hg_audit.routing_tier), ("HARD_VETO", "BLOCK"))
        self.assertTrue(any("non_clean_audit_opinion" in r for r in hg_audit.hard_veto_reasons))

        # Hard Gate 2: partial & full capital impairment
        hg_imp = analyze_symbol_fundamentals(
            "000002",
            {
                "meta": {"is_financial": False},
                "financials": [{"bsns_year": 2025, "reprt_code": "11011", "fs_div": "CFS", "rcept_dt": "2026-03-10", "total_equity": 40.0, "paid_in_capital": 100.0}],
            },
            data_cutoff="2026-12-29",
        )
        self.assertEqual((hg_imp.verdict, hg_imp.routing_tier), ("HARD_VETO", "BLOCK"))
        self.assertTrue(any("partial_capital_impairment" in r for r in hg_imp.hard_veto_reasons))

        # Hard Gate 3: 4 consecutive op losses + negative OCF (non-financial)
        loss_fins = [
            {"bsns_year": 2025, "reprt_code": rc, "fs_div": "CFS", "rcept_dt": dt, "operating_profit": -10.0, "ocf": -5.0, "total_equity": 200.0, "paid_in_capital": 100.0}
            for rc, dt in [("11011", "2026-03-10"), ("11014", "2025-11-10"), ("11012", "2025-08-10"), ("11013", "2025-05-10")]
        ]
        hg_loss = analyze_symbol_fundamentals("000003", {"meta": {"is_financial": False}, "financials": loss_fins}, data_cutoff="2026-12-29")
        self.assertEqual((hg_loss.verdict, hg_loss.routing_tier), ("HARD_VETO", "BLOCK"))
        self.assertTrue(any("consecutive_op_loss_4" in r for r in hg_loss.hard_veto_reasons))

        # Financial branch skips industrial debt_ratio / ocf_to_op traps
        fin_bank = analyze_symbol_fundamentals(
            "105560",
            {
                "meta": {"name": "KB금융", "is_financial": True},
                "financials": [{"bsns_year": 2025, "reprt_code": "11011", "fs_div": "CFS", "rcept_dt": "2026-03-10", "revenue": 1000.0, "net_income": 200.0, "total_equity": 1000.0, "paid_in_capital": 100.0, "total_liabilities": 9000.0, "operating_profit": -1.0, "ocf": -50.0}],
            },
            data_cutoff="2026-12-29",
        )
        self.assertNotEqual(fin_bank.verdict, "HARD_VETO")
        self.assertTrue(fin_bank.evidence["company_quality"]["industrial_ratios_skipped"])

        # Hard Gate 4: repeated dilution (2 events within 365 days)
        hg_dil = analyze_symbol_fundamentals(
            "000004",
            {
                **payload,
                "corporate_events": [
                    {"rcept_no": "20261101000001", "rcept_dt": "2026-11-01", "event_type": "convertible_bond"},
                    {"rcept_no": "20260601000001", "rcept_dt": "2026-06-01", "event_type": "paid_in_capital_increase"},
                ],
            },
            data_cutoff="2026-12-29",
        )
        self.assertEqual((hg_dil.verdict, hg_dil.routing_tier), ("HARD_VETO", "BLOCK"))
        self.assertTrue(any("repeated_dilution_365d:2" in r for r in hg_dil.hard_veto_reasons))

    def test_dcf_tv_alert_event_4part_and_mcp_pit_wrappers(self) -> None:
        dcf = run_dcf_3scenario(100.0, net_debt=200.0, shares=10.0)
        self.assertEqual(dcf["status"], "ok")
        self.assertTrue(dcf["tv_over_75pct_alert"])
        self.assertIn("base", dcf["scenarios"])

        pkt = build_event_4part_packet([{"event_type": "convertible_bond", "rcept_dt": "2026-12-01", "rcept_no": "20261201000001"}])
        self.assertEqual(pkt["expectation"]["status"], "MISSING")
        self.assertEqual(pkt["gap"]["status"], "UNKNOWN")
        self.assertEqual(pkt["lifespan"], "quarterly")

        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "pit.sqlite3"
            conn = krx_pit_5y.init_db(db)
            try:
                conn.execute(
                    "INSERT INTO symbols_meta(symbol, market, name, first_seen_day, last_seen_day, is_delisted, ever_managed, is_financial, sector_name, updated_at) "
                    "VALUES ('005930', 'KOSPI', '삼성전자', '2026-10-01', '2026-12-29', 0, 0, 0, '전기·전자', '2026-12-29T18:00:00+09:00')"
                )
                conn.execute(
                    "INSERT INTO daily_ohlcv(day, symbol, market, name, section, open, high, low, close, change_krw, change_pct, volume, turnover_krw, mktcap_krw, list_shares, state, adj_factor, adj_open, adj_high, adj_low, adj_close) "
                    "VALUES ('2026-12-29', '005930', 'KOSPI', '삼성전자', '', 100, 102, 99, 101, 1, 1.0, 1000, 101000, 100000, 1000, 'traded', 1.0, 100, 102, 99, 101)"
                )
                conn.execute(
                    "INSERT INTO financials_pit(symbol, corp_code, bsns_year, reprt_code, fs_div, rcept_no, rcept_dt, revenue, operating_profit, net_income, total_equity, paid_in_capital, ocf, source_endpoint) "
                    "VALUES ('005930', '00126380', 2025, '11011', 'CFS', '20260310000001', '2026-03-10', 1000, 100, 80, 600, 100, 120, 'fnlttMultiAcnt')"
                )
                conn.execute(
                    "INSERT INTO index_ohlcv(day, index_code, open, high, low, close, volume, source) "
                    "VALUES ('2026-12-29', 'KS11', 2500, 2520, 2490, 2510, 1000, 'FDR')"
                )
                conn.commit()
            finally:
                conn.close()

            r_env = analyze_market_regime_from_pit("2026-12-29", db_path=db)
            self.assertFalse(r_env.order_authorized)
            f_env = analyze_symbol_fundamentals_from_pit("005930", "2026-12-29", db_path=db)
            self.assertEqual(f_env.evidence["name"], "삼성전자")

            m_reg = mnf_mcp.analyze_market_regime_tool(data_cutoff="2026-12-29", db_path=str(db))
            self.assertEqual(m_reg["status"], "ok")
            self.assertFalse(m_reg["order_authorized"])
            m_fnd = mnf_mcp.analyze_symbol_fundamentals_tool("005930", data_cutoff="2026-12-29", db_path=str(db))
            self.assertEqual(m_fnd["status"], "ok")
            self.assertFalse(m_fnd["order_authorized"])
            bad = mnf_mcp.analyze_symbol_fundamentals_tool("BAD", data_cutoff="2026-12-29", db_path=str(db))
            self.assertEqual(bad["status"], "invalid_request")


if __name__ == "__main__":
    unittest.main()
