"""True multi-day E2E lifecycle tests for Investment OS v2.9 fixes."""

from __future__ import annotations

import asyncio
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from runtime.analysis.pit_reader import load_ml_score_as_of
from runtime.analysis.report_builder import build_executive_intraday_alert_card, build_executive_pre_open_card
from runtime.broker.kis_ws_daemon import PublicQuoteDaemon, _load_dynamic_watch_symbols
from runtime.hermes import mnf_mcp
from runtime.ops import daily_pipeline, minute_accumulator, pit_daily_updater, ux_state

KST = ZoneInfo("Asia/Seoul")


class V29EndToEndLifecycleTests(unittest.TestCase):
    def test_calendar_day_uses_iso_date_and_previous_open_day_skips_holiday(self) -> None:
        seen_dates: list[str] = []

        def _fake_sock(_sock, payload):
            if payload.get("op") == "calendar_day":
                d = str(payload.get("date"))
                seen_dates.append(d)
                # Strict YYYY-MM-DD check matching kis_market_service
                self.assertRegex(d, r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
                is_open = d not in {"2027-01-01", "2026-12-31"}
                return {"status": "ok", "market_open_day": is_open, "opnd_yn": "Y" if is_open else "N"}
            return {"status": "unavailable"}

        prev = ux_state.previous_open_day("2027-01-04", caller=_fake_sock)
        self.assertEqual(prev, "2026-12-30")
        self.assertIn("2027-01-01", seen_dates)

    def test_minute_accumulator_holiday_silent_exit_zero(self) -> None:
        rc = minute_accumulator.main(["--day", "2027-01-01"])
        self.assertEqual(rc, 0)

    def test_ws_daemon_accepts_full_day_seconds_and_waits_pre_open(self) -> None:
        ticks = [
            datetime(2027, 1, 4, 8, 59, 50, tzinfo=KST),
            datetime(2027, 1, 4, 8, 59, 50, tzinfo=KST),
            datetime(2027, 1, 4, 9, 0, 0, tzinfo=KST),
            datetime(2027, 1, 4, 9, 0, 1, tzinfo=KST),
        ]
        idx = {"i": 0}

        def _clk():
            v = ticks[min(idx["i"], len(ticks) - 1)]
            idx["i"] += 1
            return v

        sent: list[str] = []

        class _FakeWS:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_a):
                return False

            async def send(self, msg: str):
                sent.append(msg)

            async def recv(self):
                return None

        async def _no_sleep(_s):
            return None

        with tempfile.TemporaryDirectory() as tmp:
            daemon = PublicQuoteDaemon(
                ["005930"],
                snapshot_path=Path(tmp) / "snap.json",
                market_requester=lambda _p: {"status": "ok", "approval_key": "test-approval-key-123"},
                clock=_clk,
                market_open=lambda dt: dt.weekday() < 5 and 9 <= dt.hour < 16,
            )
            snap = asyncio.run(daemon.run_once(
                lambda _u: _FakeWS(), attempts=1, session_seconds=24000, delay=_no_sleep, wait_for_open_seconds=60
            ))
            self.assertGreaterEqual(len(sent), 2)
            self.assertEqual(snap["order_authorized"], False)

    def test_multi_day_active_plans_holding_stop_and_no_dup_entry_alert(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)
            # Day 1: freeze TWO symbols (must NOT overwrite first!)
            ux_state.save_frozen_plan_record(store, "2027-01-04", {
                "symbol": "005930", "day": "2027-01-04",
                "entry_cap_krw": 70700, "protect_stop_krw": 68000, "partial_tp1_krw": 75000,
                "cancel_above_open_krw": 71800,
            })
            ux_state.save_frozen_plan_record(store, "2027-01-04", {
                "symbol": "000660", "day": "2027-01-04",
                "entry_cap_krw": 180000, "protect_stop_krw": 172000,
                "cancel_above_open_krw": 183000,
            })
            plans = ux_state.load_active_plans(store)
            self.assertEqual(set(plans.keys()), {"005930", "000660"})
            self.assertEqual(set(_load_dynamic_watch_symbols(store)[:2]), {"005930", "000660"})

            # Day 2 intraday: 005930 is held (near stop), 000660 is unheld (in entry zone)
            def _fake_sock(_sock, payload):
                op = payload.get("op")
                if op == "calendar_day":
                    return {"status": "ok", "market_open_day": True, "opnd_yn": "Y"}
                if op == "quote":
                    px = 68400 if payload.get("symbol") == "005930" else 179000
                    return {"status": "ok", "price_krw": px, "change_pct": -1.0, "volume": 1000, "vi_cls_code": "0"}
                if op == "daily_fills":
                    return {"status": "ok", "response": {"output1": [], "output2": {}}}
                return {"status": "ok", "response": {"output1": [{"pdno": "005930", "hldg_qty": "5"}], "output2": [{"dnca_tot_amt": "5000000"}]}}

            with patch.object(daily_pipeline, "now", return_value="2027-01-05T09:20:00+09:00"):
                rep = daily_pipeline.run_intraday_check(
                    store, "2027-01-05", socket_caller=_fake_sock, notify=True,
                    telegram_opener=lambda *_a, **_k: None,
                )
            pairs = {(a["symbol"], a["kind"]) for a in rep["detected_alerts"]}
            # Day-1 holding 005930 STILL fires holding_stop on Day 2, and does NOT fire entry_trigger!
            self.assertIn(("005930", "holding_stop"), pairs)
            self.assertNotIn(("005930", "entry_trigger"), pairs)
            # Unheld 000660 fires entry_trigger!
            self.assertIn(("000660", "entry_trigger"), pairs)

    def test_market_fill_avg_prvs_and_sell_loss_feeds_streak_brake(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)
            ux_state.save_frozen_plan_record(store, "2027-01-04", {
                "symbol": "005930", "close_krw": 70000, "entry_cap_krw": 70700, "protect_stop_krw": 67000,
            })
            # Market buy (ord_unpr=0, avg_prvs=70700 -> 0.0% slippage vs entry_cap_krw)
            rec = ux_state.reconcile_post_close_fills(
                store,
                day_iso="2027-01-04",
                account={"status": "ok", "total_eval_krw": "5000000", "holdings": []},
                daily_fills={
                    "status": "ok",
                    "rows": [
                        {"odno": "B1", "symbol": "005930", "name": "삼성전자", "side": "현금매수", "ccld_qty": "2", "ord_unpr": "0", "avg_prvs": "70700"},
                        {"odno": "S1", "symbol": "005930", "name": "삼성전자", "side": "현금매도", "ccld_qty": "2", "ord_unpr": "0", "avg_prvs": "67500"},
                    ],
                },
                active_plans=ux_state.load_active_plans(store),
            )
            self.assertEqual(len(rec["matched_fills_today"]), 1)
            self.assertEqual(rec["matched_fills_today"][0]["slippage_pct"], 0.0)
            self.assertEqual(len(rec["closed_outcomes_today"]), 1)
            self.assertLess(rec["closed_outcomes_today"][0]["pnl_pct"], 0.0)
            self.assertEqual(ux_state.get_recent_loss_streak(store)["consecutive_losses"], 1)
            # Closed holding removed from active_plans.json
            self.assertEqual(ux_state.load_active_plans(store), {})

    def test_ml_json_fallback_when_newer_than_sqlite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            db = tmp_p / "pit.sqlite3"
            ml_dir = tmp_p / "ml_scores"
            ml_dir.mkdir()
            conn = sqlite3.connect(str(db))
            conn.row_factory = sqlite3.Row
            conn.execute("CREATE TABLE ml_rank_scores (day TEXT, symbol TEXT, score REAL, percentile REAL, decile INT, overheated_warn INT, model_version TEXT)")
            conn.execute("INSERT INTO ml_rank_scores VALUES ('2026-12-29', '005930', 0.1, 40.0, 4, 0, 'lgbm_reg_v25')")
            conn.commit()
            (ml_dir / "2027-01-04.json").write_text(json.dumps({
                "model_version": "lgbm_reg_v25",
                "rows": [{"day": "2027-01-04", "symbol": "005930", "score": 0.5, "percentile": 88.0, "decile": 9, "overheated_warn": False}],
            }), encoding="utf-8")
            row = load_ml_score_as_of(conn, "005930", "2027-01-04", daily_ml_dir=ml_dir)
            conn.close()
            self.assertEqual(row["day"], "2027-01-04")
            self.assertEqual(row["percentile"], 88.0)

    def test_kis_flow_normalized_keys_parser(self) -> None:
        def _fake_sock(_sock, _payload):
            return {
                "status": "ok",
                "daily": [{
                    "date": "2027-01-04",
                    "foreign_net_qty": 1000,
                    "foreign_net_value_krw": 70_000_000,
                    "institution_net_qty": 500,
                    "institution_net_value_krw": 35_000_000,
                    "retail_net_qty": -1500,
                    "retail_net_value_krw": -105_000_000,
                }],
            }

        rows = pit_daily_updater._fetch_kis_flow_recent("005930", "2027-01-04", caller=_fake_sock)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][4], 500)
        self.assertEqual(rows[0][5], 35_000_000)

    def test_bot_ux_fixes_parser_expired_mute_no_ghost_ui_and_cards(self) -> None:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "invos_ux_v29_test",
            Path(__file__).resolve().parents[1] / "runtime/hermes/profile/plugins/invos-ux/__init__.py",
        )
        mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(mod)

        # % converts via 1R=1.5%; R is direct
        self.assertEqual(mod._parse_edit_text("리스크 0.75%로 바꿔줘")["risk_r"], 0.5)
        self.assertEqual(mod._parse_edit_text("0.25R로 줄여줘")["risk_r"], 0.25)

        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)
            # Expired alert_mute returns expired (NOT false muted)
            cb_exp = mod._dispatch_callback_sync(
                "invos:alert_mute:expired_id", chat_id="1",
                repo_root=Path(__file__).resolve().parents[1], store=store, backlog_root=store / "b",
            )
            self.assertIn("만료", cb_exp["toast"])
            # Rest day + rest cancel toggle
            cb_rest = mod._dispatch_callback_sync(
                "invos:rest_day:2027-01-04", chat_id="1",
                repo_root=Path(__file__).resolve().parents[1], store=store, backlog_root=store / "b",
            )
            self.assertTrue(ux_state.is_rest_day(store, "2027-01-04"))
            self.assertIn("rest_cancel", cb_rest["buttons"][0][0]["callback_data"])
            mod._dispatch_callback_sync(
                "invos:rest_cancel:2027-01-04", chat_id="1",
                repo_root=Path(__file__).resolve().parents[1], store=store, backlog_root=store / "b",
            )
            self.assertFalse(ux_state.is_rest_day(store, "2027-01-04"))

            # Weekly review feed sync
            p_wk = ux_state.sync_daily_review_to_weekly_ledger(store, "2027-01-04", {"adherence": "followed", "note": "준수"})
            self.assertTrue(p_wk.is_file())

            # Button draft does NOT enqueue reply_ui_queue (no ghost buttons)
            with patch.object(mnf_mcp, "prepare_plan_card_tool", return_value={"status": "ok", "html_text": "ok", "inline_buttons": []}) as mp:
                mod._dispatch_callback_sync(
                    "invos:draft:005930", chat_id="1",
                    repo_root=Path(__file__).resolve().parents[1], store=store, backlog_root=store / "b",
                )
                self.assertEqual(mp.call_args.kwargs.get("enqueue_ui"), False)

        # Bear gate banner + small account 1-share hint
        pre = build_executive_pre_open_card(
            {"day": "2027-01-04", "observed_at": "2027-01-04T08:30:00+09:00", "account": {"cash_krw": 780_570}},
            scan_result={
                "market_banner": "하락장 방어 게이트 작동 (KOSPI < 60일선) · 신규 진입 보류",
                "ks11_bear_gate": {"active": True},
                "promoted": [{
                    "symbol": "005930", "name": "삼성전자", "close_krw": 70000, "change_pct": 1.0,
                    "routing_risk_cap_r": 1.0, "primary_strategy_id": "SWING_IB2_PIVOT+weekly_mtf+ks11_sma60",
                    "structural_levels": {"entry_cap_krw": 70700, "protect_stop_krw": 64000, "target_1_krw": 87000},
                }],
            },
        )
        self.assertIn("하락장 방어", pre["html_text"])
        self.assertIn("참고: 1주=", pre["html_text"])

        # New intraday alert titles
        self.assertIn("갭상한", build_executive_intraday_alert_card({"kind": "over_gap_cancel", "symbol": "005930"})["html_text"])
        self.assertIn("반매도", build_executive_intraday_alert_card({"kind": "partial_tp1_hit", "symbol": "005930"})["html_text"])
        self.assertIn("시간 손절", build_executive_intraday_alert_card({"kind": "time_stop_due", "symbol": "005930"})["html_text"])


if __name__ == "__main__":
    unittest.main()
