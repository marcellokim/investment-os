"""Comprehensive offline tests for Investment OS v2.3 Telegram UX."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from runtime.analysis.daily_scanner import compute_structural_levels, scan_daily_universe
from runtime.analysis.pit_reader import DEFAULT_PIT_DB
from runtime.analysis.report_builder import (
    build_executive_intraday_alert_card,
    build_executive_post_close_card,
    build_executive_pre_open_card,
    build_plan_draft_card,
)
from runtime.core import lessons_backlog
from runtime.hermes import mnf_mcp
from runtime.ops import chart_renderer, daily_pipeline, notify, ux_state


class _Resp:
    def __init__(self, body: bytes, status: int = 200):
        self._body = body
        self.status = status

    def read(self, _n: int = -1) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


def _load_invos_ux_plugin():
    p = Path(__file__).resolve().parents[1] / "runtime" / "hermes" / "profile" / "plugins" / "invos-ux" / "__init__.py"
    spec = importlib.util.spec_from_file_location("invos_ux_plugin_test", p)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class V23TelegramUXTests(unittest.TestCase):
    def test_korean_symbol_resolver_and_krw_formatting(self) -> None:
        self.assertEqual(ux_state.format_krw(177800), "177,800원")
        self.assertEqual(ux_state.format_krw(10_000_000, compact_man=True), "1,000만 원")
        self.assertEqual(ux_state.format_krw(None), "미확인")

        if DEFAULT_PIT_DB.is_file():
            r1 = ux_state.resolve_symbol("하이닉스")
            r2 = ux_state.resolve_symbol("삼성전자")
            r3 = ux_state.resolve_symbol("005380")
            self.assertEqual(r1["symbol"], "000660")
            self.assertEqual(r2["symbol"], "005930")
            self.assertEqual(r3["name"], "현대차")
            self.assertEqual(ux_state.format_symbol_label("000660"), "SK하이닉스(000660)")

    def test_krx_holiday_and_weekend_complete_silence(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            calls: list[str] = []

            def _opener(req, *, timeout):
                calls.append(req.full_url)
                return _Resp(b'{"ok":true,"result":{"message_id":1,"chat":{"id":123}}}')

            def _holiday_sock(_sock, payload):
                if payload.get("op") == "calendar_day":
                    return {"status": "ok", "market_open_day": False, "opnd_yn": "N"}
                return {"status": "ok"}

            for fn in (daily_pipeline.run_pre_open_brief, daily_pipeline.run_post_close_review):
                res = fn(
                    root, "2027-01-01", socket_caller=_holiday_sock,
                    notify=True, executive_mode=True, telegram_opener=_opener,
                )
                self.assertTrue(res["holiday_silent"])
                self.assertEqual(res["notify_status"], "holiday_silent_skipped")
                self.assertFalse(res["order_authorized"])

            intra = daily_pipeline.run_intraday_check(
                root, "2027-01-02", socket_caller=_holiday_sock, notify=True, telegram_opener=_opener,
            )
            self.assertTrue(intra["holiday_silent"])
            self.assertEqual(calls, [])

    def test_scanner_and_card_strict_promoted_vs_zero_day_reference(self) -> None:
        # Case A: zero promoted -> cash-wait banner + reference_only WITHOUT plan-draft button!
        scan_zero = {
            "status": "ok",
            "cutoff_day": "2026-12-29",
            "scanned_count": 120,
            "holdings": [],
            "promoted": [],
            "reference_only": [
                {"symbol": "000660", "name": "SK하이닉스", "close_krw": 212000, "change_pct": 2.1, "sector_name": "전기·전자", "mtf_status": "ALIGNED_UP", "routing_promoted_ids": [], "technical": {"evidence": {"canonical_matched_ids": []}}},
                {"symbol": "005380", "name": "현대차", "close_krw": 326500, "change_pct": 1.2, "sector_name": "운송장비", "mtf_status": "ALIGNED_UP", "routing_promoted_ids": [], "technical": {"evidence": {"canonical_matched_ids": []}}},
            ],
            "top_chart_symbols": ["000660", "005380"],
        }
        c_zero = build_executive_pre_open_card(
            {"day": "2026-12-30", "observed_at": "2026-12-30T08:30:00+09:00", "indices": {}, "account": {"status": "ok", "cash_krw": "50000"}},
            scan_result=scan_zero,
            market_envelope={"verdict": "WATCH", "routing_tier": "REPORT_ONLY", "rule_ids": ["MNF-MKT-001"], "missing_fields": ["x"], "evidence": {"macro_cycle_state": "EXPANSION", "tactical_regime": "BULL_TREND"}},
            detail_action_id="det1234567",
        )
        self.assertIn("현금 관망 권장", c_zero["html_text"])
        self.assertNotIn("MNF-MKT-001", c_zero["html_text"])
        self.assertNotIn("REPORT_ONLY", c_zero["html_text"])
        self.assertIn("MNF-MKT-001", c_zero["detail_text"])
        flat_cb = [b["callback_data"] for row in c_zero["inline_buttons"] for b in row]
        self.assertFalse(any(cb.startswith("invos:draft:") for cb in flat_cb))
        self.assertTrue(any(cb.startswith("invos:chart:") for cb in flat_cb))
        self.assertFalse(c_zero["order_authorized"])

        # Case B: promoted present -> plan-draft button enabled + research capital vs real cash shown!
        scan_prom = {
            "status": "ok",
            "cutoff_day": "2026-12-29",
            "scanned_count": 120,
            "holdings": [],
            "promoted": [
                {
                    "symbol": "005930", "name": "삼성전자", "close_krw": 177800, "change_pct": 1.4,
                    "sector_name": "전기·전자", "mtf_status": "ALIGNED_UP", "routing_promoted_ids": ["T32+weekly_mtf"],
                    "structural_levels": {"entry_cap_krw": 180500, "protect_stop_krw": 169000, "target_1_krw": 209300, "stop_pct": -4.9, "target_pct": 17.7},
                    "technical": {"evidence": {"canonical_matched_ids": ["T32"]}},
                }
            ],
            "reference_only": [{"symbol": "000660", "name": "SK하이닉스"}],  # must be ignored!
            "top_chart_symbols": ["005930"],
        }
        c_prom = build_executive_pre_open_card(
            {"day": "2026-12-30", "observed_at": "2026-12-30T08:30:00+09:00", "indices": {"KOSPI": {"status": "ok", "index_level": "5177.80", "change_pct": "-1.16"}, "KOSDAQ": {"status": "ok", "index_level": "779.11", "change_pct": "2.27"}}, "account": {"status": "ok", "cash_krw": "50000"}},
            scan_result=scan_prom,
            research_capital_krw=10_000_000,
            detail_action_id="det9999999",
        )
        self.assertIn("승격 후보 1건", c_prom["html_text"])
        self.assertIn("5,177.8", c_prom["html_text"])
        self.assertIn("+2.27%", c_prom["html_text"])
        self.assertIn("└ 손절", c_prom["html_text"])
        self.assertIn("## 1. Executive Summary", c_prom["detail_markdown"])
        self.assertIn("## 3. 승격 후보 종합 비교표", c_prom["detail_markdown"])
        self.assertIn("## 4. 종목별 심층 리서치 노트", c_prom["detail_markdown"])
        self.assertIn("| 구분 | 종목(코드) | 시장 |", c_prom["detail_markdown"])
        self.assertNotIn("SK하이닉스", c_prom["html_text"])
        self.assertIn("실계좌 부족", c_prom["html_text"])
        self.assertIn("연구자본", c_prom["html_text"])
        flat_cb2 = [b["callback_data"] for row in c_prom["inline_buttons"] for b in row]
        self.assertIn("invos:draft:005930", flat_cb2)

        # Dual-blind post-close: PnL strictly hidden on main card, revealed only in outcome_reveal_html
        pc = build_executive_post_close_card(
            {
                "day": "2026-12-30", "observed_at": "2026-12-30T15:45:00+09:00",
                "indices": {"KOSPI": {"status": "ok", "index_level": "5246.4", "change_pct": "0.4"}},
                "account": {"status": "ok", "holding_count": 1, "cash_krw": "50000", "total_eval_krw": "250000",
                            "holdings": [{"symbol": "005930", "name": "삼성전자", "qty": "1", "eval_pnl_pct": "+12.34"}]},
                "daily_fills": {"status": "ok", "tot_ord_qty": "0", "tot_ccld_qty": "0", "row_count": 0},
            },
            review_action_id="rev1111111",
            detail_action_id="det2222222",
        )
        self.assertNotIn("+12.34", pc["html_text"])
        self.assertNotIn("250,000", pc["html_text"])
        self.assertIn("+12.34", pc["outcome_reveal_html"])
        self.assertIn("250,000", pc["outcome_reveal_html"])

        # Intraday alert severity -> silent vs urgent push
        al_urg = build_executive_intraday_alert_card({"kind": "entry_trigger", "symbol": "005930", "message": "충족"}, action_id="al1")
        al_info = build_executive_intraday_alert_card({"kind": "vi_alert", "symbol": "005930", "message": "VI"}, action_id="al2")
        self.assertFalse(al_urg["disable_notification"])
        self.assertTrue(al_info["disable_notification"])

    def test_chart_renderer_2panel_dark_png_with_malgun_font(self) -> None:
        if not DEFAULT_PIT_DB.is_file():
            self.skipTest("5y PIT DB not present")
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "005930.png"
            res = chart_renderer.render_symbol_chart_png(
                "005930", out, cutoff_day="2026-12-29",
                badges={"mtf": "주봉 상승 정렬", "fundamental": "통과"},
            )
            self.assertTrue(out.is_file())
            raw = out.read_bytes()
            self.assertTrue(raw.startswith(b"\x89PNG\r\n\x1a\n"))
            if chart_renderer.DEFAULT_VENV_PYTHON.is_file():
                self.assertEqual(res["status"], "ok")
                self.assertGreater(len(raw), 20_000)
                self.assertIn("malgun", res["font_used"].lower())
            self.assertFalse(res["order_authorized"])

    def test_ux_state_cooldown_mute_reply_ui_and_plugin_callbacks(self) -> None:
        plugin = _load_invos_ux_plugin()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = root / "daily"
            bkl = root / "backlog"

            # Cooldown & today mute
            self.assertTrue(ux_state.should_emit_intraday_alert(store, day_iso="2026-12-30", symbol="005930", alert_kind="entry_trigger", state_key="in_zone", at="2026-12-30T09:10:00+09:00"))
            ux_state.record_intraday_alert_sent(store, day_iso="2026-12-30", symbol="005930", alert_kind="entry_trigger", state_key="in_zone", at="2026-12-30T09:10:00+09:00")
            self.assertFalse(ux_state.should_emit_intraday_alert(store, day_iso="2026-12-30", symbol="005930", alert_kind="entry_trigger", state_key="in_zone", at="2026-12-30T09:20:00+09:00"))
            self.assertTrue(ux_state.should_emit_intraday_alert(store, day_iso="2026-12-30", symbol="005930", alert_kind="entry_trigger", state_key="in_zone", at="2026-12-30T09:45:00+09:00"))
            ux_state.mute_intraday_today(store, day_iso="2026-12-30", symbol="005930", alert_kind="entry_trigger")
            self.assertFalse(ux_state.should_emit_intraday_alert(store, day_iso="2026-12-30", symbol="005930", alert_kind="entry_trigger", state_key="in_zone", at="2026-12-30T14:00:00+09:00"))

            # Reply UI queue
            ux_state.enqueue_reply_ui(store, buttons=[[{"text": "OK", "callback_data": "invos:detail:1"}]], caption="btn")
            popped = ux_state.pop_fresh_reply_ui(store)
            self.assertIsNotNone(popped)
            self.assertIsNone(ux_state.pop_fresh_reply_ui(store))

            # Authorization check
            env = root / ".env"
            env.write_text("TELEGRAM_HOME_CHANNEL=123456\nTELEGRAM_ALLOWED_USERS=123456\n", encoding="utf-8")
            env.chmod(0o600)
            allowed = plugin._allowed_chat_ids(env)
            self.assertTrue(plugin._is_authorized("123456", "123456", allowed))
            self.assertFalse(plugin._is_authorized("999999", "999999", allowed))

            # Natural language edit parser
            parsed = plugin._parse_edit_text("리스크 1.0%로 바꿔주고 연구자본 2,000만 원 손절 165,000원")
            self.assertEqual(parsed["risk_r"], 1.0)
            self.assertEqual(parsed["research_capital_krw"], 20_000_000)
            self.assertEqual(parsed["stop_price_krw"], 165_000)

            # Plan draft -> freeze callback roundtrip
            plan_res = mnf_mcp.prepare_plan_card_tool("005930", risk_r=0.5, store=store)
            aid = plan_res["action_id"]
            cb_freeze = plugin._dispatch_callback_sync(f"invos:freeze_ok:{aid}", chat_id="123456", repo_root=Path.cwd(), store=store, backlog_root=bkl)
            self.assertIn("계획 동결 완료", cb_freeze["edit_append"])
            self.assertFalse(cb_freeze["order_authorized"])
            self.assertIsNotNone(ux_state.load_frozen_plan_record(store, plan_res["draft"]["day"]))

            # Dual-blind post-close review unlock callback
            rev = ux_state.register_pending_action(store, kind="post_close_review", payload={"day": "2026-12-30", "outcome_reveal_html": "<b>UNLOCKED +3.2%</b>"})
            cb_rev = plugin._dispatch_callback_sync(f"invos:review_ok:{rev['action_id']}:followed", chat_id="123456", repo_root=Path.cwd(), store=store, backlog_root=bkl)
            self.assertIn("UNLOCKED +3.2%", cb_rev["reply_html"])
            self.assertFalse(cb_rev["order_authorized"])

            # Backlog triage callback
            lsn = lessons_backlog.record_lesson(bkl, {
                "root_cause_tag": "D", "traceability": {"day": "2026-12-30"},
                "applicability": "When daily scan misses a Korean symbol alias mapping",
                "summary": "Add missing alias mapping test coverage",
                "disposition": "spawn_dev_backlog",
            })
            item = lessons_backlog.propose_backlog_item(bkl, {
                "title": "Add alias", "problem_statement": "Missing alias",
                "evidence_lesson_ids": [lsn["lesson_id"]], "target_area": "ops",
                "acceptance_criteria": ["resolved"],
            })
            cb_bl = plugin._dispatch_callback_sync(f"invos:backlog_ok:{item['backlog_id']}", chat_id="123456", repo_root=Path.cwd(), store=store, backlog_root=bkl)
            self.assertFalse(cb_bl["code_edit_authorized"])
            self.assertFalse(cb_bl["order_authorized"])

            # send_executive_push (HTML + photo, zero sendDocument!)
            img = root / "tiny.png"
            chart_renderer._write_fallback_png(img, width=20, height=20)
            urls: list[str] = []

            def _opener(req, *, timeout):
                urls.append(req.full_url)
                return _Resp(b'{"ok":true,"result":{"message_id":77,"chat":{"id":123456}}}')

            env.write_text("TELEGRAM_BOT_TOKEN=12345:faketoken\nTELEGRAM_HOME_CHANNEL=123456\nTELEGRAM_ALLOWED_USERS=123456\n", encoding="utf-8")
            env.chmod(0o600)
            push = notify.send_executive_push(
                store, key="exec:2026-12-30:test",
                html_text="<b>테스트 카드</b>",
                reply_markup={"inline_keyboard": [[{"text": "상세", "callback_data": "invos:detail:x"}]]},
                photo_paths=[img],
                env_path=env,
                opener=_opener,
            )
            self.assertEqual(push["summary_status"], "sent")
            self.assertEqual(push["photo_statuses"], ["sent"])
            self.assertTrue(any(u.endswith("/sendMessage") for u in urls))
            self.assertTrue(any(u.endswith("/sendPhoto") for u in urls))
            self.assertFalse(any(u.endswith("/sendDocument") for u in urls))

    def test_canonical_1r_15_cap_25_and_llm_detail_explainer(self) -> None:
        from runtime.analysis.report_builder import _calc_shares

        # Canonical 1R=1.5% -> 10,000,000 * 0.015 * 0.5 = 75,000원 risk budget
        # High-price stock (303,500원) with realistic ~5.5% stop distance (~17,000원/sh) -> 4주 (> 1주!)
        bars = [{"day": f"2026-12-{i:02d}", "open": 300000, "high": 309000, "low": 295000, "close": 303500} for i in range(1, 22)]
        lvl = compute_structural_levels(bars, 303500)
        self.assertGreaterEqual(lvl["stop_pct"], -6.05)
        self.assertLessEqual(lvl["stop_pct"], -2.95)
        qty, max_loss, total_cost = _calc_shares(10_000_000, 0.5, lvl["entry_cap_krw"], lvl["protect_stop_krw"])
        self.assertGreaterEqual(qty, 3)
        self.assertLessEqual(max_loss, 75_000)
        self.assertLessEqual(total_cost, 2_500_000)

        # Low-price stock MUST still respect 25% single-symbol cap (2,500,000원)
        qty_low, _loss_low, cost_low = _calc_shares(10_000_000, 0.5, 4_690, 4_450)
        self.assertLessEqual(cost_low, 2_500_000)
        self.assertGreater(qty_low, 100)

        # LLM detail explainer: mock success + safe fallback on failure + no key leak
        plugin = _load_invos_ux_plugin()
        with TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            fake_key = "TEST_DUMMY_GEMINI_KEY_VALUE_XYZ"
            env.write_text(f"GOOGLE_API_KEY={fake_key}\n", encoding="utf-8")
            env.chmod(0o600)

            def _ok_opener(_req, timeout=12):
                return _Resp(json.dumps({
                    "candidates": [{"content": {"parts": [{"text": (
                        "## 핵심 3줄 요약\n"
                        "- **시장:** 상승 추세 속 선별 접근\n"
                        "- **후보:** 재무 통과 및 주봉 정렬\n"
                        "- **비중:** 정본 1R=1.5% 기준 상한 내 산정\n\n"
                        "## 시장 국면 & 종목 선정 이유\n"
                        "- 단기 변동성 주의\n\n"
                        "## 리스크 · 반증 · 무효화 조건\n"
                        "- 손절가 이탈 시 무효화\n"
                        "> 주의: 주문 권한 없음"
                    )}]}}]
                }).encode("utf-8"))

            out = plugin._explain_detail_with_llm(
                "<b>상세</b>\n규칙 ID: <code>MNF-MKT-001</code>",
                payload={"day": "2026-12-29", "detail_markdown": "| 종목 | 가격 |\n| --- | ---: |\n| 안랩 | 410,000원 |"},
                env_path=env,
                opener=_ok_opener,
            )
            self.assertIsInstance(out, dict)
            self.assertIn("<b>▸ 핵심 3줄 요약</b>", out["chat_html"])
            self.assertIn("<blockquote>주의: 주문 권한 없음</blockquote>", out["chat_html"])
            self.assertIn("| 안랩 | 410,000원 |", out["full_markdown"])
            self.assertTrue(out["filename"].endswith(".md"))
            self.assertNotIn(fake_key, out["full_markdown"])

            def _fail_opener(_req, timeout=12):
                raise OSError("network down")

            raw = "<b>원본 폴백</b>\n규칙 ID: <code>T32</code>"
            fb = plugin._explain_detail_with_llm(raw, payload={"day": "2026-12-29"}, env_path=env, opener=_fail_opener)
            self.assertIn("원본 폴백", fb["chat_html"])
            self.assertIn("T32", fb["full_markdown"])

            # Verify markdown -> HTML escaping safety
            converted = plugin._markdown_to_telegram_html("## 제목 <x>\n- **강조** `코드`\n> 인용")
            self.assertIn("<b>▸ 제목 &lt;x&gt;</b>", converted)
            self.assertIn("• <b>강조</b> <code>코드</code>", converted)
            self.assertIn("<blockquote>인용</blockquote>", converted)

    def test_institutional_detail_markdown_contains_real_research_evidence(self) -> None:
        from runtime.analysis.report_builder import build_institutional_detail_markdown

        report = {
            "day": "2026-12-29",
            "observed_at": "2026-12-29T08:30:00+09:00",
            "account": {"status": "ok", "cash_krw": "50000"},
            "sector_leaders": {"KOSPI": {"top_sectors_by_turnover": [{"industry_name": "전기·전자", "breadth_ratio": 0.65}]}},
            "dart_exceptions": [{"scope": "053800", "reason": "분기보고서 정정"}],
        }
        market_env = {
            "verdict": "WAIT",
            "rule_ids": ["MNF-MKT-001", "MNF-MKT-012"],
            "missing_fields": ["global_cds"],
            "evidence": {
                "alignment_status": "COUNTER_TREND_PULLBACK",
                "theme_stage": "EMERGENCE",
                "suggested_exposure_guidance": "보수적 축소(0.25R 후보)",
                "chart_last_5step_gate": {"1_index_direction": False, "2_turnover_flow": True, "3_sector_persistence": True, "4_leader_retention": True, "5_chart_entry_allowed": False},
                "macro_7step": {
                    "1_growth_direction": {"state": "EXPANSIVE", "unrate": 4.0, "unrate_yoy_chg": -0.4},
                    "2_inflation_driver": {"state": "STICKY_MODERATE", "us_cpi_yoy_pct": 3.42, "kr_cpi_yoy_pct": 3.01},
                    "3_rates_and_curve": {"curve_state": "FLAT_POSITIVE", "dgs10": 5.04, "dgs2": 4.85, "t10y2y": 0.19, "ecos_base_rate": 3.0, "ecos_ktb3y": 3.47, "ecos_ktb10y": 3.627, "us_kr_10y_spread_pp": 1.413},
                    "4_fx_and_flows": {"ecos_usdkrw": 1335.4, "ecos_usdkrw_60d_chg": 3.0, "dtwexbgs": 125.37, "dtwexbgs_60d_chg": 3.71, "pressure": "USD_STRENGTH_HEADWIND"},
                    "5_liquidity_and_credit": {"ecos_m2_yoy_pct": 5.54, "sofr_or_fedfunds": 4.22, "vix": 15.43, "ig_oas": 0.96, "stress_flags": ["fx_headwind"]},
                    "6_favored_style_sector": "GROWTH_CYCLICAL_LEADERS",
                },
                "korea_external_transmission": {
                    "high_top10_turnover_concentration": True,
                    "indices": {
                        "KS11": {"present": True, "close": 5139.09, "ret_1d_pct": -2.05, "ret_5d_pct": -0.22, "above_sma20": False, "above_sma60": False},
                        "US500": {"present": True, "close": 7418.97, "ret_1d_pct": 0.15, "ret_5d_pct": 0.80, "above_sma20": True, "above_sma60": False},
                    },
                },
            },
        }
        scan = {
            "scanned_count": 120,
            "holdings": [],
            "promoted": [{
                "symbol": "053800", "name": "안랩", "market": "KOSDAQ", "close_krw": 410000, "change_pct": 14.5,
                "structural_levels": {"entry_cap_krw": 414500, "protect_stop_krw": 385000, "target_1_krw": 488500, "stop_pct": -6.1, "target_pct": 19.1},
                "fundamental": {"evidence": {
                    "market": "KOSDAQ",
                    "latest_period": {"bsns_year": 2026, "fs_div": "CFS", "rcept_dt": "2026-11-13"},
                    "company_quality": {"rev_yoy_pct": 23.12, "operating_margin_pct": 13.76, "debt_ratio_pct": 33.97, "roe_proxy_pct": 1.98},
                    "dilution_counts": {"days_365": 0, "days_730": 0},
                    "valuation": {"multiples": {"per": 88.59, "pbr": 12.12, "psr": 17.04}, "dcf_3scenario": {"reason": "non_positive_or_missing_fcf"}},
                    "event_4part_packet": {"expectation": {"status": "MISSING"}},
                }},
                "technical": {"evidence": {
                    "canonical_matched_ids": ["T12", "T32"],
                    "mtf_3role": {"completed_weeks_used": 56, "middle_tf_daily": "UP", "lower_tf_entry": "UP", "status": "ALIGNED"},
                    "breakout_10s": {"passed_count": 8, "total": 10, "items": {"1_market_permission": False, "5_volume_confirmation": False, "4_structure_breakout": True}},
                    "fakeout_7": {"count": 1, "active_signals": ["market_sector_retreat"]},
                    "pbv_zones": {"poc_price": 119087.5, "air_pockets": [{"low": 369475.0, "high": 384650.0, "width_pct": 4.11}]},
                }},
            }],
            "reference_only": [],
        }
        md = build_institutional_detail_markdown(report, scan_result=scan, market_envelope=market_env, research_capital_krw=10_000_000)
        for token in (
            "## 1. Executive Summary",
            "Chart-Last 5단계",
            "## 2. 매크로 7단계",
            "5.04%", "1,335.4원", "15.43",
            "S&P 500", "KOSPI",
            "## 3. 승격 후보 종합 비교표",
            "## 4. 종목별 심층 리서치 노트",
            "안랩(053800)", "23.1%", "13.8%", "34.0%",
            "88.6배", "12.1배", "고밸류 프리미엄 구간",
            "시장 허가", "거래량 확인",
            "에어포켓", "369,475~384,650원",
            "## 5. 주도 업종 · 공시 · 감사 추적",
            "order_authorized: false",
        ):
            self.assertIn(token, md)

    def test_scan_daily_universe_live_pit_readonly(self) -> None:
        if not DEFAULT_PIT_DB.is_file():
            self.skipTest("5y PIT DB not present")
        res = scan_daily_universe("2026-12-29", held_symbols=[], liquid_limit=20)
        self.assertEqual(res["status"], "ok")
        self.assertFalse(res["order_authorized"])
        if not res["promoted"]:
            self.assertTrue(
                "현금 관망 권장" in res["market_banner"] or "하락장 방어 게이트 작동" in res["market_banner"],
                f"unexpected banner: {res['market_banner']}",
            )
            self.assertGreaterEqual(len(res["reference_only"]), 1)
        else:
            self.assertEqual(res["reference_only"], [])
        self.assertLessEqual(len(res["top_chart_symbols"]), 3)

    def test_symbol_research_markdown_and_upgraded_plan_draft_card(self) -> None:
        from runtime.analysis.report_builder import build_symbol_inspect_card, build_symbol_research_markdown

        fnd = {
            "verdict": "PASS",
            "rule_ids": ["MNF-FND-001"],
            "missing_fields": ["consensus"],
            "evidence": {
                "market": "KOSDAQ",
                "latest_period": {"bsns_year": 2026, "fs_div": "CFS", "rcept_dt": "2026-11-13"},
                "company_quality": {"rev_yoy_pct": 18.4, "operating_margin_pct": 12.1, "debt_ratio_pct": 42.5, "roe_proxy_pct": 5.3},
                "dilution_counts": {"days_365": 0, "days_730": 1},
                "valuation": {"multiples": {"per": 52.3, "pbr": 6.8, "psr": 8.4}, "dcf_3scenario": {"reason": "non_positive_fcf"}},
                "event_4part_packet": {"expectation": {"status": "MISSING"}},
            },
        }
        tec = {
            "verdict": "PASS",
            "rule_ids": ["MNF-TEC-032"],
            "missing_fields": [],
            "evidence": {
                "canonical_matched_ids": ["T32"],
                "routing_promoted_ids": ["T32+weekly_mtf"],
                "mtf_3role": {"completed_weeks_used": 48, "middle_tf_daily": "UP", "lower_tf_entry": "UP", "status": "ALIGNED_UP"},
                "breakout_10s": {"passed_count": 8, "total": 10, "items": {"1_market_permission": True, "5_volume_confirmation": False}},
                "fakeout_7": {"count": 1, "active_signals": ["long_upper_wick_weak_close"]},
                "pbv_zones": {"poc_price": 120000.0, "air_pockets": [{"low": 360000.0, "high": 378000.0, "width_pct": 5.0}]},
            },
        }
        lvl = {"entry_cap_krw": 414500, "protect_stop_krw": 390000, "target_1_krw": 475750, "stop_pct": -5.9, "target_pct": 14.8}
        md = build_symbol_research_markdown(
            "053800", name="안랩", cutoff_day="2026-12-29", price_krw=410000, change_pct=3.2,
            quote_source="live_kis", fundamental=fnd, technical=tec, structural_levels=lvl,
            research_capital_krw=10_000_000, real_cash_krw=50_000, risk_r=0.5,
            sector_name="IT서비스", market="KOSDAQ", is_promoted=True,
        )
        for token in (
            "## 1. Executive Summary",
            "## 2. 3분기 가격 시나리오",
            "## 3. 펀더멘털 & 밸류에이션",
            "고밸류 프리미엄 구간",
            "## 4. 기술적 구조 · 10초 돌파 체크",
            "### 10초 돌파 체크리스트 (전체 10항목)",
            "### 가짜돌파 7징후 점검표",
            "긴 윗꼬리 약한 마감",
            "360,000~378,000원",
            "## 5. 다중 리스크(R) 사이징 비교표",
            "0.25R (보수)", "0.50R (기본)", "1.00R (표준)",
            "## 6. 감사 추적 & 결측 고지",
            "order_authorized: false",
        ):
            self.assertIn(token, md)

        insp = build_symbol_inspect_card(
            "053800", name="안랩", cutoff_day="2026-12-29", price_krw=410000, change_pct=3.2,
            fundamental=fnd, technical=tec, structural_levels=lvl, is_promoted=True,
        )
        self.assertIn("└ 추세", insp["html_text"])
        self.assertIn("└ 돌파체크", insp["html_text"])
        self.assertIn("## 5. 다중 리스크(R) 사이징 비교표", insp["detail_markdown"])

        draft_card = build_plan_draft_card(
            {"symbol": "053800", "name": "안랩", "close_krw": 410000, "risk_r": 0.5,
             "research_capital_krw": 10_000_000, "real_cash_krw": 50_000,
             "entry_cap_krw": 414500, "protect_stop_krw": 390000, "target_1_krw": 475750,
             "research_qty": 3, "research_max_loss_krw": 73500, "research_total_cost_krw": 1243500},
            action_id="plan123456",
            detail_action_id="det1234567",
            detail_markdown=md,
        )
        self.assertIn("└ 진입 상한", draft_card["html_text"])
        self.assertIn("└ 허용손실", draft_card["html_text"])
        flat_cb = [b["callback_data"] for row in draft_card["inline_buttons"] for b in row]
        self.assertIn("invos:freeze_ok:plan123456", flat_cb)
        self.assertIn("invos:chart:053800", flat_cb)
        self.assertIn("invos:detail:det1234567", flat_cb)
        self.assertEqual(draft_card["detail_markdown"], md)

        with TemporaryDirectory() as tmp:
            store = Path(tmp) / "daily"
            p_res = mnf_mcp.prepare_plan_card_tool("005930", risk_r=0.5, store=store)
            self.assertEqual(p_res["status"], "ok")
            d_rec = ux_state.get_pending_action(store, p_res["detail_action_id"])
            self.assertIsNotNone(d_rec)
            self.assertIn("InvestmentOS_종목리포트_", d_rec["payload"]["report_filename"])
            self.assertIn("## 5. 다중 리스크(R) 사이징 비교표", d_rec["payload"]["detail_markdown"])

            i_res = mnf_mcp.inspect_symbol_card_tool("005930", render_chart=False, store=store)
            self.assertEqual(i_res["status"], "ok")
            self.assertIn("└ 돌파체크", i_res["html_text"])
            i_rec = ux_state.get_pending_action(store, i_res["detail_action_id"])
            self.assertIn("InvestmentOS_종목리포트_", i_rec["payload"]["report_filename"])
            self.assertIn("## 2. 3분기 가격 시나리오", i_rec["payload"]["detail_markdown"])

    def test_post_close_dual_blind_detail_and_unlocked_reveal_markdown(self) -> None:
        plugin = _load_invos_ux_plugin()
        report = {
            "day": "2026-12-29",
            "observed_at": "2026-12-29T15:45:00+09:00",
            "indices": {"KOSPI": {"status": "ok", "index_level": "5139.09", "change_pct": "-2.05"}},
            "account": {
                "status": "ok", "holding_count": 1, "cash_krw": "50000", "total_eval_krw": "250000",
                "holdings": [{"symbol": "005930", "name": "삼성전자", "qty": "1", "eval_pnl_pct": "+12.34"}],
            },
            "daily_fills": {"status": "ok", "tot_ord_qty": "0", "tot_ccld_qty": "0", "row_count": 0},
        }
        pc = build_executive_post_close_card(
            report,
            market_envelope={"verdict": "WAIT", "rule_ids": ["MNF-MKT-001"], "evidence": {"chart_last_5step_gate": {"1_index_direction": False, "5_chart_entry_allowed": False}}},
            review_action_id="rev1234567",
            detail_action_id="det1234567",
        )
        # Strict dual-blind guarantee on BOTH html_text AND detail_markdown
        for leak in ("+12.34", "250,000", "-2.05"):
            self.assertNotIn(leak, pc["html_text"])
            self.assertNotIn(leak, pc["detail_markdown"])
        self.assertIn("🔒 확정 후 공개", pc["detail_markdown"])
        self.assertIn("└ 보유", pc["html_text"])
        # Unlocked reveal markdown & html contain real numbers
        for val in ("+12.34", "250,000", "-2.05%"):
            self.assertIn(val, pc["outcome_reveal_markdown"])
        self.assertIn("+12.34", pc["outcome_reveal_html"])
        self.assertIn("250,000", pc["outcome_reveal_html"])

        with TemporaryDirectory() as tmp:
            store = Path(tmp) / "daily"
            rev = ux_state.register_pending_action(
                store, kind="post_close_review",
                payload={"day": "2026-12-29", "outcome_reveal_html": pc["outcome_reveal_html"], "outcome_reveal_markdown": pc["outcome_reveal_markdown"]},
            )
            cb = plugin._dispatch_callback_sync(
                f"invos:review_ok:{rev['action_id']}:followed",
                chat_id="123456", repo_root=Path.cwd(), store=store, backlog_root=Path(tmp) / "bkl",
            )
            self.assertIn("250,000", cb["reveal_markdown"])
            self.assertEqual(cb["reveal_filename"], "InvestmentOS_장후성과공개_2026-12-29.md")
            self.assertFalse(cb["order_authorized"])

    def test_intraday_alert_markdown_with_ws_3screen_and_frozen_plan(self) -> None:
        tri = {
            "verdict": "PASS",
            "rule_ids": ["MNF-TEC-023", "MNF-TEC-031"],
            "evidence": {
                "triangle_status": "TRIANGLE_ALIGNED",
                "opening_behavior": {"state": "SETTLED_HOLD", "gap_pct": 1.1, "opening_range_pct": 1.8},
                "screen2_tape": {"tape_bias": "BULLISH", "buy_share": 0.68, "price_progress_pct": 0.45},
                "screen3_orderbook": {"orderbook_bias": "BULLISH", "spread_bps": 4.2, "bid_ask_ratio": 1.45, "spoof_wall_detected": False},
                "vwap_krw": 177500.0,
            },
        }
        card = build_executive_intraday_alert_card(
            {"kind": "entry_trigger", "symbol": "005930", "price_krw": 178500, "message": "고정 진입 상한 이하 진입 구간"},
            symbol_names={"005930": "삼성전자"},
            action_id="al123",
            detail_action_id="detal1",
            frozen_plan={"entry_cap_krw": 180000, "protect_stop_krw": 170000, "target_1_krw": 205000},
            ws_triangle=tri,
            quote={"price_krw": 178500, "change_pct": 1.42, "vi_active": False},
            ws_snapshot={"status": "ok", "stale": False, "age_seconds": 12},
        )
        self.assertIn("└ 실시간 <b>3-스크린 상승 정렬</b>", card["html_text"])
        self.assertIn("손절대비 +5.0%", card["html_text"])
        for token in (
            "## 2. 실시간 시세 · VI · 동결 계획 대비 위치",
            "180,000원", "170,000원",
            "## 3. 실시간 3-스크린 삼각 검증",
            "3-스크린 상승 정렬", "장초반 안착", "68.0%", "4.2bps",
            "## 4. CIO 대응 체크리스트",
            "order_authorized: false",
        ):
            self.assertIn(token, card["detail_markdown"])

    def test_weekly_review_and_backlog_board_cards_and_markdown(self) -> None:
        from runtime.analysis.report_builder import build_backlog_board_card, build_weekly_review_card

        wk_blind = {
            "monday": "2026-12-21",
            "review_mode": "outcome_blind",
            "sessions": [{"day": "2026-12-21"}],
            "missing_sessions": [],
            "survival_violations": [],
            "process_adherence_pct": "100.0",
            "severity_counts": {"4": 0, "3": 0, "2": 1, "1": 0},
            "error_counts": {"P1": 1},
            "two_by_two": {"blind": True, "matrix": None},
            "portfolio_risk_blind_z06": [{"slot": "POS-01", "group": "semis", "state": "open", "distance_to_protect_pct": "4.20", "holding_days": 3, "time_stop_due": False}],
            "expectancy_by_technique_grade": None,
            "drawdown_metrics": {"blind": True},
            "proposed_conditional_prohibitions": ["진입 위치 점검"],
            "freeze_window": {"active": True, "sample_count": 3, "min_required": 10},
        }
        wc_blind = build_weekly_review_card(wk_blind, detail_action_id="wkdet1")
        self.assertIn("이중가림", wc_blind["html_text"])
        self.assertIn("🔒 이중가림 (성과 공개 후 표시)", wc_blind["detail_markdown"])
        self.assertIn("POS-01", wc_blind["detail_markdown"])
        self.assertNotIn("005930", wc_blind["detail_markdown"])

        wk_open = {
            **wk_blind,
            "review_mode": "outcomes_revealed",
            "two_by_two": {"blind": False, "matrix": {"followed_positive": 3, "followed_nonpositive": 1, "deviation_positive": 0, "deviation_nonpositive": 1}},
            "expectancy_by_technique_grade": {"T32|BULL": {"technique_family": "T32", "market_grade": "BULL", "trades": 4, "win_rate_pct": "75.0", "avg_r": "0.85"}},
            "drawdown_metrics": {"blind": False, "cumulative_r": "3.40", "max_drawdown_r": "1.00", "trade_count": 4},
        }
        wc_open = build_weekly_review_card(wk_open, detail_action_id="wkdet2")
        self.assertIn("성과 공개", wc_open["html_text"])
        self.assertIn("3.40R", wc_open["detail_markdown"])
        self.assertIn("0.85R", wc_open["detail_markdown"])

        bkl_data = {
            "status": "ok",
            "counts": {"proposed": 1, "accepted": 0, "implemented": 0, "rejected": 0},
            "items": [{
                "backlog_id": "BL-20261229-abcdef12",
                "title": "Fix intraday spread check",
                "problem_statement": "Wide spread edge case",
                "status": "proposed",
                "severity": "high",
                "target_area": "analysis",
                "evidence_lesson_ids": ["LSN-20261229-11112222"],
                "acceptance_criteria": ["unit test added"],
            }],
        }
        bc = build_backlog_board_card(bkl_data, detail_action_id="bldet1")
        self.assertFalse(bc["code_edit_authorized"])
        self.assertFalse(bc["order_authorized"])
        flat_cb = [b["callback_data"] for row in bc["inline_buttons"] for b in row]
        self.assertIn("invos:backlog_ok:BL-20261229-abcdef12", flat_cb)
        self.assertIn("invos:backlog_rej:BL-20261229-abcdef12", flat_cb)
        self.assertIn("invos:detail:bldet1", flat_cb)
        self.assertIn("Fix intraday spread check", bc["detail_markdown"])

        # Filename sanitization + custom report title in _explain_detail_with_llm
        plugin = _load_invos_ux_plugin()
        with TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("", encoding="utf-8")
            env.chmod(0o600)
            out = plugin._explain_detail_with_llm(
                "원본",
                payload={
                    "day": "2026-12-29",
                    "detail_markdown": "# T\n\n## 1. 요약\n- **핵심:** 테스트 항목\n\n> 경고 문구\n\n---\n## 2. 상세\n표",
                    "report_filename": "../../evil/my_report.txt",
                    "report_title": "커스텀 리서치 요약",
                },
                env_path=env,
            )
            self.assertEqual(out["filename"], "my_report.txt.md")
            self.assertNotIn("..", out["filename"])
            self.assertIn("<b>▸ 커스텀 리서치 요약</b>", out["chat_html"])
            self.assertIn("테스트 항목", out["chat_html"])

    def test_no_misleading_checking_in_progress_and_exact_mtf_direction(self) -> None:
        from runtime.analysis.report_builder import format_mtf_korean

        cases = [
            ({"status": "ALIGNED", "higher_tf_weekly": "UP", "middle_tf_daily": "UP"}, "주봉·일봉 상승 정렬"),
            ({"status": "ALIGNED", "higher_tf_weekly": "UP", "middle_tf_daily": "SIDEWAYS"}, "주봉 상승 · 일봉 조정/횡보"),
            ({"status": "ALIGNED", "higher_tf_weekly": "DOWN", "middle_tf_daily": "DOWN"}, "주봉·일봉 하락 정렬 (관망)"),
            ({"status": "ALIGNED", "higher_tf_weekly": "SIDEWAYS", "middle_tf_daily": "SIDEWAYS"}, "주봉 횡보 · 방향성 대기"),
            ({"status": "MTF_CONFLICT_WAIT", "higher_tf_weekly": "DOWN", "middle_tf_daily": "UP"}, "주봉·일봉 역행 (대기)"),
            ({"status": "UNCONFIRMED", "higher_tf_weekly": "UNKNOWN", "middle_tf_daily": "UP"}, "주봉 표본 부족 (<5주)"),
            ("UNKNOWN", "주봉 데이터 미수집"),
        ]
        for inp, expected in cases:
            got = format_mtf_korean(inp)
            self.assertEqual(got, expected)
            self.assertNotIn("확인 중", got)

        if DEFAULT_PIT_DB.is_file():
            with TemporaryDirectory() as tmp:
                res = mnf_mcp.inspect_symbol_card_tool("000660", data_cutoff="2026-12-29", render_chart=False, store=Path(tmp))
                self.assertEqual(res["status"], "ok")
                self.assertNotIn("확인 중", res["mtf_korean"])
                self.assertNotIn("확인 중", res["html_text"])
                self.assertNotIn("확인 중", res["detail_markdown"])
                self.assertIn("하락 정렬", res["mtf_korean"])
                self.assertIn("하락 정렬", res["html_text"])
                self.assertIn("주봉·일봉 상승 정렬 | ❌ 미충족", res["detail_markdown"])
                self.assertIn("주봉 하락 추세 (상승 돌파 미적격)", res["detail_markdown"])


if __name__ == "__main__":
    unittest.main()
