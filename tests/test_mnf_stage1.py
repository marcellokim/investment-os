"""Stage-1 MNF autonomy acceptance tests: sizing, screening, survey, plan-aware observer and release."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ops import kis_quote_check as kis
from ops import mnf_gateway, mnf_mcp, mnf_observer
from ops.hermes_mnf import presentation
from ops.mnf_delivery import DeliveryQueue
from research import mnf as mnf_cli
from research import mnf_operations as mnf
from research import mnf_prep as prep
from research import mnf_rules as rules
from research.mnf_screen import candidate_metrics
from research.scenarios import journal
from research.scenarios.data import write
import test_mnf_operations as fixtures
from test_kis_lean_history import DAYS


def _csv_rows(prices, volume=100):
    lines = []
    for idx, day in enumerate(DAYS[:len(prices)]):
        p = prices[idx]
        low = p - 2 if p > 2 else p
        high = p + 2
        lines.append(f"{day},{p},{high},{low},{p},{volume}\n")
    return "".join(lines).encode("ascii")


class Stage1RulesAndScreenTests(unittest.TestCase):
    def test_size_long_plan_respects_all_three_limits_and_matches_plan_risk(self):
        base = {
            "trigger": "10000", "cap": "10400", "protect": "9500", "target": "12400",
            "stress_exit": "9100", "cost_per_unit": "100", "risk_budget": "150000",
            "max_position_value": "2000000", "max_total_exposure": "5000000",
            "existing_exposure": "1000000", "tranche_count": 3,
        }
        sized = rules.size_long_plan(base)
        self.assertEqual(sized["status"], "sized")
        # unit_stress_risk = 10400 - 9100 + 100 = 1400 -> floor(150000 / 1400) = 107
        self.assertEqual(sized["quantity"], 107)
        self.assertEqual(sized["tranches"], [36, 36, 35])
        self.assertEqual(sized["binding_limits"], ["risk_budget"])
        self.assertFalse(sized["order_authorized"])
        self.assertEqual(rules.plan_risk(sized["risk"])[0], "valid")
        plus_one = {**sized["risk"], "quantity": 108, "tranches": [108]}
        self.assertEqual(rules.plan_risk(plus_one)[0], "risk_limit_blocked")

        # Concentration limit binds
        tight_pos = rules.size_long_plan({**base, "max_position_value": "50000"})
        self.assertEqual(tight_pos["quantity"], 4)
        self.assertEqual(tight_pos["binding_limits"], ["max_position_value"])
        self.assertEqual(rules.plan_risk(tight_pos["risk"])[0], "valid")

        # Total exposure headroom binds
        tight_total = rules.size_long_plan({**base, "existing_exposure": "4970000", "tranche_count": 4})
        self.assertEqual(tight_total["quantity"], 2)
        self.assertEqual(tight_total["tranches"], [1, 1])
        self.assertEqual(tight_total["binding_limits"], ["max_total_exposure"])

        # Exhausted capacity -> zero_capacity
        zero = rules.size_long_plan({**base, "existing_exposure": "5000000"})
        self.assertEqual(zero["status"], "zero_capacity")
        self.assertEqual(zero["quantity"], 0)
        self.assertIsNone(zero["risk"])

        # Boundary: stress == protect and trigger == cap; fees exceeding target spread -> negative R without crash
        edge = rules.size_long_plan({**base, "stress_exit": "9500", "trigger": "10400",
                                     "target": "10500", "cost_per_unit": "200"})
        self.assertEqual(edge["status"], "sized")
        self.assertTrue(edge["r_multiple"].startswith("-"))

    def test_size_long_plan_rejects_invalid_prices_types_and_tranches(self):
        valid = {
            "trigger": "100", "cap": "104", "protect": "95", "target": "120",
            "stress_exit": "91", "cost_per_unit": "1", "risk_budget": "150",
            "max_position_value": "1200", "max_total_exposure": "3000", "existing_exposure": "0",
        }
        for bad in (
            {**valid, "stress_exit": "96"},
            {**valid, "protect": "100"},
            {**valid, "cap": "99"},
            {**valid, "target": "104"},
            {**valid, "trigger": 100},
            {**valid, "tranche_count": 0},
            {**valid, "tranche_count": 5},
            {**valid, "tranche_count": True},
            {**valid, "cost_per_unit": "-1"},
            {**valid, "cost_per_unit": "abc"},
            {**valid, "existing_exposure": "bad"},
            {**valid, "risk_budget": "NaN"},
            {**valid, "risk_budget": "1e100000"},
            {**valid, "cost_per_unit": "1e-100000"},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    rules.size_long_plan(bad)
                self.assertEqual(mnf_mcp.size_plan_tool(bad)["status"], "invalid_request")

        # Huge Decimal limits must not crash with DivisionImpossible
        huge = rules.size_long_plan({
            **valid, "cost_per_unit": "0",
            "risk_budget": "1" + "0" * 30,
            "max_position_value": "1" + "0" * 30,
            "max_total_exposure": "1" + "0" * 30,
        })
        self.assertEqual(huge["status"], "sized")
        self.assertGreater(huge["quantity"], 0)
        self.assertEqual(rules.plan_risk(huge["risk"])[0], "valid")

    def test_candidate_metrics_liquidity_location_and_forced_exclusion_override(self):
        stock = _csv_rows([100] * 20 + [120], volume=1000)
        index = _csv_rows([100] * 21, volume=5000)
        # Default call preserves exact v1 schema (no extra keys that break v1 draft_id hashes)
        v1 = candidate_metrics(stock, index, 20)
        self.assertEqual(v1["disposition"], "scenario_draft_candidate")
        self.assertNotIn("avg_turnover_krw_20d", v1)
        self.assertNotIn("forced_exclusions", v1)

        normal = candidate_metrics(stock, index, 20, extended=True)
        self.assertEqual(normal["disposition"], "scenario_draft_candidate")
        self.assertEqual(normal["avg_turnover_krw_20d"], "100000.0000")
        self.assertEqual(normal["avg_range_pct_20d"], "4.0000")
        self.assertTrue(normal["close_above_prior_range"])
        self.assertGreater(float(normal["distance_from_prior_high_pct"]), 0)

        # Forced exclusion must override strong relative strength AND preserve liquidity reason
        halted = candidate_metrics(stock, index, 20, min_avg_turnover_krw="500000",
                                   forced_exclusions=["trading_halt", "market_warning_danger"])
        self.assertEqual(halted["disposition"], "screened_out")
        self.assertIn("forced_exclusion:trading_halt", halted["reasons"])
        self.assertIn("below_min_liquidity", halted["reasons"])
        self.assertEqual(halted["forced_exclusions"], ["trading_halt", "market_warning_danger"])

        # Halted stock with zero volume must still be screened_out (not insufficient_data)
        zero_vol = _csv_rows([100] * 20 + [120], volume=0)
        halted_zero = candidate_metrics(zero_vol, index, 20, forced_exclusions=["trading_halt"])
        self.assertEqual(halted_zero["disposition"], "screened_out")
        self.assertIn("zero_volume_in_lookback", halted_zero["reasons"])
        self.assertIn("forced_exclusion:trading_halt", halted_zero["reasons"])

        # Minimum liquidity threshold must filter out illiquid outperformer
        illiquid = candidate_metrics(stock, index, 20, min_avg_turnover_krw="500000")
        self.assertEqual(illiquid["disposition"], "screened_out")
        self.assertIn("below_min_liquidity", illiquid["reasons"])

        # Reject invalid string forced_exclusions and bad min_avg_turnover_krw
        with self.assertRaises(ValueError):
            candidate_metrics(stock, index, 20, forced_exclusions="trading_halt")
        for bad_turn in ("abc", "-1", "NaN", True):
            with self.assertRaises(ValueError):
                candidate_metrics(stock, index, 20, min_avg_turnover_krw=bad_turn)

        # Flat range -> range_position_pct is None without ZeroDivisionError
        flat_stock = "".join(f"{day},100,100,100,100,10\n" for day in DAYS[:21]).encode("ascii")
        flat = candidate_metrics(flat_stock, index, 20, extended=True)
        self.assertIsNone(flat["range_position_pct"])


class EnrichedKisQuoteTests(unittest.TestCase):
    def test_quote_parses_intraday_fields_and_forced_exclusions(self):
        reply = {
            "rt_cd": "0",
            "output": {
                "stck_shrn_iscd": "005930",
                "stck_prpr": "182400",
                "stck_oprc": "181000",
                "stck_hgpr": "184000",
                "stck_lwpr": "180500",
                "stck_sdpr": "185000",
                "acml_vol": "1234567",
                "acml_tr_pbmn": "225000000000",
                "aspr_unit": "100",
                "prdy_ctrt": "-1.41",
                "frgn_ntby_qty": "-50000",
                "pgtr_ntby_qty": "12000",
                "bstp_kor_isnm": "전기·전자",
                "temp_stop_yn": "N",
                "iscd_stat_cls_code": "55",
                "sltr_yn": "N",
                "mang_issu_cls_code": "N",
                "short_over_yn": "Y",
                "invt_caful_yn": "N",
                "mrkt_warn_cls_code": "02",
                "secret_ignored": "never-echo",
            },
        }
        with patch.object(kis, "_request_json", return_value=reply):
            q = kis._quote_with_headers("005930", {})
        self.assertEqual(q["price_krw"], 182400)
        self.assertEqual(q["open_krw"], 181000)
        self.assertEqual(q["volume"], 1234567)
        self.assertEqual(q["tick_size_krw"], 100)
        self.assertEqual(q["foreign_net_qty"], -50000)
        self.assertEqual(q["trading_state"], "traded")
        self.assertEqual(q["forced_exclusions"], ["short_term_overheated", "market_warning_warning"])
        self.assertNotIn("never-echo", json.dumps(q))

        # Halted and no_trade detection
        halted_reply = {"rt_cd": "0", "output": {"stck_shrn_iscd": "005930", "stck_prpr": "182400", "temp_stop_yn": "Y"}}
        with patch.object(kis, "_request_json", return_value=halted_reply):
            hq = kis._quote_with_headers("005930", {})
        self.assertEqual(hq["trading_state"], "halted")
        self.assertIn("trading_halt", hq["forced_exclusions"])

        no_trade_reply = {"rt_cd": "0", "output": {"stck_shrn_iscd": "005930", "stck_prpr": "182400", "acml_vol": "0"}}
        with patch.object(kis, "_request_json", return_value=no_trade_reply):
            nq = kis._quote_with_headers("005930", {})
        self.assertEqual(nq["trading_state"], "no_trade")

        # iscd_stat_cls_code 52/53/54/59 mapping + malformed mrkt_warn_cls_code safety
        for stat_code, expected_flag in (("52", "market_warning_danger"), ("53", "market_warning_warning"),
                                         ("54", "market_warning_caution"), ("59", "short_term_overheated")):
            stat_reply = {"rt_cd": "0", "output": {
                "stck_shrn_iscd": "005930", "stck_prpr": "182400",
                "iscd_stat_cls_code": stat_code, "mrkt_warn_cls_code": ["unexpected"],
            }}
            with patch.object(kis, "_request_json", return_value=stat_reply):
                sq = kis._quote_with_headers("005930", {})
            self.assertIn(expected_flag, sq["forced_exclusions"])

    def test_vkospi_snapshot_allows_zero_breadth_while_kospi_rejects_it(self):
        zero_breadth = {
            "rt_cd": "0",
            "output": {
                "bstp_nmix_prpr": "51.27", "bstp_nmix_prdy_ctrt": "1.20",
                "ascn_issu_cnt": "0", "down_issu_cnt": "0", "stnr_issu_cnt": "0", "acml_tr_pbmn": "0",
            },
        }
        with patch.object(kis, "_request_json", return_value=zero_breadth):
            vkospi = kis._index_snapshot("0503", {})
            self.assertEqual(vkospi["breadth"], "not_applicable")
            with self.assertRaisesRegex(kis.ProbeError, "market breadth unavailable"):
                kis._index_snapshot("0001", {})


class Stage1PrepAndObserverTests(unittest.TestCase):
    def test_market_survey_detects_divergence_ranks_sectors_and_isolates_failures(self):
        def fetch(query):
            op, code = query["op"], query["code"]
            if op == "index_daily":
                if code == "0001":
                    return {"status": "ok", "bars": [
                        {"date": "2026-12-07", "index_close": "5200.00", "turnover_provider_units": 20000},
                        {"date": "2026-12-08", "index_close": "5300.00", "turnover_provider_units": 12000},
                    ]}
                if code == "1001":
                    return {"status": "ok", "bars": [
                        {"date": "2026-12-07", "index_close": "700.00", "turnover_provider_units": 5000},
                        {"date": "2026-12-08", "index_close": "720.00", "turnover_provider_units": 5500},
                    ]}
                if code == "0503":
                    return {"status": "ok", "bars": [
                        {"date": "2026-12-07", "index_close": "48.00", "turnover_provider_units": 0},
                        {"date": "2026-12-08", "index_close": "51.27", "turnover_provider_units": 0},
                    ]}
                if code == "0015":
                    return {"status": "ok", "bars": [
                        {"date": "2026-12-07", "index_close": "3300.00", "turnover_provider_units": 1000},
                        {"date": "2026-12-08", "index_close": "3400.00", "turnover_provider_units": 1200},
                    ]}
                if code == "0013":
                    return {"status": "ok", "bars": [
                        {"date": "2026-12-07", "index_close": "81000.00", "turnover_provider_units": 9000},
                        {"date": "2026-12-08", "index_close": "80000.00", "turnover_provider_units": 8500},
                    ]}
                return {"status": "error", "error": "down"}
            if op == "index_snapshot":
                snaps = {
                    "0001": {"status": "ok", "index_level": "5245.00", "change_pct": "-1.04",
                             "advancing": 500, "declining": 350, "unchanged": 40, "turnover_provider_units": 3000},
                    "1001": {"status": "ok", "index_level": "730.00", "change_pct": "1.39",
                             "advancing": 600, "declining": 900, "unchanged": 50, "turnover_provider_units": 2000},
                    "0015": {"status": "ok", "index_level": "3480.00", "change_pct": "2.35",
                             "advancing": 45, "declining": 15, "unchanged": 2, "turnover_provider_units": 400},
                    "0013": {"status": "ok", "index_level": "78200.00", "change_pct": "-2.25",
                             "advancing": 20, "declining": 55, "unchanged": 1, "turnover_provider_units": 1800},
                }
                return snaps.get(code, {"status": "error", "error": "down"})
            raise AssertionError(query)

        result = prep.market_survey(fetch, through_date="2026-12-08", sectors=("0013", "0015", "0099"),
                                    include_intraday=True, clock=lambda: "2026-12-09T10:05:00+09:00")
        self.assertEqual(result["status"], "ok")
        self.assertFalse(result["order_authorized"])
        self.assertEqual(result["market_permission"], "manual_required")
        self.assertIn("kospi_index_down_breadth_positive", result["warnings"])
        self.assertIn("kosdaq_index_up_breadth_negative", result["warnings"])
        self.assertIn("vkospi_elevated_ge_30", result["warnings"])
        self.assertIn("vkospi_rising_over_window", result["warnings"])
        self.assertIn("kospi_confirmed_turnover_below_prior_avg", result["warnings"])
        self.assertEqual([row["code"] for row in result["sectors_ranked"]], ["0015", "0013", "0099"])
        self.assertEqual(result["sectors_ranked"][0]["intraday_rel_vs_kospi_pp"], "3.39")
        self.assertTrue(any(item["code"] == "0099" for item in result["missing_sources"]))

        # Confirm MCP wrapper delegates cleanly and rejects bad input
        mcp_out = mnf_mcp.market_survey_tool("2026-12-08", sectors=["0015"], include_intraday=False, fetch=fetch)
        self.assertEqual(mcp_out["status"], "ok")
        self.assertIsNone(mcp_out["benchmarks"]["KOSPI"]["intraday_snapshot"])
        bad_mcp = mnf_mcp.market_survey_tool("not-a-date", fetch=fetch)
        self.assertEqual(bad_mcp["status"], "invalid_request")
        self.assertIn("reason", bad_mcp)
        self.assertEqual(mnf_mcp.market_survey_tool("2026-12-08", sectors=[["0015"]], fetch=fetch)["status"],
                         "invalid_request")

        # Intraday-ranked sectors must never be interleaved with confirmed-only fallbacks; mismatched windows -> None
        def mixed_fetch(query):
            op, code = query["op"], query["code"]
            if op == "index_daily":
                if code == "0015":
                    # Huge confirmed window return (+20%) but intraday snapshot fails below
                    return {"status": "ok", "bars": [
                        {"date": "2026-12-07", "index_close": "100.00", "turnover_provider_units": 100},
                        {"date": "2026-12-08", "index_close": "120.00", "turnover_provider_units": 100},
                    ]}
                if code == "0014":
                    # Mismatched window_start (2026-12-06 instead of 2026-12-07)
                    return {"status": "ok", "bars": [
                        {"date": "2026-12-06", "index_close": "100.00", "turnover_provider_units": 100},
                        {"date": "2026-12-08", "index_close": "110.00", "turnover_provider_units": 100},
                    ]}
                return fetch(query)
            if op == "index_snapshot":
                if code == "0015":
                    return {"status": "error", "error": "down"}
                if code == "0014":
                    return {"status": "ok", "index_level": "110.00", "change_pct": "-2.00",
                            "advancing": 10, "declining": 20, "unchanged": 1, "turnover_provider_units": 100}
                return fetch(query)
            raise AssertionError(query)

        mixed = prep.market_survey(mixed_fetch, through_date="2026-12-08", sectors=("0015", "0013", "0014"),
                                   include_intraday=True, clock=lambda: "2026-12-09T10:05:00+09:00")
        # 0014 (-0.96pp intraday) and 0013 (-1.21pp intraday) MUST both rank ahead of 0015 (intraday missing -> tier 1)
        self.assertEqual([row["code"] for row in mixed["sectors_ranked"]], ["0014", "0013", "0015"])
        by_code = {row["code"]: row for row in mixed["sectors_ranked"]}
        self.assertIsNone(by_code["0014"]["rel_vs_kospi_1d_pp"])
        self.assertIsNone(by_code["0014"]["rel_vs_kospi_window_pp"])

        # Malformed bars / negative snapshot counts degrade cleanly into missing_sources without crashing
        bad_res = prep.market_survey(
            lambda q: {"status": "ok", "bars": [None]} if q["op"] == "index_daily" else {
                "status": "ok", "index_level": "5200", "change_pct": "0.1",
                "advancing": -1, "declining": 10, "unchanged": 0, "turnover_provider_units": 10,
            },
            through_date="2026-12-08", sectors=(), include_intraday=True,
            clock=lambda: "2026-12-09T10:05:00+09:00",
        )
        self.assertEqual(bad_res["status"], "incomplete")
        self.assertEqual(len(bad_res["missing_sources"]), 5)

    def test_screen_symbols_and_build_plan_draft_freeze_cleanly(self):
        through = date.fromisoformat(DAYS[20]).isoformat()
        kospi = _csv_rows([100] * 21, volume=5000).decode("ascii")
        strong = _csv_rows([100] * 20 + [115], volume=1000).decode("ascii")
        weak = _csv_rows([100] * 20 + [92], volume=1000).decode("ascii")

        def fetch(query):
            if query["op"] == "recent_history":
                if query["symbol"] == "005380":
                    return {"status": "ok", "source": "KIS live REST", "stock_csv": strong, "kospi_csv": kospi}
                if query["symbol"] == "005930":
                    return {"status": "ok", "source": "KIS live REST", "stock_csv": weak, "kospi_csv": kospi}
                if query["symbol"] == "000660":
                    return {"status": "ok", "source": "KIS live REST", "stock_csv": strong, "kospi_csv": kospi}
                return {"status": "error", "error": "unavailable"}
            if query["op"] == "quote":
                if query["symbol"] == "000660":
                    return {"status": "ok", "price_krw": 116, "trading_state": "halted",
                            "forced_exclusions": ["trading_halt"]}
                return {"status": "ok", "price_krw": 116, "trading_state": "traded", "forced_exclusions": []}
            raise AssertionError(query)

        screened = prep.screen_symbols(fetch, ["005930", "000660", "005380", "035720"],
                                       through_date=through, include_intraday=True)
        self.assertEqual(screened["status"], "ok")
        self.assertEqual(screened["rule_version"], "mnf-daily-screen-research-v2")
        self.assertEqual(screened["eligible_candidates"], ["005380"])
        by_sym = {row["symbol"]: row for row in screened["candidates"]}
        self.assertEqual(by_sym["005380"]["disposition"], "scenario_draft_candidate")
        self.assertEqual(by_sym["000660"]["disposition"], "screened_out")
        self.assertIn("forced_exclusion:trading_halt", by_sym["000660"]["reasons"])
        self.assertEqual(by_sym["005930"]["disposition"], "screened_out")
        self.assertEqual(by_sym["035720"]["disposition"], "unavailable")
        self.assertFalse(screened["order_authorized"])

        # Bad min_avg_turnover_krw must fail upfront before issuing any KIS fetch
        called = []
        with self.assertRaises(ValueError):
            prep.screen_symbols(lambda q: called.append(q), ["005380"],
                                through_date=through, min_avg_turnover_krw="not-a-number")
        self.assertEqual(called, [])

        # Zero-close corrupt CSV must be isolated per symbol (never crash the batch)
        corrupt_csv = "\n".join(f"{d},100,102,98,0,100" for d in DAYS[:21]) + "\n"
        corrupt_screen = prep.screen_symbols(
            lambda q: {"status": "ok", "stock_csv": corrupt_csv, "kospi_csv": kospi}
            if q["symbol"] == "000270" else fetch(q),
            ["000270", "005380"], through_date=through,
        )
        self.assertEqual(corrupt_screen["eligible_candidates"], ["005380"])
        self.assertEqual({r["symbol"]: r["disposition"] for r in corrupt_screen["candidates"]}["000270"], "unavailable")

        # Halted quote without forced_exclusions list still screens out the symbol
        halt_only = prep.screen_symbols(
            lambda q: ({"status": "ok", "price_krw": 116, "trading_state": "halted"}
                       if q["op"] == "quote" else fetch(q)),
            ["005380"], through_date=through, include_intraday=True,
        )
        self.assertEqual(halt_only["candidates"][0]["disposition"], "screened_out")
        self.assertIn("forced_exclusion:trading_halt", halt_only["candidates"][0]["reasons"])
        self.assertEqual(halt_only["candidates"][0]["forced_exclusions_status"], "checked")
        self.assertEqual(halt_only["warnings"], [])

        # Legacy quote without trading_state / forced_exclusions must surface unavailable check (never pretend checked)
        legacy_quote = prep.screen_symbols(
            lambda q: ({"status": "ok", "price_krw": 116} if q["op"] == "quote" else fetch(q)),
            ["005380"], through_date=through, include_intraday=True,
        )
        self.assertEqual(legacy_quote["candidates"][0]["forced_exclusions_status"], "unavailable")
        self.assertIn("intraday_exclusion_flags_unavailable", legacy_quote["warnings"])
        daily_only = prep.screen_symbols(fetch, ["005380"], through_date=through, include_intraday=False)
        self.assertEqual(daily_only["candidates"][0]["forced_exclusions_status"], "not_requested")
        self.assertEqual(daily_only["warnings"], [])

        # MCP screen_krx_symbols delegates cleanly and rejects bad inputs
        mcp_screen = mnf_mcp.screen_symbols_tool(["005380"], through, fetch=fetch)
        self.assertEqual(mcp_screen["eligible_candidates"], ["005380"])
        self.assertFalse(mcp_screen["order_authorized"])
        self.assertEqual(mnf_mcp.screen_symbols_tool(["005380"], through, min_avg_turnover_krw="bad",
                                                     fetch=fetch)["status"], "invalid_request")

        # Build a freeze-ready Stage-1 draft and freeze it into mnf_operations (linking prior post_close!)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            day, prev = fixtures.MONDAY, "2025-03-07"
            with patch.object(mnf, "now", return_value=fixtures.at(prev, "08:30")):
                mnf.freeze(root, {
                    "mode": "forward",
                    "session": {"date": prev, "venue": "KRX", "source": "synthetic",
                                "previous_close": fixtures.at("2025-03-06", "15:30"),
                                "open": fixtures.at(prev, "09:00"), "close": fixtures.at(prev, "15:30")},
                    "evidence": fixtures.evidence("2025-03-06", "18:00"),
                    "prepared_by": "test", "market": {"permission": "unknown", "groups": [], "context": "prior"},
                    "sectors": "prior", "holdings": [], "candidates": [], "watchlist_limit": 1,
                    "entry": None, "no_entry_reason": "prior", "prohibitions": ["p"],
                })
            with patch.object(mnf, "now", return_value=fixtures.at(prev, "15:46")):
                prior_close = mnf.record(root, prev, "post_close", {
                    **dict.fromkeys(mnf.POST_CLOSE, "prior review"),
                    "evidence": fixtures.evidence(prev, "15:45", finality="provisional"),
                    "checks": {}, "held_decisions": {}, "actions": [], "metrics": dict.fromkeys(mnf.METRICS),
                })
            with patch.object(mnf, "now", return_value=fixtures.at(day, "08:30")), \
                 patch.object(journal, "now", return_value=fixtures.at(prev, "17:00")):
                doc = root / "005380.md"
                doc.write_text("# s-005380-v1\n\n운송장비 주도주 돌파 가설 · manual_required\n")
                frozen_sc = journal.freeze(root, "s-005380", 1, doc, fixtures.at("2025-03-31", "15:30"))
                base_candidate = {
                    "symbol": "005380",
                    "scenario": {"id": "s-005380", "version": 1, "plan_sha256": frozen_sc["plan_sha256"]},
                    "group": "운송장비", "reason": "상대강도 및 거래량", "next_check": "09:05 확인",
                    "liquidity": "충분", "structure": "상승 추세", "location": "돌파 구간",
                    "flow": "확인 필요", "event_risk": "공시 이상 없음",
                }
                base_entry = {
                    "hypothesis": "주도 업종 지속", "invalidation": "95000 이탈",
                    "manual_required": False,
                    "first_check_at": fixtures.at(day, "09:05"),
                    "expires_at": fixtures.at(day, "11:00"),
                    "branches": {"expected": "상한 이내 진입", "stronger": "상한 초과 보류",
                                 "different": "조건 미달 보류"},
                }
                base_risk = {
                    "trigger": "100000", "cap": "103000", "protect": "95000", "target": "120000",
                    "stress_exit": "93000", "cost_per_unit": "300", "risk_budget": "100000",
                    "max_position_value": "2000000", "max_total_exposure": "5000000",
                    "existing_exposure": "0", "tranche_count": 2,
                }
                sess_info = {"date": day, "venue": "KRX", "source": "synthetic",
                             "previous_close": fixtures.at(prev, "15:30"),
                             "open": fixtures.at(day, "09:00"), "close": fixtures.at(day, "15:30")}
                # Guardrails: must reject requires_attention=True, screened_out/excluded, forced_exclusions, non-bool manual_required
                for bad_cand, bad_ent in (
                    ({**base_candidate, "requires_attention": True}, base_entry),
                    ({**base_candidate, "disposition": "screened_out"}, base_entry),
                    ({**base_candidate, "forced_exclusions": ["trading_halt"]}, base_entry),
                    (base_candidate, {**base_entry, "manual_required": "false"}),
                ):
                    with self.assertRaises(ValueError):
                        prep.build_plan_draft(
                            session_info=sess_info,
                            market={"permission": "selective", "groups": ["운송장비"], "context": "업종 차별화"},
                            sectors="운송장비 상대강도 1위", candidate=bad_cand, entry_params=bad_ent,
                            risk_spec=base_risk, clock=lambda: fixtures.at(day, "08:30"),
                        )

                draft = prep.build_plan_draft(
                    session_info=sess_info,
                    market={"permission": "selective", "groups": ["운송장비"], "context": "업종 차별화"},
                    sectors="운송장비 상대강도 1위", candidate=base_candidate, entry_params=base_entry,
                    risk_spec=base_risk, clock=lambda: fixtures.at(day, "08:30"),
                )
                self.assertEqual(draft["status"], "draft_unapproved")
                self.assertEqual(draft["execution_mode"], "auto_condition_check_after_cio_freeze")
                self.assertFalse(draft["order_authorized"])
                book = mnf.freeze(root, draft["plan"])
                self.assertEqual(book["plan"]["entry"]["risk"]["quantity"], 9)
                self.assertEqual(book["prior_post_close_id"], prior_close["record_id"])
                self.assertFalse(book["order_authorized"])

                # Close-basis confirmation validates confirmed_close + entry_price_basis and freezes cleanly
                close_entry = {
                    **base_entry,
                    "confirmation": {"basis": "close", "op": "ge", "price": 100000},
                    "confirmed_close": {
                        "venue": "KRX", "basis": "close", "state": "traded", "price": 100500,
                        "evidence": {"source": "KIS confirmed close", "at": fixtures.at(prev, "15:30"),
                                     "available_at": fixtures.at(prev, "17:30"), "finality": "final"},
                    },
                    "entry_price_basis": "open",
                }
                close_draft = prep.build_plan_draft(
                    session_info=sess_info,
                    market={"permission": "selective", "groups": ["운송장비"], "context": "업종 차별화"},
                    sectors="운송장비 상대강도 1위", candidate=base_candidate, entry_params=close_entry,
                    risk_spec=base_risk, clock=lambda: fixtures.at(day, "08:30"),
                )
                self.assertEqual(close_draft["status"], "draft_unapproved")
                with TemporaryDirectory() as tmp2:
                    root2 = Path(tmp2)
                    with patch.object(journal, "now", return_value=fixtures.at(prev, "17:00")):
                        doc2 = root2 / "005380.md"
                        doc2.write_text("# s-005380-v1\n\n운송장비 주도주 돌파 가설 · manual_required\n")
                        sc2 = journal.freeze(root2, "s-005380", 1, doc2, fixtures.at("2025-03-31", "15:30"))
                    close_draft["plan"]["candidates"][0]["scenario"]["plan_sha256"] = sc2["plan_sha256"]
                    book2 = mnf.freeze(root2, close_draft["plan"])
                    self.assertEqual(book2["plan"]["entry"]["confirmation"]["basis"], "close")
                    self.assertEqual(book2["plan"]["entry"]["entry_price_basis"], "open")

                # Reject missing/bad confirmed_close, forward clock >= open, future evidence, bad holdings, >100 observe, NaN
                for kwargs in (
                    {"entry_params": {**base_entry, "confirmation": {"basis": "close", "op": "ge", "price": 100000}}},
                    {"entry_params": {**close_entry, "entry_price_basis": "close"}},
                    {"clock": lambda: fixtures.at(day, "10:30")},
                    {"evidence": fixtures.evidence(day, "08:50"), "clock": lambda: fixtures.at(day, "08:30")},
                    {"holdings": [{"symbol": "005930"}]},
                    {"observe": [{"symbol": f"{i:06d}"} for i in range(100001, 100101)]},
                    {"candidate": {**base_candidate, "score": float("nan")}},
                ):
                    with self.subTest(rejected=kwargs), self.assertRaises(ValueError):
                        prep.build_plan_draft(
                            session_info=sess_info,
                            market={"permission": "selective", "groups": ["운송장비"], "context": "업종 차별화"},
                            sectors="운송장비 상대강도 1위",
                            candidate=kwargs.get("candidate", base_candidate),
                            entry_params=kwargs.get("entry_params", base_entry),
                            risk_spec=base_risk,
                            holdings=kwargs.get("holdings", ()),
                            observe=kwargs.get("observe", ()),
                            evidence=kwargs.get("evidence"),
                            clock=kwargs.get("clock", lambda: fixtures.at(day, "08:30")),
                        )

    def test_plan_aware_observer_monitors_holdings_and_preapproved_entry_and_links_prior_outcome(self):
        case = fixtures.MnfOperationsTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        root = case.root
        day, prev, at = fixtures.MONDAY, "2025-03-07", fixtures.at

        # Prepare a prior session with post_close so next-day pre_open records its confirmed outcome
        with patch.object(mnf, "now", return_value=at(prev, "15:50")):
            prior_plan = case.plan(prev, "2025-03-06")
            prior_plan["mode"] = "forward"
            prior_plan["evidence"] = fixtures.evidence("2025-03-06", "18:00")
            prior_plan["entry"] = None
            prior_plan["candidates"] = []
            prior_plan["no_entry_reason"] = "prior"
            prior_plan["holdings"] = []
        with patch.object(mnf, "now", return_value=at(prev, "08:40")):
            mnf.freeze(root, prior_plan)
        with patch.object(mnf, "now", return_value=at(prev, "15:46")):
            prior_close = case.close(prev)
            prior_close["evidence"] = fixtures.evidence(prev, "15:45", finality="provisional")
            prior_close["checks"] = {}
            prior_close["held_decisions"] = {}
            mnf.record(root, prev, "post_close", prior_close)

        # Freeze Monday plan with existing holding 005930 (last <= 97 watch, close <= 95 exit)
        # and Stage-1 pre-approved entry 000660 (manual_required=False, first_check_at=09:05, trigger=100, cap=104)
        plan = case.plan(day, prev)
        plan["mode"] = "forward"
        plan["entry"]["manual_required"] = False
        plan["entry"]["first_check_at"] = at(day, "09:05")
        with patch.object(mnf, "now", return_value=at(day, "08:30")):
            mnf.freeze(root, plan)

        calendar = {
            "source": "synthetic exchange calendar",
            "sessions": [{"date": day, "previous_close": at(prev, "15:30"),
                          "open": at(day, "09:00"), "close": at(day, "15:30")}],
        }
        queue = DeliveryQueue(root / "delivery.sqlite3")
        quote_prices = {"005930": 96, "000660": 102}

        def fetch(query):
            if query["op"] == "index_daily":
                return {"status": "ok", "bars": [{"date": prev, "index_close": "5200.00", "turnover_provider_units": 100}]}
            if query["op"] == "index_snapshot":
                return {"status": "ok", "index_level": "5210.00", "change_pct": "0.19",
                        "advancing": 500, "declining": 300, "unchanged": 40, "turnover_provider_units": 50}
            if query["op"] == "quote":
                sym = query["symbol"]
                val = quote_prices[sym]
                if isinstance(val, dict):
                    return val
                return {"status": "ok", "price_krw": val, "trading_state": "traded", "forced_exclusions": []}
            raise AssertionError(query)

        # 1. Pre-open at 08:50 records real market summary AND links prior day's confirmed outcome
        with patch.object(mnf, "now", return_value=at(day, "08:50")):
            res = mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "08:50"), chat_id="222")
        self.assertEqual(res[0]["status"], "final")
        with patch.object(mnf, "now", return_value=at(day, "08:51")):
            brief = mnf.briefing(root, day, at=at(day, "08:51"))
            self.assertIn("KOSPI 5200.00", brief["changes"]["observations"]["domestic_market"])
            prior_revealed = mnf.day_view(root, prev, at=at(day, "08:51"), reveal=True)
            self.assertEqual(len(prior_revealed["outcomes"]), 1)
        self.assertIsNotNone(queue.claim("222"))

        # 2. Plan-driven entry_check at 09:05 evaluates holding protection + pre-approved entry automatically!
        with patch.object(mnf, "now", return_value=at(day, "09:05")):
            res = mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "09:05"), chat_id="222")
        self.assertEqual([(r["phase"], r["status"]) for r in res], [("pre_open", "final"), ("entry_check", "final")])
        with patch.object(mnf, "now", return_value=at(day, "09:06")):
            view = mnf.day_view(root, day, at=at(day, "09:06"))
        self.assertEqual(view["entry"]["status"], "condition_met")
        self.assertEqual(view["intraday"][0]["held_protection"][0]["status"], "condition_met")
        self.assertEqual(view["intraday"][0]["held_protection"][0]["planned_response"], "watch")
        alert = queue.claim("222")["text"]
        self.assertIn("보유 005930", alert)
        self.assertIn("신규 000660 · 사전 조건 충족 · 체결 확인 없음", alert)
        self.assertLess(alert.index("보유 005930"), alert.index("신규 000660"))

        # 2b. At 09:11 (after 5m fresh_until expires, before next slot): MUST NOT emit false "해제됐어요" alert!
        with patch.object(mnf, "now", return_value=at(day, "09:11")):
            mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "09:11"), chat_id="222")
        self.assertIsNone(queue.claim("222"))

        # 3. At 10:00 intraday: if 000660 quote fails, 005930 protection STILL evaluates while 000660 fails closed
        quote_prices["000660"] = {"status": "error", "error": "timeout"}
        with patch.object(mnf, "now", return_value=at(day, "10:00")):
            mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "10:00"), chat_id="222")
        with patch.object(mnf, "now", return_value=at(day, "10:01")):
            view10 = mnf.day_view(root, day, at=at(day, "10:01"))
        self.assertEqual(view10["intraday"][-1]["held_protection"][0]["status"], "condition_met")
        self.assertEqual(view10["entry"]["status"], "missing")
        # 000660 dropped from alerts while 005930 stays active
        alert10 = queue.claim("222")["text"]
        self.assertIn("보유 005930", alert10)
        self.assertNotIn("신규 000660", alert10)

        # 4. At 15:45 post_close: snapshot stays provisional -> close stop-loss (<=95) is NOT prematurely triggered
        quote_prices["005930"] = {"status": "ok", "price_krw": 90, "trading_state": "traded",
                                  "forced_exclusions": ["market_warning_caution"]}
        quote_prices["000660"] = 100
        with patch.object(mnf, "now", return_value=at(day, "15:45")):
            res_close = mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "15:45"), chat_id="222")
        self.assertEqual(res_close[-1]["phase"], "post_close")
        self.assertEqual(res_close[-1]["status"], "provisional")
        with patch.object(mnf, "now", return_value=at(day, "15:46")):
            view_close = mnf.day_view(root, day, at=at(day, "15:46"))
        self.assertEqual(view_close["close_protection"][0]["status"], "information_missing")
        self.assertIn("market_warning_caution",
                      view_close["post_close"]["value"]["held_decisions"]["005930"]["reason"])

    def test_plan_aware_observer_flags_halted_or_warned_tracked_symbol_without_silencing_holdings(self):
        case = fixtures.MnfOperationsTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        root, day, prev, at = case.root, fixtures.MONDAY, "2025-03-07", fixtures.at
        plan = case.plan(day, prev)
        plan["mode"] = "forward"
        plan["entry"]["manual_required"] = False
        plan["entry"]["first_check_at"] = at(day, "10:00")
        with patch.object(mnf, "now", return_value=at(day, "08:30")):
            mnf.freeze(root, plan)
        calendar = {
            "source": "synthetic exchange calendar",
            "sessions": [{"date": day, "previous_close": at(prev, "15:30"),
                          "open": at(day, "09:00"), "close": at(day, "15:30")}],
        }

        def fetch(query):
            if query["op"] == "index_daily":
                return {"status": "ok", "bars": [{"date": prev, "index_close": "5200.00", "turnover_provider_units": 100}]}
            if query["op"] == "index_snapshot":
                return {"status": "ok", "index_level": "5200.00", "change_pct": "0.00",
                        "advancing": 400, "declining": 400, "unchanged": 40, "turnover_provider_units": 50}
            if query["symbol"] == "005930":
                return {"status": "ok", "price_krw": 96, "trading_state": "traded", "forced_exclusions": []}
            return {"status": "ok", "price_krw": 102, "trading_state": "halted",
                    "forced_exclusions": ["trading_halt", "market_warning_warning"]}

        with patch.object(mnf, "now", return_value=at(day, "08:50")):
            mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "08:50"))
        with patch.object(mnf, "now", return_value=at(day, "10:00")):
            mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "10:00"))
        with patch.object(mnf, "now", return_value=at(day, "10:01")):
            view = mnf.day_view(root, day, at=at(day, "10:01"))
        self.assertEqual(view["entry"]["status"], "manual_required")
        self.assertEqual(view["intraday"][-1]["held_protection"][0]["status"], "condition_met")

    def test_open_gap_keeps_last_basis_when_plan_expects_last_and_blocks_entry_on_index_failure(self):
        case = fixtures.MnfOperationsTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        root, day, prev, at = case.root, fixtures.MONDAY, "2025-03-07", fixtures.at
        plan = case.plan(day, prev)
        plan["mode"] = "forward"
        plan["entry"]["manual_required"] = False
        plan["entry"]["first_check_at"] = at(day, "09:00")
        with patch.object(mnf, "now", return_value=at(day, "08:30")):
            mnf.freeze(root, plan)
        calendar = {
            "source": "synthetic exchange calendar",
            "sessions": [{"date": day, "previous_close": at(prev, "15:30"),
                          "open": at(day, "09:00"), "close": at(day, "15:30")}],
        }
        fail_index = False

        def fetch(query):
            if query["op"] == "index_daily":
                return {"status": "ok", "bars": [{"date": prev, "index_close": "5200.00", "turnover_provider_units": 100}]}
            if query["op"] == "index_snapshot":
                if fail_index:
                    return {"status": "error", "error": "down"}
                return {"status": "ok", "index_level": "5200.00", "change_pct": "0.00",
                        "advancing": 400, "declining": 400, "unchanged": 40, "turnover_provider_units": 50}
            return {"status": "ok", "price_krw": 102 if query["symbol"] == "000660" else 96,
                    "open_krw": 101 if query["symbol"] == "000660" else 98,
                    "trading_state": "traded", "forced_exclusions": []}

        with patch.object(mnf, "now", return_value=at(day, "08:50")):
            mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "08:50"))
        with patch.object(mnf, "now", return_value=at(day, "09:00")):
            mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "09:00"))
        with patch.object(mnf, "now", return_value=at(day, "09:01")):
            view = mnf.day_view(root, day, at=at(day, "09:01"))
        # Entry confirmation is basis="last", so open_gap must NOT emit basis="open" and trigger different_basis
        self.assertEqual(view["entry"]["status"], "condition_met")
        self.assertEqual(view["intraday"][0]["record"]["value"]["checks"]["000660"]["basis"], "last")

        # If index snapshot fails at 10:00, holding protection still evaluates while entry blocks to manual_required
        fail_index = True
        with patch.object(mnf, "now", return_value=at(day, "10:00")):
            mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "10:00"))
        with patch.object(mnf, "now", return_value=at(day, "10:01")):
            view10 = mnf.day_view(root, day, at=at(day, "10:01"))
        self.assertEqual(view10["entry"]["status"], "manual_required")
        self.assertEqual(view10["intraday"][-1]["held_protection"][0]["status"], "condition_met")

    def test_open_basis_entry_holding_slot_and_backward_clock_step_and_bad_quote(self):
        case = fixtures.MnfOperationsTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        root, day, prev, at = case.root, fixtures.MONDAY, "2025-03-07", fixtures.at
        # Plan has open-only holding protection on 005930 AND open-basis entry on 000660 starting at 09:05
        plan = case.plan(day, prev)
        plan["mode"] = "forward"
        plan["holdings"][0]["conditions"] = [
            {"basis": "open", "op": "le", "price": 95, "action": "exit", "reason": "시초가 갭하락 청산"},
            {"basis": "close", "op": "le", "price": 94, "action": "exit", "reason": "종가 이탈"},
        ]
        plan["entry"]["manual_required"] = False
        plan["entry"]["first_check_at"] = at(day, "09:05")
        plan["entry"]["confirmation"] = {"basis": "open", "op": "ge", "price": 100}
        with patch.object(mnf, "now", return_value=at(day, "08:30")):
            mnf.freeze(root, plan)
        calendar = {
            "source": "synthetic exchange calendar",
            "sessions": [{"date": day, "previous_close": at(prev, "15:30"),
                          "open": at(day, "09:00"), "close": at(day, "15:30")}],
        }

        def fetch(query):
            if query["op"] == "index_daily":
                return {"status": "ok", "bars": [{"date": prev, "index_close": "5200.00", "turnover_provider_units": 100}]}
            if query["op"] == "index_snapshot":
                return {"status": "ok", "index_level": "5200.00", "change_pct": "0.00",
                        "advancing": 400, "declining": 400, "unchanged": 40, "turnover_provider_units": 50}
            if query["symbol"] == "005930":
                return {"status": "ok", "price_krw": 96, "open_krw": 94, "trading_state": "traded", "forced_exclusions": []}
            return {"status": "ok", "price_krw": 102, "open_krw": 101, "trading_state": "traded", "forced_exclusions": []}

        # Backward 2s clock step during pre_open collect() must NOT cause blocked_ValueError
        step_times = iter([
            "2025-03-10T08:50:01+09:00",  # observed
            "2025-03-10T08:50:01+09:00",  # deadline check
            "2025-03-10T08:50:01+09:00",  # ensure_plan
            "2025-03-10T08:50:01+09:00",  # collect requested_at
            "2025-03-10T08:49:59+09:00",  # collect available_at (stepped back 2s!)
            "2025-03-10T08:49:59+09:00",  # receipt available_at
        ])
        with patch.object(mnf, "now", return_value="2025-03-10T08:49:59+09:00"):
            pre_res = mnf_observer.tick(root, calendar, fetch, clock=lambda: next(step_times))
        self.assertEqual(pre_res, [{"day": day, "phase": "pre_open", "status": "final", "record_id": pre_res[0]["record_id"]}])

        # 09:00 auto-scheduled open_gap slot evaluates holding basis="open" exit protection!
        with patch.object(mnf, "now", return_value=at(day, "09:00")):
            res09 = mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "09:00"))
        self.assertEqual([r["phase"] for r in res09], ["pre_open", "open_gap"])
        with patch.object(mnf, "now", return_value=at(day, "09:01")):
            v09 = mnf.day_view(root, day, at=at(day, "09:01"))
        self.assertEqual(v09["intraday"][-1]["held_protection"][0]["status"], "condition_met")
        self.assertEqual(v09["intraday"][-1]["held_protection"][0]["planned_response"], "exit")

        # 09:05 entry_check and 10:00 intraday BOTH keep basis="open" for open-basis entry & open-only holding!
        with patch.object(mnf, "now", return_value=at(day, "09:05")):
            mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "09:05"))
        with patch.object(mnf, "now", return_value=at(day, "10:00")):
            mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "10:00"))
        with patch.object(mnf, "now", return_value=at(day, "10:01")):
            v10 = mnf.day_view(root, day, at=at(day, "10:01"))
        self.assertEqual(v10["entry"]["status"], "condition_met")
        self.assertEqual(v10["intraday"][-1]["held_protection"][0]["status"], "condition_met")

        # Invalid quote with status="ok" and price_krw=0 must NOT increment ok_count to "final"
        raw_bad = {"quotes": {"005930": {"status": "ok", "price_krw": 0}, "000660": {"status": "ok"}}}
        checks, _, ok_count = mnf_observer._build_checks_and_exceptions(plan, raw_bad, checkpoint="planned_entry")
        self.assertEqual(ok_count, 0)
        self.assertEqual(checks["005930"]["state"], "missing")
        self.assertEqual(checks["000660"]["state"], "missing")

    def test_holding_quote_failure_keeps_alert_and_never_shows_nothing_to_check(self):
        case = fixtures.MnfOperationsTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        root, day, prev, at = case.root, fixtures.MONDAY, "2025-03-07", fixtures.at
        plan = case.plan(day, prev)
        plan["mode"] = "forward"
        plan["entry"]["manual_required"] = False
        plan["entry"]["first_check_at"] = at(day, "09:05")
        with patch.object(mnf, "now", return_value=at(day, "08:30")):
            mnf.freeze(root, plan)
        calendar = {
            "source": "synthetic exchange calendar",
            "sessions": [{"date": day, "previous_close": at(prev, "15:30"),
                          "open": at(day, "09:00"), "close": at(day, "15:30")}],
        }
        queue = DeliveryQueue(root / "delivery.sqlite3")
        quotes = {
            "005930": {"status": "ok", "price_krw": 96, "trading_state": "traded", "forced_exclusions": []},
            "000660": {"status": "ok", "price_krw": 98, "trading_state": "traded", "forced_exclusions": []},
        }

        def fetch(query):
            if query["op"] == "index_daily":
                return {"status": "ok", "bars": [{"date": prev, "index_close": "5200.00", "turnover_provider_units": 100}]}
            if query["op"] == "index_snapshot":
                return {"status": "ok", "index_level": "5200.00", "change_pct": "0.00",
                        "advancing": 400, "declining": 400, "unchanged": 40, "turnover_provider_units": 50}
            return quotes[query["symbol"]]

        msg_seq = iter(range(1, 20))

        def drain_as_sent():
            item = queue.claim("222")
            if item is not None:
                queue.finish("222", item["id"], item["attempt"], "sent", message_id=next(msg_seq))
            return item

        with patch.object(mnf, "now", return_value=at(day, "08:50")):
            mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "08:50"), chat_id="222")
        self.assertIsNotNone(drain_as_sent())

        # 09:05: holding 005930 triggers watch protection
        with patch.object(mnf, "now", return_value=at(day, "09:05")):
            mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "09:05"), chat_id="222")
        alert09 = drain_as_sent()["text"]
        self.assertIn("보유 005930 · 사전 조건 충족", alert09)

        # 10:00: holding 005930 quote fails while entry 000660 succeeds (unmet).
        # MUST alert missing holding status instead of emitting a false "해제됐어요" notice!
        quotes["005930"] = {"status": "error", "error": "timeout"}
        with patch.object(mnf, "now", return_value=at(day, "10:00")):
            mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "10:00"), chat_id="222")
        alert10 = drain_as_sent()["text"]
        self.assertIn("보유 005930 · 미확인", alert10)
        self.assertNotIn("해제됐어요", alert10)

        # 10:01: /invest home must NOT claim "지금 확인할 일 없음" while holding quote is missing
        with patch.object(mnf, "now", return_value=at(day, "10:01")):
            home = mnf_gateway.Runtime(root, {"user_id": "111", "chat_id": "222"}).home(day, at(day, "10:01"))
        rendered = presentation.render_home(home)
        self.assertIn("보유 005930 · 미확인", rendered)
        self.assertNotIn("지금 확인할 일 없음", rendered)

        # 10:06: after 5m fresh_until expires, missing holding alert stays active (no false cleared alert)
        with patch.object(mnf, "now", return_value=at(day, "10:06")):
            mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "10:06"), chat_id="222")
        self.assertIsNone(queue.claim("222"))


class ReleaseAndCliBoundaryTests(unittest.TestCase):
    def test_cli_size_command_and_mcp_size_tool(self):
        with TemporaryDirectory() as tmp:
            spec_path = Path(tmp) / "risk.json"
            write(spec_path, {
                "trigger": "100", "cap": "104", "protect": "95", "target": "120",
                "stress_exit": "91", "cost_per_unit": "1", "risk_budget": "150",
                "max_position_value": "1200", "max_total_exposure": "3000", "existing_exposure": "1000",
            })
            with redirect_stdout(StringIO()) as out:
                rc = mnf_cli.main(["--store", tmp, "size", str(spec_path)])
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["quantity"], 10)
            self.assertFalse(payload["order_authorized"])
            self.assertEqual(mnf_mcp.size_plan_tool({"trigger": "bad"})["status"], "invalid_request")

    def test_cli_draft_command_and_mcp_draft_tool(self):
        day, prev, at = fixtures.MONDAY, "2025-03-07", fixtures.at
        valid_spec = {
            "session_info": {
                "date": day, "venue": "KRX", "source": "synthetic",
                "previous_close": at(prev, "15:30"), "open": at(day, "09:00"), "close": at(day, "15:30"),
            },
            "market": {"permission": "selective", "groups": ["운송장비"], "context": "업종 차별화"},
            "sectors": "운송장비 상대강도 1위",
            "candidate": {
                "symbol": "005380",
                "group": "운송장비", "reason": "상대강도 및 거래량", "next_check": "09:05 확인",
                "liquidity": "충분", "structure": "상승 추세", "location": "돌파 구간",
                "flow": "확인 필요", "event_risk": "공시 이상 없음",
            },
            "entry_params": {
                "hypothesis": "주도 업종 지속", "invalidation": "95000 이탈",
                "manual_required": False,
                "first_check_at": at(day, "09:05"), "expires_at": at(day, "11:00"),
                "branches": {"expected": "상한 이내 진입", "stronger": "상한 초과 보류",
                             "different": "조건 미달 보류"},
            },
            "risk_spec": {
                "trigger": "100000", "cap": "103000", "protect": "95000", "target": "120000",
                "stress_exit": "93000", "cost_per_unit": "300", "risk_budget": "100000",
                "max_position_value": "2000000", "max_total_exposure": "5000000",
                "existing_exposure": "0", "tranche_count": 2,
            },
            "observe": [{"symbol": "000270", "group": "운송장비", "reason": "동조 관찰",
                         "next_check": "장후 확인", "requires_attention": False}],
            "excluded": [{"symbol": "005930", "group": "전기전자", "reason": "약세 제외",
                          "next_check": "없음", "requires_attention": False}],
            "evidence": fixtures.evidence(prev, "18:00"),
        }
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = root / "store"
            store.mkdir()
            spec_path = root / "draft.json"
            write(spec_path, valid_spec)
            with redirect_stdout(StringIO()) as out:
                rc = mnf_cli.main(["--store", str(store), "draft", str(spec_path)])
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["status"], "draft_unapproved")
            self.assertEqual(payload["review_status"], "unreviewed")
            self.assertFalse(payload["order_authorized"])
            self.assertEqual(payload["sizing"]["quantity"], 9)
            self.assertEqual(payload["plan"]["entry"]["risk"]["quantity"], 9)
            self.assertEqual(payload["plan"]["watchlist_limit"], 2)
            # Read-only guarantee: draft must never write into the operations store
            self.assertEqual(list(store.iterdir()), [])

            # Zero capacity returns exit 0 with zero_capacity JSON and plan=None (no writes)
            zero_path = root / "zero.json"
            write(zero_path, {**valid_spec, "risk_spec": {**valid_spec["risk_spec"], "existing_exposure": "5000000"}})
            with redirect_stdout(StringIO()) as out:
                rc_zero = mnf_cli.main(["--store", str(store), "draft", str(zero_path)])
            self.assertEqual(rc_zero, 0)
            zero_payload = json.loads(out.getvalue())
            self.assertEqual(zero_payload["status"], "zero_capacity")
            self.assertFalse(zero_payload["order_authorized"])
            self.assertIsNone(zero_payload["plan"])
            self.assertEqual(list(store.iterdir()), [])

            # Alias "session" works; invalid specs exit 1 with JSON error on stderr
            alias_spec = {k: v for k, v in valid_spec.items() if k != "session_info"}
            alias_spec["session"] = valid_spec["session_info"]
            alias_path = root / "alias.json"
            write(alias_path, alias_spec)
            with redirect_stdout(StringIO()) as out:
                self.assertEqual(mnf_cli.main(["--store", str(store), "draft", str(alias_path)]), 0)
            self.assertEqual(json.loads(out.getvalue())["status"], "draft_unapproved")

            bad_path = root / "bad.json"
            write(bad_path, {**valid_spec, "unexpected_key": 1})
            with redirect_stderr(StringIO()) as err:
                rc_bad = mnf_cli.main(["--store", str(store), "draft", str(bad_path)])
            self.assertEqual(rc_bad, 1)
            self.assertEqual(json.loads(err.getvalue())["status"], "error")

            # NaN inside JSON input must exit 1 with JSON error on stderr (never crash with traceback)
            nan_path = root / "nan.json"
            nan_path.write_text(json.dumps({**valid_spec, "candidate": {**valid_spec["candidate"], "x": float("nan")}}))
            with redirect_stderr(StringIO()) as err:
                rc_nan = mnf_cli.main(["--store", str(store), "draft", str(nan_path)])
            self.assertEqual(rc_nan, 1)
            self.assertEqual(json.loads(err.getvalue())["status"], "error")

            # End-to-end CLI subprocess: draft (with close-basis confirmation) -> freeze in temp store
            repo = Path(__file__).resolve().parents[1]
            with patch.object(journal, "now", return_value=at(prev, "17:00")):
                doc = root / "005380.md"
                doc.write_text("# s-005380-v1\n\n운송장비 주도주 돌파 가설 · manual_required\n")
                frozen_sc = journal.freeze(store, "s-005380", 1, doc, at("2025-03-31", "15:30"))
            e2e_spec = {
                **valid_spec,
                "mode": "synthetic",
                "candidate": {
                    **valid_spec["candidate"],
                    "scenario": {"id": "s-005380", "version": 1, "plan_sha256": frozen_sc["plan_sha256"]},
                },
                "observe": [],
                "entry_params": {
                    **valid_spec["entry_params"],
                    "confirmation": {"basis": "close", "op": "ge", "price": 100000},
                    "confirmed_close": {
                        "venue": "KRX", "basis": "close", "state": "traded", "price": 100500,
                        "evidence": {"source": "KIS confirmed close", "at": at(prev, "15:30"),
                                     "available_at": at(prev, "17:30"), "finality": "final"},
                    },
                    "entry_price_basis": "open",
                },
            }
            e2e_spec_path = root / "e2e-draft.json"
            write(e2e_spec_path, e2e_spec)
            draft_proc = subprocess.run(
                ["/usr/bin/python3", "-B", "-m", "research.mnf", "--store", str(store), "draft", str(e2e_spec_path)],
                cwd=repo, capture_output=True, text=True, check=True,
            )
            draft_out = json.loads(draft_proc.stdout)
            self.assertEqual(draft_out["status"], "draft_unapproved")
            self.assertFalse(draft_out["order_authorized"])
            plan_path = root / "e2e-plan.json"
            write(plan_path, draft_out["plan"])
            freeze_proc = subprocess.run(
                ["/usr/bin/python3", "-B", "-m", "research.mnf", "--store", str(store), "freeze", str(plan_path)],
                cwd=repo, capture_output=True, text=True, check=True,
            )
            frozen_out = json.loads(freeze_proc.stdout)
            self.assertEqual(frozen_out["plan"]["entry"]["risk"]["quantity"], 9)
            self.assertEqual(frozen_out["plan"]["entry"]["confirmation"]["basis"], "close")
            self.assertFalse(frozen_out["order_authorized"])

            # Abbreviated --rev must be rejected by allow_abbrev=False
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as cm:
                mnf_cli.main(["--store", str(store), "week", day, "--rev", str(spec_path)])
            self.assertEqual(cm.exception.code, 2)

        # MCP draft_plan_tool: happy path, zero_capacity, and invalid_request edge cases
        mcp_ok = mnf_mcp.draft_plan_tool(valid_spec, clock=lambda: at(day, "08:30"))
        self.assertEqual(mcp_ok["status"], "draft_unapproved")
        self.assertFalse(mcp_ok["order_authorized"])
        self.assertEqual(mcp_ok["plan"]["entry"]["risk"]["quantity"], 9)

        mcp_zero = mnf_mcp.draft_plan_tool(
            {**valid_spec, "risk_spec": {**valid_spec["risk_spec"], "existing_exposure": "5000000"}},
            clock=lambda: at(day, "08:30"),
        )
        self.assertEqual(mcp_zero["status"], "zero_capacity")
        self.assertFalse(mcp_zero["order_authorized"])
        self.assertIsNone(mcp_zero["plan"])

        for bad_spec in (
            "not-a-dict",
            {},
            {**valid_spec, "session": valid_spec["session_info"]},
            {**valid_spec, "mode": "live"},
            {**valid_spec, "observe": "000270"},
            {**valid_spec, "prohibitions": "추격 매수 금지"},
            {**valid_spec, "candidate": {**valid_spec["candidate"], "forced_exclusions": ["trading_halt"]}},
            {**valid_spec, "entry_params": {**valid_spec["entry_params"], "branches": {"expected": "only"}}},
            {**valid_spec, "entry_params": {**valid_spec["entry_params"], "first_check_at": at(day, "08:55")}},
            {**valid_spec, "evidence": fixtures.evidence(day, "09:05")},
        ):
            with self.subTest(bad_spec=bad_spec):
                bad_reply = mnf_mcp.draft_plan_tool(bad_spec, clock=lambda: at(day, "08:30"))
                self.assertEqual(bad_reply["status"], "invalid_request")
                self.assertFalse(bad_reply["order_authorized"])

    def test_agy_ops_settings_allows_stage1_reads_and_denies_writes_and_week_review(self):
        repo = Path(__file__).resolve().parents[1]
        settings = json.loads((repo / "operate/agy-ops.settings.json").read_text(encoding="utf-8"))
        perms = settings["permissions"]
        self.assertIn("write_file(*)", perms["deny"])
        self.assertIn("edit_file(*)", perms["deny"])

        def extract_patterns(entries):
            patterns = []
            for item in entries:
                if item.startswith("command(regex:") and item.endswith(")"):
                    patterns.append(re.compile(item[len("command(regex:"):-1]))
            return patterns

        allow_re = extract_patterns(perms["allow"])
        deny_re = extract_patterns(perms["deny"])

        def permitted(cmd: str) -> bool:
            if any(pat.search(cmd) for pat in deny_re):
                return False
            return any(pat.search(cmd) for pat in allow_re)

        for cmd in (
            "./invest brief 2026-12-09",
            "./invest --store /tmp/week-test day 2026-12-09 --reveal",
            "./invest options 2026-12-09 req-1 --focus defer_new_risk",
            "./invest week 2026-12-07",
            "./invest --store /tmp/s week 2026-12-07",
            "./invest survey --through 2026-12-08 --no-intraday --sectors 0015 0029",
            "./invest screen --through 2026-12-08 --min-turnover 10000000000 --intraday 005930 005380",
            "./invest size /tmp/risk.json",
            "./invest draft /tmp/draft.json",
            "./mnf draft /tmp/draft.json",
        ):
            with self.subTest(allowed=cmd):
                self.assertTrue(permitted(cmd))

        for cmd in (
            "./invest week 2026-12-07 --review /tmp/w.json",
            "./invest week 2026-12-07 --review=/tmp/w.json",
            "./invest week --review /tmp/w.json 2026-12-07",
            "./invest week 2026-12-07 '--review' /tmp/w.json",
            "./invest week 2026-12-07 --rev /tmp/w.json",
            "./invest week 2026-12-07 --r /tmp/w.json",
            "./invest week 2026-12-07 -\\-review /tmp/w.json",
            "./invest week 2026-12-07 ''--rev''iew /tmp/w.json",
            "./invest week 2026-12-07 \"\"--rev''iew /tmp/w.json",
            "./invest week 2026-12-07 \"\"--r''eview=/tmp/w.json",
            "./invest --store /tmp/s week 2026-12-07 ''--rev''iew /tmp/w.json",
            "./invest week ''--rev''iew /tmp/w.json 2026-12-07",
            "./invest week -h",
            "./invest freeze /tmp/plan.json",
            "./invest record 2026-12-09 decision /tmp/d.json",
            "./invest brief 2026-12-09; id",
            "./invest draft /tmp/draft.json > /tmp/out.json",
        ):
            with self.subTest(denied=cmd):
                self.assertFalse(permitted(cmd))

    def test_unpacked_release_tarball_runs_rehearse_and_mnf_with_stdlib_only(self):
        from ops import mnf_release

        repo = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_repo = root / "repo"
            dist = root / "dist"
            unpacked = root / "unpacked"
            fake_repo.mkdir()
            for rel in mnf_release.FILES:
                src = repo / rel
                self.assertTrue(src.exists(), f"missing release entry: {rel}")
                dst = fake_repo / rel
                if src.is_dir():
                    for item in src.rglob("*"):
                        if item.is_file() and "__pycache__" not in item.parts:
                            out = dst / item.relative_to(src)
                            out.parent.mkdir(parents=True, exist_ok=True)
                            out.write_bytes(item.read_bytes())
                else:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_bytes(src.read_bytes())
            git_env = {**os.environ, "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "t@example.com",
                       "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "t@example.com"}
            subprocess.run(["git", "init", "-q"], cwd=fake_repo, env=git_env, check=True)
            subprocess.run(["git", "add", "."], cwd=fake_repo, env=git_env, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "fixture"], cwd=fake_repo, env=git_env, check=True)

            manifest = mnf_release.package(fake_repo, "HEAD", dist)
            archive = dist / manifest["archive"]
            self.assertTrue(archive.is_file())
            unpacked.mkdir()
            with tarfile.open(archive, "r:gz") as tar:
                tar.extractall(unpacked, filter="data")
            bundle = unpacked / "investment-os"

            # Execute rehearse stop-after + backup + resume AND mnf size inside isolated unpacked bundle
            clean_env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONNOUSERSITE": "1"}
            source_store = root / "src-store"
            restored_store = root / "restored-store"
            part = subprocess.run(
                ["/usr/bin/python3", "-B", "-m", "research.scenarios",
                 "--store", str(source_store), "rehearse", "--stop-after", "4",
                 "--backup-store", str(restored_store)],
                cwd=bundle, env=clean_env, capture_output=True, text=True, check=True,
            )
            first = json.loads(part.stdout)
            self.assertEqual(len(first["audit"]), 4)
            resumed = subprocess.run(
                ["/usr/bin/python3", "-B", "-m", "research.scenarios",
                 "--store", str(restored_store), "rehearse"],
                cwd=bundle, env=clean_env, capture_output=True, text=True, check=True,
            )
            final = json.loads(resumed.stdout)
            self.assertEqual(final["rehearsal_id"], first["rehearsal_id"])
            self.assertEqual(len(final["audit"]), 7)
            self.assertEqual(final["live_orders"], 0)

            risk_json = root / "risk.json"
            write(risk_json, {
                "trigger": "100", "cap": "104", "protect": "95", "target": "120",
                "stress_exit": "91", "cost_per_unit": "1", "risk_budget": "150",
                "max_position_value": "1200", "max_total_exposure": "3000", "existing_exposure": "1000",
            })
            sized = subprocess.run(
                ["/usr/bin/python3", "-B", "-m", "research.mnf", "size", str(risk_json)],
                cwd=bundle, env=clean_env, capture_output=True, text=True, check=True,
            )
            self.assertEqual(json.loads(sized.stdout)["quantity"], 10)

            # Confirm observer, gateway, notify, backup and prep import cleanly with stdlib only
            subprocess.run(
                ["/usr/bin/python3", "-B", "-c",
                 "import ops.mnf_observer, ops.mnf_gateway, ops.mnf_notify, ops.mnf_backup, research.mnf_prep"],
                cwd=bundle, env=clean_env, capture_output=True, text=True, check=True,
            )

    def test_kis_market_install_rejects_bad_arguments(self):
        repo = Path(__file__).resolve().parents[1]
        proc = subprocess.run(["/bin/bash", str(repo / "ops/kis_market_install.sh"), "--unknown"],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--operator-user", proc.stderr)
        empty = subprocess.run(["/bin/bash", str(repo / "ops/kis_market_install.sh"), "--operator-user", ""],
                               capture_output=True, text=True)
        self.assertEqual(empty.returncode, 2)
        self.assertIn("Invalid operator username", empty.stderr)


if __name__ == "__main__":
    unittest.main()
