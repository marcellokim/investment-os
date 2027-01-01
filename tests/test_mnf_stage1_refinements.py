"""Comprehensive regression tests for Stage-1 MNF refinements (P0 + P1 + P2, gaps G1-G15)."""

from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
from decimal import Decimal
import inspect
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
from zoneinfo import ZoneInfo

from runtime.broker import kis_market_service as market
from runtime.broker import kis_quote_check as quote
from runtime.ops import gateway as mnf_gateway
from runtime.ops import ingest as mnf_ingest
from runtime.hermes import mnf_mcp
from runtime.ops import observer as mnf_observer
from runtime.ops import release as mnf_release
from runtime.ops.delivery import DeliveryQueue
from runtime.core import mnf_cli as mnf_cli
from runtime.core import mnf_decisions
from runtime.core import mnf_operations as mnf
from runtime.ops import mnf_prep as prep
from runtime.core import mnf_review
from runtime.core import mnf_rules
from runtime.core import mnf_screen
from runtime.core import mnf_structure
from runtime.core import journal
from lab.scenarios.data import write
import test_mnf_operations as fixtures

KST = ZoneInfo("Asia/Seoul")


def _build_days(count: int, start: date = date(2025, 1, 2)) -> list[str]:
    days = []
    cur = start
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur.strftime("%Y%m%d"))
        cur += timedelta(days=1)
    return days


def _make_csv(days: list[str], ohlcv_rows: list[tuple[int | str, int | str, int | str, int | str, int]]) -> bytes:
    lines = []
    for day, (o, h, low, c, v) in zip(days, ohlcv_rows, strict=True):
        lines.append(f"{day},{o},{h},{low},{c},{v}\n")
    return "".join(lines).encode("ascii")


class Stage1RefinementP0Tests(unittest.TestCase):
    def test_periodic_intraday_slots_and_non_fallback_open_gap_and_prior_close_outcome(self):
        case = fixtures.MnfOperationsTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        root, day, prev, at = case.root, fixtures.MONDAY, "2025-03-07", fixtures.at

        # Prior day has holding 005930 with close <= 95 exit protection (link frozen on 2025-03-06)
        doc_prev = root / "hold-prev.md"
        doc_prev.write_text("# hold-prev-v1\n\n전일 보유 시나리오 · manual_required\n")
        with patch.object(journal, "now", return_value=at("2025-03-06", "17:00")):
            sc_prev = journal.freeze(root, "hold-prev", 1, doc_prev, at("2025-03-31", "15:30"))
        prior_plan = case.plan(prev, "2025-03-06")
        prior_plan["mode"] = "forward"
        prior_plan["evidence"] = fixtures.evidence("2025-03-06", "18:00")
        prior_plan["holdings"][0]["scenario"] = {"id": "hold-prev", "version": 1, "plan_sha256": sc_prev["plan_sha256"]}
        prior_plan["entry"] = None
        prior_plan["candidates"] = []
        prior_plan["no_entry_reason"] = "보유 관리 전용"
        with patch.object(mnf, "now", return_value=at(prev, "08:40")):
            mnf.freeze(root, prior_plan)
        with patch.object(mnf, "now", return_value=at(prev, "18:05")):
            prior_close = case.close(prev)
            prior_close["evidence"] = fixtures.evidence(prev, "15:45", finality="provisional")
            mnf.record(root, prev, "post_close", prior_close)

        # Monday plan adds open-basis holding + monitoring interval=30m + afternoon/overnight risk + 3m entry settle
        plan = case.plan(day, prev)
        plan["mode"] = "forward"
        plan["monitoring"] = {"interval_minutes": 30, "afternoon_risk_at": "14:30", "overnight_risk_at": "15:20"}
        plan["holdings"][0]["conditions"] = [
            {"basis": "open", "op": "le", "price": 94, "action": "exit", "reason": "시초가 이탈"},
            {"basis": "close", "op": "le", "price": 95, "action": "exit", "reason": "종가 이탈"},
        ]
        plan["entry"]["manual_required"] = False
        plan["entry"]["first_check_at"] = at(day, "09:00")
        plan["entry"]["opening_confirm_after_minutes"] = 3
        with patch.object(mnf, "now", return_value=at(day, "08:30")):
            mnf.freeze(root, plan)

        # Verify slot expansion covers 09:00..15:20 including afternoon_risk and overnight_risk
        calendar = {
            "source": "synthetic exchange calendar",
            "sessions": [{"date": day, "previous_close": at(prev, "15:30"),
                          "open": at(day, "09:00"), "close": at(day, "15:30")}],
        }
        session_row = {**calendar["sessions"][0], "source": calendar["source"], "venue": "KRX"}
        base_slots = {
            "pre_open": mnf.timestamp(at(day, "08:50")),
            "intraday": mnf.timestamp(at(day, "10:00")),
            "post_close": mnf.timestamp(at(day, "15:45")),
        }
        slots = mnf_observer._plan_slots(root, session_row, base_slots)
        slot_names = [s[0] for s in slots]
        self.assertIn("entry_check", slot_names)
        self.assertIn("intraday_0930", slot_names)
        self.assertIn("intraday_1100", slot_names)
        self.assertIn("afternoon_risk", slot_names)
        self.assertIn("overnight_risk", slot_names)

        # Index-only plan with monitoring interval does NOT emit periodic slots
        only_dir = root / "mnf" / "days" / "2025-03-11"
        only_dir.mkdir(parents=True)
        write(only_dir / "plan.json", {"plan": {"holdings": [], "entry": None, "monitoring": {"interval_minutes": 10}}})
        only_slots = mnf_observer._plan_slots(root, {**session_row, "date": "2025-03-11"}, base_slots)
        self.assertEqual([s[0] for s in only_slots], ["pre_open", "intraday", "post_close"])

        # Pre-open fetches confirmed daily close for 005930 (close=93 <= 95 -> breach surfaced!)
        days_21 = _build_days(21, date(2025, 2, 7))[:-1] + ["20250307"]
        kospi_csv = _make_csv(days_21, [(5200, 5210, 5190, 5200, 1000)] * 21).decode("ascii")
        # close 93 triggers <= 95 protection on 2025-03-07
        stock_csv = _make_csv(days_21, [(100, 102, 98, 100, 500)] * 20 + [(99, 100, 92, 93, 900)]).decode("ascii")
        queue = DeliveryQueue(root / "delivery.sqlite3")

        def fetch(q):
            if q["op"] == "index_daily":
                return {"status": "ok", "bars": [{"date": prev, "index_close": "5200.00", "turnover_provider_units": 100}]}
            if q["op"] == "recent_history":
                return {"status": "ok", "stock_csv": stock_csv, "kospi_csv": kospi_csv}
            if q["op"] == "index_snapshot":
                return {"status": "ok", "index_level": "5210.00", "change_pct": "0.19",
                        "advancing": 500, "declining": 300, "unchanged": 40, "turnover_provider_units": 50}
            if q["symbol"] == "005930":
                # Missing open_krw! Must NOT fall back to price_krw (last)
                return {"status": "ok", "price_krw": 96, "high_krw": 98, "low_krw": 92,
                        "volume": 5000, "turnover_krw": 480000000, "trading_state": "traded", "forced_exclusions": []}
            return {"status": "ok", "price_krw": 102, "open_krw": 101, "high_krw": 103, "low_krw": 100,
                    "volume": 8000, "turnover_krw": 810000000, "trading_state": "traded", "forced_exclusions": []}

        with patch.object(mnf, "now", return_value=at(day, "08:50")):
            res_pre = mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "08:50"), chat_id="222")
        self.assertEqual(res_pre[0]["status"], "final")
        with patch.object(mnf, "now", return_value=at(day, "08:51")):
            brief = mnf.briefing(root, day, at=at(day, "08:51"))
            self.assertTrue(any(e.get("kind") == "confirmed_close_protection_met" and e.get("alarm_class") == "structure"
                                for e in brief["changes"]["exceptions"]))
        # Prior day outcome now contains confirmed_close_checks + confirmed_close_protection
        with patch.object(mnf, "now", return_value=at(day, "08:51")):
            prior_view = mnf.day_view(root, prev, at=at(day, "08:51"), reveal=True)
            self.assertEqual(prior_view["confirmed_close_protection"][0]["status"], "condition_met")
            self.assertEqual(prior_view["confirmed_close_protection"][0]["planned_response"], "exit")

        # 09:00 open_gap: 005930 lacks open_krw -> stays basis="open", state="missing" (NO silent last fallback!)
        # AND 000660 is still inside 3m settle window -> status="not_due", reason="opening_settle_window"
        with patch.object(mnf, "now", return_value=at(day, "09:00")):
            mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "09:00"), chat_id="222")
        with patch.object(mnf, "now", return_value=at(day, "09:01")):
            v09 = mnf.day_view(root, day, at=at(day, "09:01"))
        self.assertEqual(v09["intraday"][-1]["record"]["value"]["checkpoint"], "open_gap")
        chk_005930 = v09["intraday"][-1]["record"]["value"]["checks"]["005930"]
        self.assertEqual((chk_005930["basis"], chk_005930["state"]), ("open", "missing"))
        self.assertEqual(v09["entry"]["reason"], "opening_settle_window")
        chk_000660 = v09["intraday"][-1]["record"]["value"]["checks"]["000660"]
        self.assertEqual(chk_000660["close_position_in_range"], "0.6667")

        # 09:30 periodic slot executes cleanly after settle window, entry evaluates, and queue notice doesn't KeyError
        with patch.object(mnf, "now", return_value=at(day, "09:30")):
            mnf_observer.tick(root, calendar, fetch, clock=lambda: at(day, "09:30"), chat_id="222")
        with patch.object(mnf, "now", return_value=at(day, "09:31")):
            v0930 = mnf.day_view(root, day, at=at(day, "09:31"))
            self.assertEqual(v0930["entry"]["status"], "condition_met")
            obs_status = mnf_gateway.observation_status(root, day, at(day, "09:31"))
            self.assertIn("intraday_0930", obs_status)
        self.assertIsNotNone(queue.claim("222"))

    def test_evening_provisional_gate_respects_1530_kst(self):
        with TemporaryDirectory() as tmp:
            state = Path(tmp)
            # 14:00 KST on Monday 2026-12-14 -> allow_today=True MUST be rejected!
            ts_1400 = datetime(2026, 12, 14, 14, 0, tzinfo=KST).timestamp()
            svc = market.MarketService("k", "s", state, lambda: ts_1400)
            with patch.object(quote, "_request_json") as api:
                with self.assertRaisesRegex(quote.ProbeError, "15:30 KST"):
                    svc.dispatch({"op": "index_daily", "code": "0001", "through": "2026-12-14", "allow_today": True})
                with self.assertRaisesRegex(quote.ProbeError, "15:30 KST"):
                    svc.dispatch({"op": "recent_history", "symbol": "005930", "through": "2026-12-14", "allow_today": True})
                api.assert_not_called()

            # 16:00 KST on Monday 2026-12-14 -> allow_today=True permitted & marks provisional_same_day
            ts_1600 = datetime(2026, 12, 14, 16, 0, tzinfo=KST).timestamp()
            svc_eve = market.MarketService("k", "s", state, lambda: ts_1600)
            reply = {"rt_cd": "0", "output2": [
                {"stck_bsop_date": "20261214", "bstp_nmix_prpr": "5131.24", "acml_tr_pbmn": "12000"}
            ]}
            with patch.object(quote, "_request_json", side_effect=[
                {"access_token": "tok", "expires_in": 86400}, reply,
            ]):
                out = svc_eve.dispatch({"op": "index_daily", "code": "0001", "through": "2026-12-14", "allow_today": True})
            self.assertEqual(out["finality"], "provisional_same_day")

            # market_survey(prep_pass="evening_provisional") passes allow_today=True and warns
            seen_queries = []

            def survey_fetch(q):
                seen_queries.append(q)
                if q["op"] == "index_daily":
                    return {"status": "ok", "bars": [
                        {"date": "2026-12-11", "index_close": "5064.32", "turnover_provider_units": 15000},
                        {"date": "2026-12-14", "index_close": "5131.24", "turnover_provider_units": 12000},
                    ]}
                return {"status": "error", "error": "closed"}

            eve_survey = prep.market_survey(
                survey_fetch, through_date="2026-12-14", sectors=("0013",),
                include_intraday=False, prep_pass="evening_provisional",
                clock=lambda: "2026-12-14T16:10:00+09:00",
            )
            self.assertEqual(eve_survey["prep_pass"], "evening_provisional")
            self.assertEqual(eve_survey["finality"], "provisional_evening_draft")
            self.assertIn("evening_provisional_requires_pre_open_confirmation", eve_survey["warnings"])
            self.assertTrue(all(q.get("allow_today") is True for q in seen_queries if q["op"] == "index_daily"))

    def test_build_plan_draft_cash_only_permission_gates_and_decimal_invariants(self):
        day, prev, at = fixtures.MONDAY, "2025-03-07", fixtures.at
        sess = {
            "date": day, "venue": "KRX", "source": "synthetic",
            "previous_close": at(prev, "15:30"), "open": at(day, "09:00"), "close": at(day, "15:30"),
        }
        cand = {
            "symbol": "005380", "group": "운송장비", "reason": "주도주", "next_check": "09:05",
            "liquidity": "충분", "structure": "돌파", "location": "상단", "flow": "양호", "event_risk": "없음",
        }
        ent = {
            "hypothesis": "지속", "invalidation": "이탈", "manual_required": False,
            "first_check_at": at(day, "09:05"), "expires_at": at(day, "11:00"),
            "branches": {"expected": "진입", "stronger": "보류", "different": "취소"},
            "technique": {"family": "breakout", "reference_zone": "prior_high", "trigger_type": "close_hold", "management": "trailing"},
            "opening_confirm_after_minutes": 4,
        }
        risk = {
            "trigger": "100000", "cap": "103000", "protect": "95000", "target": "120000",
            "stress_exit": "93000", "cost_per_unit": "300", "risk_budget": "100000",
            "max_position_value": "2000000", "max_total_exposure": "5000000",
        }

        # 1. entry: null (cash/hold-only) draft succeeds and freezes cleanly
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cash_draft = prep.draft_plan_from_spec(
                {
                    "session_info": sess,
                    "market": {"permission": "denied", "groups": [], "context": "약세장 현금 유지"},
                    "sectors": "전 업종 약세",
                    "candidate": None,
                    "no_entry_reason": "시장 D등급 신규 진입 전면 차단",
                    "monitoring": {"interval_minutes": 15, "afternoon_risk_at": "14:30", "overnight_risk_at": "15:20"},
                    "evidence": fixtures.evidence(prev, "18:00"),
                },
                clock=lambda: at(day, "08:30"),
            )
            self.assertEqual(cash_draft["execution_mode"], "cash_or_holdings_only")
            self.assertIsNone(cash_draft["plan"]["entry"])
            with patch.object(mnf, "now", return_value=at(day, "08:30")):
                frozen_cash = mnf.freeze(root, cash_draft["plan"])
            self.assertIsNone(frozen_cash["plan"]["entry"])
            self.assertFalse(frozen_cash["order_authorized"])

        # 2. Denied / unknown / selective group mismatch rejected for active drafts
        for bad_market in (
            {"permission": "denied", "groups": [], "context": "하락장"},
            {"permission": "unknown", "groups": [], "context": "미확인"},
            {"permission": "selective", "groups": ["반도체"], "context": "운송장비 제외"},
        ):
            with self.assertRaises(ValueError):
                prep.build_plan_draft(
                    session_info=sess, market=bad_market, sectors="운송장비",
                    candidate=cand, entry_params=ent, risk_spec=risk,
                    clock=lambda: at(day, "08:30"),
                )

        # 3. confirmation price must satisfy protect < confirmation.price <= cap
        with self.assertRaisesRegex(ValueError, "protect < confirmation.price <= cap"):
            prep.build_plan_draft(
                session_info=sess,
                market={"permission": "selective", "groups": ["운송장비"], "context": "선별"},
                sectors="운송장비", candidate=cand,
                entry_params={**ent, "confirmation": {"basis": "last", "op": "ge", "price": 94000}},
                risk_spec=risk, clock=lambda: at(day, "08:30"),
            )

        # 4. Decimal equality precision: 0.1 + 0.2 == 0.30 check without float drift in _condition_result
        self.assertEqual(mnf._dec("100.1") + mnf._dec("0.2"), Decimal("100.3"))

    def test_portfolio_risk_ratchet_blocking_and_exit_priority(self):
        # 1. size_long_plan caps by max_portfolio_open_risk, group exposure, ADV participation, and multiplier
        sized = mnf_rules.size_long_plan({
            "trigger": "100", "cap": "105", "protect": "95", "target": "130", "stress_exit": "90",
            "cost_per_unit": "0", "risk_budget": "1000", "max_position_value": "50000", "max_total_exposure": "100000",
            "existing_open_risk": "850", "max_portfolio_open_risk": "1000",  # remaining 150 / 15 = 10
            "existing_group_exposure": "1000", "max_group_exposure": "1800",  # remaining 800 / 105 = 7
            "avg_daily_turnover_krw": "10000", "max_adv_participation_pct": "5.00",  # 500 / 105 = 4 (binding!)
            "structural_risk_multiplier": "0.5",
        })
        self.assertEqual(sized["quantity"], 4)
        self.assertEqual(sized["binding_limits"], ["max_adv_participation"])
        self.assertEqual(sized["effective_risk_budget"], "500")
        self.assertEqual(sized["adv_participation_pct"], "4.20")

        # 2. portfolio_risk_summary circuit breaker & structural constraints
        summary = mnf_rules.portfolio_risk_summary(
            [{"symbol": "005930", "group": "반도체", "initial_r_krw": "300000", "exposure_krw": "3000000"}],
            proposed_entry={"symbol": "000660", "group": "반도체", "initial_r_krw": "250000", "exposure_krw": "2500000"},
            policy={"max_portfolio_open_risk_krw": "500000", "max_group_exposure_krw": "5000000", "daily_loss_limit_krw": "200000"},
            daily_loss_krw="250000",
            consecutive_losses=3,
        )
        self.assertTrue(summary["circuit_breaker"]["stop_today"])
        self.assertTrue(summary["circuit_breaker"]["new_entry_blocked"])
        self.assertEqual(summary["circuit_breaker"]["alarm_class"], "account")
        self.assertIn("max_portfolio_open_risk_exceeded", summary["limit_breaches"])
        self.assertIn("group_exposure_exceeded:반도체", summary["limit_breaches"])
        self.assertFalse(summary["order_authorized"])

        # 3. freeze() blocks loosening held protection even across a NEW scenario version unless new_structural_support exists
        case = fixtures.MnfOperationsTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        p1 = case.plan(fixtures.MONDAY, "2025-03-07")
        p1["mode"] = "forward"
        with patch.object(mnf, "now", return_value=fixtures.at("2025-03-07", "18:05")):
            mnf.freeze(case.root, p1)
        doc2 = case.root / "holding2.md"
        doc2.write_text("# holding-v2\n\n재평가 · manual_required\n")
        with patch.object(journal, "now", return_value=fixtures.at("2025-03-07", "16:46")):
            r2 = journal.freeze(case.root, "holding", 2, doc2, fixtures.at("2025-03-31", "15:30"))
        p2_bad = case.plan(fixtures.TUESDAY, fixtures.MONDAY)
        p2_bad["mode"] = "forward"
        p2_bad["evidence"] = fixtures.evidence(fixtures.MONDAY, "18:00")
        p2_bad["holdings"][0]["scenario"] = {"id": "holding", "version": 2, "plan_sha256": r2["plan_sha256"]}
        p2_bad["holdings"][0]["conditions"][1]["price"] = 90  # loosened from 95 -> MUST block!
        with patch.object(mnf, "now", return_value=fixtures.at(fixtures.TUESDAY, "08:30")):
            with self.assertRaisesRegex(ValueError, "cannot loosen held protection"):
                mnf.freeze(case.root, p2_bad)
            # With explicit new_structural_support, adjustment succeeds
            p2_bad["holdings"][0]["new_structural_support"] = "신규 일봉 저점 90 지지 형성 확인"
            frozen_p2 = mnf.freeze(case.root, p2_bad)
            self.assertEqual(frozen_p2["plan"]["holdings"][0]["conditions"][1]["price"], 90)

        # 4. classify_exit_priority respects strict 1..5 hierarchy
        prio = mnf_rules.classify_exit_priority({
            "market_damaged": True, "sector_damaged": True, "target_reached": True,
        })
        self.assertEqual((prio["priority"], prio["category"]), (2, "multi_layer_damage"))


class Stage1RefinementP1P2Tests(unittest.TestCase):
    def test_115d_window_kosdaq_survey_separation_and_kospi_cache(self):
        # 115-day recent window
        start, end = quote.recent_window("2026-12-14", today=date(2026, 12, 15))
        self.assertEqual((end - start).days, 115)

        # MarketService deduplicates KOSPI fetch across 2+ recent_history calls
        days_90 = []
        cur_d = start
        while cur_d <= end:
            if cur_d.weekday() < 5:
                days_90.append(cur_d.strftime("%Y%m%d"))
            cur_d += timedelta(days=1)
        stock_a = {"rt_cd": "0", "output1": {"stck_shrn_iscd": "005930"}, "output2": [
            {"stck_bsop_date": d, "stck_oprc": "100", "stck_hgpr": "102", "stck_lwpr": "99",
             "stck_clpr": "101", "acml_vol": "1000", "acml_tr_pbmn": "101000000"} for d in reversed(days_90)
        ]}
        stock_b = {"rt_cd": "0", "output1": {"stck_shrn_iscd": "000660"}, "output2": [
            {"stck_bsop_date": d, "stck_oprc": "200", "stck_hgpr": "204", "stck_lwpr": "198",
             "stck_clpr": "202", "acml_vol": "1000", "acml_tr_pbmn": "202000000"} for d in reversed(days_90)
        ]}
        idx_resp = {"rt_cd": "0", "output1": {"bstp_cls_code": "0001"}, "output2": [
            {"stck_bsop_date": d, "bstp_nmix_oprc": "5000", "bstp_nmix_hgpr": "5050",
             "bstp_nmix_lwpr": "4950", "bstp_nmix_prpr": "5020", "acml_vol": "5000"} for d in reversed(days_90)
        ]}
        with TemporaryDirectory() as tmp, patch.object(
            quote, "_request_json",
            side_effect=[{"access_token": "tok", "expires_in": 86400}, stock_a, idx_resp, stock_b],
        ) as api:
            ts = datetime(2026, 12, 15, 10, 0, tzinfo=KST).timestamp()
            svc = market.MarketService("k", "s", Path(tmp), lambda: ts)
            r1 = svc.dispatch({"op": "recent_history", "symbol": "005930", "through": "2026-12-14"})
            r2 = svc.dispatch({"op": "recent_history", "symbol": "000660", "through": "2026-12-14"})
        # Only 1 token + 1 stock_a + 1 kospi + 1 stock_b = 4 HTTP calls (NO duplicate KOSPI fetch!)
        self.assertEqual(api.call_count, 4)
        self.assertIn("20261214", r1["turnover_by_day"])
        self.assertEqual(len(r2["stock_csv"].splitlines()), len(days_90))

        # market_survey includes KOSDAQ sectors and separates sectors_confirmed_ranked from intraday
        self.assertIn("1024", prep.ALL_DEFAULT_SECTORS)
        self.assertEqual(prep.SECTOR_NAMES["1024"], "코스닥 제약")

        def fetch_sep(q):
            op, code = q["op"], q["code"]
            if op == "index_daily":
                # 0015 confirmed strong (+20%), 1024 confirmed moderate (+5%)
                closes = {"0001": ("100", "100"), "1001": ("100", "100"), "0503": ("20", "20"),
                          "0015": ("100", "120"), "1024": ("100", "105")}[code]
                return {"status": "ok", "bars": [
                    {"date": "2026-12-11", "index_close": closes[0], "turnover_provider_units": 1000},
                    {"date": "2026-12-14", "index_close": closes[1], "turnover_provider_units": 1000},
                ]}
            # Intraday: 1024 strong (+3%), 0015 weak (-1%)
            chg = {"0001": "0.00", "1001": "0.00", "1024": "3.00", "0015": "-1.00"}[code]
            return {"status": "ok", "index_level": "100", "change_pct": chg,
                    "advancing": 10, "declining": 10, "unchanged": 1, "turnover_provider_units": 100}

        res = prep.market_survey(
            fetch_sep, through_date="2026-12-14", sectors=("0015", "1024"),
            include_intraday=True, thresholds={"vkospi_elevated": "18"},
            clock=lambda: "2026-12-15T10:00:00+09:00",
        )
        self.assertEqual([r["code"] for r in res["sectors_confirmed_ranked"]], ["0015", "1024"])
        self.assertEqual([r["code"] for r in res["sectors_intraday_ranked"]], ["1024", "0015"])
        self.assertIn("vkospi_elevated_ge_30", res["warnings"])
        self.assertEqual(res["warning_thresholds_used"]["vkospi_elevated"], "18")

    def test_daily_structure_zero_lookahead_pivots_smas_compression_exhaustion(self):
        days = _build_days(70, date(2026, 8, 1))
        # Build rising trend producing bullish 5>20>60 alignment and higher swing highs/lows, plus future bar mutability check
        rows = []
        for idx in range(70):
            base = 1000 + idx * 10
            # inject alternating clean swings so right-2 pivots exist cleanly before index 64
            swing = {10: 60, 15: -40, 25: 90, 32: -30, 45: 130, 52: -10}.get(idx, 0)
            c = base + swing
            o = c - 5
            h = c + 10
            low = c - 15
            v = 1000 if idx < 65 else 200  # tight compression at end
            rows.append((o, h, low, c, v))
        # Last bar tight range compression (lower ATR5 vs ATR20 + higher lows)
        rows[68] = (1700, 1705, 1698, 1703, 500)
        rows[69] = (1702, 1706, 1700, 1705, 450)
        csv_a = _make_csv(days, rows)

        # Mutate bar 69 drastically; analyzing at end=67 MUST produce identical bytes!
        rows_mut = list(rows)
        rows_mut[68] = (500, 9999, 100, 9999, 999999)
        rows_mut[69] = (9999, 9999, 50, 100, 999999)
        csv_b = _make_csv(days, rows_mut)

        at_67_a = mnf_structure.analyze_daily_structure(csv_a, 67)
        at_67_b = mnf_structure.analyze_daily_structure(csv_b, 67)
        self.assertEqual(at_67_a, at_67_b)
        self.assertEqual(at_67_a["pivot_structure"], "HH_HL")
        self.assertEqual(at_67_a["sma_alignment"], "bullish_aligned")
        self.assertEqual(at_67_a["sma_20_slope"], "rising")
        self.assertEqual(at_67_a["sma_60_slope"], "rising")

        # Verify provider_acml_tr_pbmn turnover basis and upper exhaustion warning (#10/#14)
        rows_exh = list(rows)
        rows_exh[69] = (1820, 1850, 1700, 1720, 5000)  # huge vol near high, weak close pos = 20/150 = 0.1333
        csv_exh = _make_csv(days, rows_exh)
        turn = {d: 5000000000 for d in days}
        idx_csv = _make_csv(days, [(5000, 5020, 4980, 5000, 1000)] * 70)
        metrics = mnf_screen.candidate_metrics(
            csv_exh, idx_csv, 69, turnover_by_day=turn, include_structure=True,
        )
        self.assertEqual(metrics["turnover_basis"], "provider_acml_tr_pbmn")
        self.assertEqual(metrics["avg_turnover_krw_20d"], "5000000000.0000")
        self.assertTrue(metrics["structure"]["upper_exhaustion_warning"])
        self.assertEqual(metrics["structure"]["close_quality"], "weak_close")

        # Legacy candidate_metrics(..., extended=False) stays bit-for-bit free of v2 keys
        legacy = mnf_screen.candidate_metrics(csv_exh[:], idx_csv, 69, extended=False)
        self.assertNotIn("structure", legacy)
        self.assertNotIn("turnover_basis", legacy)

    def test_asking_price_orderbook_and_ingest_pipeline_isolation(self):
        # 1. KIS FHKST01010200 asking_price parsing + mismatch rejection
        ob_reply = {
            "rt_cd": "0",
            "output1": {
                "askp1": "50100", "askp_rsqn1": "100", "askp2": "50200", "askp_rsqn2": "200",
                "askp3": "50300", "askp_rsqn3": "100", "askp4": "50400", "askp_rsqn4": "100",
                "askp5": "50500", "askp_rsqn5": "100",
                "bidp1": "50000", "bidp_rsqn1": "150", "bidp2": "49950", "bidp_rsqn2": "200",
                "bidp3": "49900", "bidp_rsqn3": "100", "bidp4": "49850", "bidp_rsqn4": "100",
                "bidp5": "49800", "bidp_rsqn5": "100",
                "total_askp_rsqn": "5000", "total_bidp_rsqn": "6000",
            },
            "output2": {"stck_shrn_iscd": "005930", "stck_prpr": "50000", "antc_cnpr": "50000", "antc_vol": "1200", "vi_cls_code": "N"},
        }
        with patch.object(quote, "_request_json", return_value=ob_reply):
            ob = quote._asking_price("005930", {})
        self.assertEqual((ob["spread_krw"], ob["spread_bps"]), (100, "19.98"))
        self.assertEqual(ob["finality"], "unverified_snapshot")
        self.assertEqual(mnf_mcp.orderbook_tool("005930", fetch=lambda _: ob)["order_authorized"], False)

        # 2. KIS master x KRX sector ranking + OpenDART correction exception -> observer pre_open ingest
        master_rows = {
            "005930": {"symbol": "005930", "name": "삼성전자", "industry_code": "0013"},
            "000660": {"symbol": "000660", "name": "SK하이닉스", "industry_code": "0013"},
            "005380": {"symbol": "005380", "name": "현대차", "industry_code": "0015"},
        }
        krx_rows = [
            {"ISU_SRT_CD": "005930", "ACC_TRDVAL": "500000", "CMPPREVDD_PRC": "1000", "TDD_CLSPRC": "50000", "FLUC_RT": "2.04"},
            {"ISU_SRT_CD": "000660", "ACC_TRDVAL": "800000", "CMPPREVDD_PRC": "3000", "TDD_CLSPRC": "180000", "FLUC_RT": "1.69"},
            {"ISU_SRT_CD": "005380", "ACC_TRDVAL": "300000", "CMPPREVDD_PRC": "-1000", "TDD_CLSPRC": "220000", "FLUC_RT": "-0.45"},
        ]
        ranked = mnf_ingest.rank_krx_sectors_and_leaders(
            master_rows, krx_rows, {"0013": "전기·전자", "0015": "운송장비·부품"},
        )
        self.assertEqual(ranked["top_sectors_by_turnover"][0]["industry_code"], "0013")
        self.assertEqual([x["symbol"] for x in ranked["top_sectors_by_turnover"][0]["leaders"]], ["000660", "005930"])

        dart_excs = mnf_ingest.collect_dart_exceptions(
            ["000660"], date(2025, 3, 6), date(2025, 3, 7),
            corp_map={"000660": "00164779"},
            fetch_filings=lambda c, s, e: {"filings": [{
                "receipt": "20250307000123", "filed_date": "2025-03-07",
                "title": "[기재정정]단일판매ㆍ공급계약체결", "url": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20250307000123",
            }]},
            fetched_at="2025-03-10T08:05:00+09:00",
        )
        self.assertEqual((dart_excs[0]["kind"], dart_excs[0]["material"], dart_excs[0]["alarm_class"]),
                         ("correction", None, "structure"))

        # Verify systemd AF_UNIX invariant stays intact on mnf-observer.service
        repo = Path(__file__).resolve().parents[1]
        obs_unit = (repo / "runtime/hermes/systemd/mnf-observer.service").read_text(encoding="utf-8")
        ingest_unit = (repo / "runtime/hermes/systemd/mnf-ingest.service").read_text(encoding="utf-8")
        self.assertIn("RestrictAddressFamilies=AF_UNIX", obs_unit)
        self.assertIn("AF_INET", ingest_unit)
        for mod in ("runtime/ops/inputs.py", "runtime/ops/ingest.py", "runtime/core/mnf_structure.py", "runtime/core/mnf_review.py"):
            self.assertTrue((Path(__file__).resolve().parents[1] / mod).is_file())

        # Feed ingest.json into observer pre_open cleanly
        case = fixtures.MnfOperationsTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        day, prev, at = fixtures.MONDAY, "2025-03-07", fixtures.at
        snap = mnf_ingest.build_ingest_snapshot(
            day, dart_exceptions=dart_excs, fetched_at=at(day, "08:10"),
        )
        mnf_ingest.save_ingest_snapshot(case.root, day, snap)
        plan = case.plan(day, prev)
        plan["mode"] = "forward"
        with patch.object(mnf, "now", return_value=at(day, "08:30")):
            mnf.freeze(case.root, plan)
        cal = {"source": "cal", "sessions": [{"date": day, "previous_close": at(prev, "15:30"),
                                              "open": at(day, "09:00"), "close": at(day, "15:30")}]}
        with patch.object(mnf, "now", return_value=at(day, "08:50")):
            mnf_observer.tick(
                case.root, cal,
                lambda q: ({"status": "ok", "bars": [{"date": prev, "index_close": "5200", "turnover_provider_units": 100}]}
                           if q["op"] == "index_daily" else {"status": "error"}),
                clock=lambda: at(day, "08:50"),
            )
            brief = mnf.briefing(case.root, day, at=at(day, "08:50"))
        self.assertTrue(any(e["kind"] == "correction" and e["scope"] == "000660"
                            for e in brief["changes"]["exceptions"]))

    def test_dual_blind_week_review_gateway_prep_and_lifecycle_decisions(self):
        case = fixtures.MnfOperationsTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        day1, day2, at = fixtures.MONDAY, fixtures.TUESDAY, fixtures.at

        # Setup Monday & Tuesday with lifecycle holding, technique tag, survival violation, and clustered E2 error
        p1 = case.plan(day1, "2025-03-07")
        p1["mode"] = "forward"
        p1["market"] = {"permission": "selective", "grade": "B", "context": "선별", "groups": ["반도체"]}
        p1["holdings"][0].update({
            "group": "반도체",
            "entry_date": "2025-03-05",
            "initial_r_krw": "120000",
            "state": "watch",
            "reaction_deadline": day2,
        })
        p1["entry"]["technique"] = {
            "family": "breakout", "reference_zone": "prior_high", "trigger_type": "close_hold", "management": "trailing",
        }
        with patch.object(mnf, "now", return_value=at("2025-03-07", "18:05")):
            mnf.freeze(case.root, p1)
        with patch.object(mnf, "now", return_value=at(day1, "18:05")):
            c1 = case.close(day1)
            c1["held_decisions"]["005930"]["decision"] = "manual_required"
            c1["actions"] = [
                {"symbol": "000660", "reported_action": "손절 지연", "reason": "이탈 미실행",
                 "adherence": "deviation", "error_codes": ["L1", "E2"]},
            ]
            mnf.record(case.root, day1, "post_close", c1)
            mnf.record(case.root, day1, "outcome", {
                "evidence": fixtures.evidence(day1, "18:01"),
                "summary": "1일차 결과",
                "trades": [{"r_multiple": "-1.5", "adherence": "deviation", "technique_family": "breakout", "market_grade": "B"}],
            })

        p2 = case.plan(day2, day1)
        p2["mode"] = "forward"
        p2["market"] = {"permission": "selective", "grade": "B", "context": "선별", "groups": ["반도체"]}
        p2["evidence"] = fixtures.evidence(day1, "18:10")
        p2["holdings"][0].update({
            "group": "반도체",
            "entry_date": "2025-03-05",
            "initial_r_krw": "120000",
            "state": "watch",
            "reaction_deadline": day2,
        })
        p2["entry"]["technique"] = p1["entry"]["technique"]
        with patch.object(mnf, "now", return_value=at(day2, "08:30")):
            mnf.freeze(case.root, p2)
        with patch.object(mnf, "now", return_value=at(day2, "18:05")):
            c2 = case.close(day2)
            c2["actions"] = [
                {"symbol": "000660", "reported_action": "추격 진입", "reason": "상한 초과",
                 "adherence": "deviation", "error_codes": ["E2"]},
                {"symbol": "000660", "reported_action": "규칙 준수 청산", "reason": "계획 실행",
                 "adherence": "followed", "error_codes": []},
            ]
            mnf.record(case.root, day2, "post_close", c2)
            mnf.record(case.root, day2, "outcome", {
                "evidence": fixtures.evidence(day2, "18:01"),
                "summary": "2일차 결과",
                "trades": [
                    {"r_multiple": "-0.5", "adherence": "deviation", "technique_family": "breakout", "market_grade": "B"},
                    {"r_multiple": "3.0", "adherence": "followed", "technique_family": "breakout", "market_grade": "B"},
                ],
            })

        # 1. Lifecycle holding exposes review_holding_reduce + review_trailing_tighten decision options
        with patch.object(mnf, "now", return_value=at(day2, "18:10")):
            dv1 = mnf.day_view(case.root, day1, at=at(day1, "18:10"))
            dv2 = mnf.day_view(case.root, day2, at=at(day2, "18:10"))
            holding_reqs = [r for r in dv1["decision_requests"] if r["scope"] == "holding"]
            opt_ids = {o["id"] for o in holding_reqs[0]["options"]}
            self.assertIn("review_holding_reduce", opt_ids)
            self.assertIn("review_trailing_tighten", opt_ids)
            self.assertNotIn("time_stop_due", str(dv1["close_protection"]))
            self.assertTrue(dv2["close_protection"][0]["time_stop_due"])

        # 2. Outcome-blind analysis hides 2x2 matrix & R expectancy, surfaces Severity 4 & Z06 without symbol/cost leak!
        with patch.object(mnf, "now", return_value=at("2025-03-16", "19:00")):
            blind = mnf_review.analyze_week(case.root, day1, at=at("2025-03-16", "19:00"), reveal_outcomes=False)
            self.assertTrue(blind["two_by_two"]["blind"])
            self.assertIsNone(blind["expectancy_by_technique_grade"])
            self.assertTrue(blind["process_score_capped_by_survival"])
            self.assertEqual(blind["survival_violations"][0]["error_codes"], ["L1"])
            self.assertTrue(blind["freeze_window"]["active"])
            self.assertGreaterEqual(len(blind["proposed_conditional_prohibitions"]), 1)
            z06_text = json.dumps(blind["portfolio_risk_blind_z06"], ensure_ascii=False)
            self.assertNotIn("005930", z06_text)
            self.assertNotIn("95", z06_text)
            self.assertEqual(blind["portfolio_risk_blind_z06"][0]["slot"], "POS-01")
            self.assertTrue(blind["portfolio_risk_blind_z06"][0]["time_stop_due"])

            # Revealed analysis populates 2x2, technique expectancy, and MDD recovery
            revealed = mnf_review.analyze_week(case.root, day1, at=at("2025-03-16", "19:00"), reveal_outcomes=True)
            self.assertEqual(revealed["two_by_two"]["matrix"]["followed_positive"], 1)
            self.assertEqual(revealed["two_by_two"]["matrix"]["deviation_nonpositive"], 2)
            self.assertEqual(revealed["drawdown_metrics"]["max_drawdown_r"], "2.00")
            self.assertEqual(revealed["drawdown_metrics"]["peak_recovery_trades"], 2)
            self.assertEqual(revealed["drawdown_metrics"]["cumulative_r"], "1.00")
            self.assertFalse(revealed["drawdown_metrics"]["unrecovered"])
            self.assertEqual(revealed["expectancy_by_technique_grade"]["breakout|B"]["trades"], 3)

        # 3. Non-blocking gateway "prep" view reads saved artifacts locally with zero KIS calls
        prep.save_prep_artifact(case.root, day1, "survey", {
            "status": "ok", "prep_pass": "confirmed", "finality": "confirmed",
            "sectors_confirmed_ranked": [{"code": "0013"}], "sectors_intraday_ranked": [],
            "warnings": [], "order_authorized": False,
        })
        runtime = mnf_gateway.Runtime(case.root, {"user_id": "111", "chat_id": "222"})
        prep_view = runtime.dispatch({"op": "prep", "user_id": "111", "chat_id": "222", "day": day1})
        self.assertEqual(prep_view["available_artifacts"], ["survey"])
        self.assertEqual(prep_view["artifacts"]["survey"]["top_confirmed_sectors"], ["0013"])
        self.assertFalse(prep_view["order_authorized"])

        # 4. Watch holding add-on must be blocked in freeze()
        p_watch = case.plan("2025-03-12", day2)
        p_watch["holdings"][0]["state"] = "watch"
        p_watch["holdings"][0]["add_on_requested"] = True
        with self.assertRaisesRegex(ValueError, "cannot add to a holding in watch state"):
            mnf.freeze(case.root, p_watch)

        # 5. agy-ops settings allows review / portfolio-risk and keeps denying mutations
        repo = Path(__file__).resolve().parents[1]
        settings = json.loads((repo / "operate/agy-ops.settings.json").read_text(encoding="utf-8"))
        allow_re = [re.compile(x[len("command(regex:"):-1]) for x in settings["permissions"]["allow"] if x.startswith("command(regex:")]
        deny_re = [re.compile(x[len("command(regex:"):-1]) for x in settings["permissions"]["deny"] if x.startswith("command(regex:")]
        for cmd, expected in (
            ("./invest review 2026-12-07", True),
            ("./invest portfolio-risk /tmp/p.json", True),
            ("./invest review 2026-12-07; id", False),
            ("./invest week 2026-12-07 --review /tmp/r.json", False),
        ):
            allowed = (not any(p.search(cmd) for p in deny_re)) and any(p.search(cmd) for p in allow_re)
            self.assertEqual(allowed, expected)

    def test_hardening_stop_today_alarm_ingest_cli_mcp_cash_and_release_bundle(self):
        repo = Path(__file__).resolve().parents[1]
        case = fixtures.MnfOperationsTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        day, prev, at = fixtures.MONDAY, "2025-03-07", fixtures.at

        # 1. stop_today: True without permission change still emits [계좌경보] in enqueue_notices
        p = case.plan(day, prev)
        p["mode"] = "forward"
        p["entry"]["manual_required"] = False
        with patch.object(mnf, "now", return_value=at(day, "08:30")):
            mnf.freeze(case.root, p)
        with patch.object(mnf, "now", return_value=at(day, "08:40")):
            mnf.record(case.root, day, "pre_open", case.pre(day, confirm=True))
        with patch.object(mnf, "now", return_value=at(day, "09:10")):
            intra = case.intra(day, "09:10", price=101)
            intra["stop_today"] = True
            intra["evidence"]["fresh_until"] = at(day, "09:20")
            mnf.record(case.root, day, "intraday", intra)
        q = DeliveryQueue(case.root / "delivery.sqlite3")
        with patch.object(mnf, "now", return_value=at(day, "09:11")), \
             patch.object(mnf_gateway, "now", return_value=at(day, "09:11")):
            mnf_observer.enqueue_notices(q, case.root, "222", day, [], at(day, "09:11"), mnf.timestamp(at(day, "15:30")))
        msg = q.claim("222")
        self.assertIsNotNone(msg)
        self.assertIn("[계좌경보]", msg["text"])
        self.assertIn("보유 005930", msg["text"])

        # 2. runtime.ops.ingest calendar CLI handles skipped days and enrolled sessions offline cleanly
        cal_path = case.root / "cal.json"
        write(cal_path, {"sessions": [{"date": day, "previous_close": at(prev, "15:30"),
                                       "open": at(day, "09:00"), "close": at(day, "15:30")}]})
        with redirect_stdout(StringIO()) as out_skip, patch.object(mnf_ingest, "now", return_value=at("2025-03-09", "08:05")):
            rc_skip = mnf_ingest.main(["--store", str(case.root), "--calendar", str(cal_path), "--fx"])
        self.assertEqual(rc_skip, 0)
        self.assertEqual(json.loads(out_skip.getvalue())["status"], "skipped_not_enrolled")

        with redirect_stdout(StringIO()) as out_ok, patch.object(mnf_ingest, "now", return_value=at(day, "08:05")):
            rc_ok = mnf_ingest.main(["--store", str(case.root), "--calendar", str(cal_path), "--fx"])
        self.assertEqual(rc_ok, 0)
        self.assertEqual(json.loads(out_ok.getvalue())["status"], "ok")
        self.assertTrue((case.root / "mnf" / "prep" / day / "ingest.json").is_file())

        # 3. MCP fail-closed week_review_tool + cash-only draft_plan_tool
        self.assertIn("store", inspect.signature(mnf_mcp.week_review_tool).parameters)
        self.assertIsNone(inspect.signature(mnf_mcp.week_review_tool).parameters["store"].default)
        with patch.object(mnf, "now", return_value=at(day, "18:10")):
            wk = mnf_mcp.week_review_tool(day, root=case.root)
        self.assertEqual(wk["monday"], day)
        self.assertFalse(wk["order_authorized"])

        cash_mcp = mnf_mcp.draft_plan_tool({
            "session_info": {"date": day, "venue": "KRX", "source": "synthetic",
                             "previous_close": at(prev, "15:30"), "open": at(day, "09:00"), "close": at(day, "15:30")},
            "market": {"permission": "denied", "groups": [], "context": "현금 대기"},
            "sectors": "약세",
            "candidate": None,
            "no_entry_reason": "시장 D등급 현금 유지",
            "evidence": fixtures.evidence(prev, "18:00"),
        }, clock=lambda: at(day, "08:30"))
        self.assertEqual(cash_mcp["execution_mode"], "cash_or_holdings_only")
        self.assertFalse(cash_mcp["order_authorized"])

        # 4. Isolated tarball created by mnf_release imports all Stage-1 modules under stdlib-only python3
        with TemporaryDirectory() as tmp:
            root_tmp = Path(tmp)
            fake_repo = root_tmp / "repo"
            dist = root_tmp / "dist"
            unpacked = root_tmp / "unpacked"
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
            git_env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e",
                       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e"}
            subprocess.run(["git", "init", "-q"], cwd=fake_repo, env=git_env, check=True)
            subprocess.run(["git", "add", "."], cwd=fake_repo, env=git_env, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "fx"], cwd=fake_repo, env=git_env, check=True)
            manifest = mnf_release.package(fake_repo, "HEAD", dist)
            unpacked.mkdir()
            with tarfile.open(dist / manifest["archive"], "r:gz") as tar:
                tar.extractall(unpacked, filter="data")
            clean_env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONNOUSERSITE": "1"}
            subprocess.run(
                ["/usr/bin/python3", "-B", "-c",
                 "import runtime.ops.ingest, runtime.ops.inputs, runtime.core.mnf_structure, runtime.core.mnf_review"],
                cwd=unpacked / "investment-os", env=clean_env, capture_output=True, text=True, check=True,
            )


if __name__ == "__main__":
    unittest.main()
