"""Unit tests for v2.7 management policies, plain-Korean UX, intraday alerts, and daily PIT updater."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from runtime.analysis import (
    evaluate_entry_gap_guard,
    evaluate_loss_streak_multiplier,
    evaluate_market_exposure_gear,
    get_management_policy,
)
from runtime.analysis.daily_scanner import compute_structural_levels
from runtime.analysis.report_builder import build_executive_pre_open_card, build_plan_draft_card
from runtime.ops import daily_pipeline, pit_daily_updater, ux_state


def _make_bars(n: int = 20, base: float = 10000.0) -> list[dict]:
    return [
        {
            "day": f"2026-12-{i + 1:02d}",
            "open": base,
            "high": base * 1.02,
            "low": base * 0.98,
            "close": base,
            "volume": 100000,
        }
        for i in range(n)
    ]


def _init_pit_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE daily_ohlcv (
            day TEXT NOT NULL, symbol TEXT NOT NULL, market TEXT NOT NULL, name TEXT, section TEXT,
            open REAL, high REAL, low REAL, close REAL, change_krw REAL, change_pct REAL,
            volume INTEGER, turnover_krw INTEGER, mktcap_krw INTEGER, list_shares INTEGER,
            state TEXT NOT NULL, adj_factor REAL NOT NULL DEFAULT 1.0,
            adj_open REAL, adj_high REAL, adj_low REAL, adj_close REAL,
            PRIMARY KEY (symbol, day)
        );
        CREATE TABLE symbols_meta (
            symbol TEXT PRIMARY KEY, market TEXT NOT NULL, name TEXT,
            first_seen_day TEXT, last_seen_day TEXT, listed_date TEXT,
            is_delisted INTEGER NOT NULL DEFAULT 0, ever_managed INTEGER NOT NULL DEFAULT 0,
            corp_code TEXT, is_financial INTEGER NOT NULL DEFAULT 0,
            sector_code TEXT, sector_name TEXT, updated_at TEXT NOT NULL
        );
        CREATE TABLE index_ohlcv (
            day TEXT NOT NULL, index_code TEXT NOT NULL, open REAL, high REAL, low REAL,
            close REAL, volume INTEGER, source TEXT NOT NULL, PRIMARY KEY (index_code, day)
        );
        CREATE TABLE investor_flow_pit (
            symbol TEXT NOT NULL, day TEXT NOT NULL,
            foreign_net_qty INTEGER, foreign_net_krw INTEGER,
            inst_net_qty INTEGER, inst_net_krw INTEGER,
            retail_net_qty INTEGER, retail_net_krw INTEGER,
            source TEXT NOT NULL, PRIMARY KEY (symbol, day)
        );
        CREATE TABLE ingest_checkpoints (
            task_key TEXT PRIMARY KEY, status TEXT NOT NULL,
            row_count INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL, detail TEXT
        );
        """
    )
    conn.commit()
    conn.close()


class V27ManagementPolicyTests(unittest.TestCase):
    def test_management_policy_fail_closed_on_order_authorized_true(self) -> None:
        bad = {
            "order_authorized": True,
            "management_policy": {
                "entry_gap_filter": {"status": "PROMOTED", "enabled": True, "max_gap_up_pct": 2.5},
            },
        }
        pol = get_management_policy(bad)
        self.assertFalse(pol["entry_gap_filter"]["enabled"])
        self.assertEqual(pol["active_rules"], [])

    def test_entry_gap_guard_m1(self) -> None:
        pol = get_management_policy({
            "order_authorized": False,
            "management_policy": {
                "entry_gap_filter": {"status": "PROMOTED", "enabled": True, "max_gap_up_pct": 2.5},
            },
        })
        self.assertTrue(evaluate_entry_gap_guard(10000.0, 10250.0, management_policy=pol)["allowed"])
        blocked = evaluate_entry_gap_guard(10000.0, 10300.0, management_policy=pol)
        self.assertFalse(blocked["allowed"])
        self.assertIn("gap_up_3.00pct_exceeds_2.5pct", blocked["reason"])

    def test_market_gear_and_loss_streak_helpers(self) -> None:
        pol = get_management_policy({
            "order_authorized": False,
            "management_policy": {
                "market_exposure_gear": {"status": "PROMOTED", "enabled": True, "caution_mult": 0.5},
                "loss_streak_decay": {"status": "PROMOTED", "enabled": True, "threshold_k": 2, "multiplier": 0.5},
            },
        })
        self.assertEqual(
            evaluate_market_exposure_gear(
                ks11_close=2600, ks11_sma20=2550, ks11_sma60=2500, ks11_ret1d_pct=0.5, breadth_ratio=0.55,
                management_policy=pol,
            )["multiplier"],
            1.0,
        )
        self.assertEqual(
            evaluate_market_exposure_gear(
                ks11_close=2520, ks11_sma20=2550, ks11_sma60=2500, ks11_ret1d_pct=-0.3, breadth_ratio=0.40,
                management_policy=pol,
            )["multiplier"],
            0.5,
        )
        self.assertEqual(
            evaluate_market_exposure_gear(
                ks11_close=2400, ks11_sma20=2500, ks11_sma60=2550, ks11_ret1d_pct=-1.0, breadth_ratio=0.30,
                management_policy=pol,
            )["multiplier"],
            0.0,
        )
        self.assertEqual(evaluate_loss_streak_multiplier(1, management_policy=pol)["multiplier"], 1.0)
        self.assertEqual(evaluate_loss_streak_multiplier(2, management_policy=pol)["multiplier"], 0.5)

    def test_structural_levels_include_m1_gap_cap(self) -> None:
        pol = get_management_policy({
            "order_authorized": False,
            "management_policy": {
                "entry_gap_filter": {"status": "PROMOTED", "enabled": True, "max_gap_up_pct": 2.5},
                "partial_tp1": {"status": "PROMOTED", "enabled": True, "tp1_r": 2.5, "partial_frac": 0.5},
                "time_stop": {"status": "PROMOTED", "enabled": True, "bars": 10},
            },
        })
        lvl = compute_structural_levels(_make_bars(), 10000.0, management_policy=pol)
        self.assertEqual(lvl["max_entry_gap_pct"], 2.5)
        self.assertGreaterEqual(lvl["cancel_above_open_krw"], 10250)
        self.assertGreater(lvl["partial_tp1_krw"], lvl["entry_cap_krw"])
        self.assertEqual(lvl["time_stop_bars"], 10)

    def test_report_builder_renders_korean_management_lines(self) -> None:
        card = build_executive_pre_open_card(
            {"day": "2026-12-29", "observed_at": "2026-12-29T08:30:00+09:00", "account": {"cash_krw": 5_000_000}},
            scan_result={
                "promoted": [{
                    "symbol": "005930",
                    "name": "삼성전자",
                    "close_krw": 70000,
                    "change_pct": 1.2,
                    "routing_risk_cap_r": 1.0,
                    "primary_strategy_id": "SWING_IB2_PIVOT+weekly_mtf+ks11_sma60",
                    "structural_levels": {
                        "entry_cap_krw": 70700,
                        "protect_stop_krw": 67000,
                        "target_1_krw": 79900,
                        "cancel_above_open_krw": 71800,
                        "stop_pct": -4.3,
                        "target_pct": 14.1,
                    },
                }],
                "management_context": {
                    "entry_gap_filter": {"enabled": True, "max_gap_up_pct": 2.5},
                    "market_gear": {"m5_enabled": False},
                    "loss_streak": {"active": False},
                },
            },
        )
        self.assertIn("2.5% 초과 갭상승 시 취소", card["html_text"])
        self.assertIn("71,800", card["html_text"])

        draft = build_plan_draft_card({
            "symbol": "005930",
            "name": "삼성전자",
            "real_cash_krw": 5_000_000,
            "entry_cap_krw": 70700,
            "protect_stop_krw": 67000,
            "target_1_krw": 79900,
            "cancel_above_open_krw": 71800,
        })
        self.assertIn("아침 갭 상한", draft["html_text"])
        self.assertIn("71,800원", draft["html_text"])


class V27UxStateAndPipelineTests(unittest.TestCase):
    def test_loss_streak_persistence_and_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)
            self.assertEqual(ux_state.get_recent_loss_streak(store)["consecutive_losses"], 0)
            ux_state.record_closed_trade_outcome(store, symbol="005930", day_iso="2026-12-22", pnl_pct=-2.1)
            ux_state.record_closed_trade_outcome(store, symbol="000660", day_iso="2026-12-23", pnl_pct=-1.4)
            self.assertEqual(ux_state.get_recent_loss_streak(store)["consecutive_losses"], 2)
            ux_state.record_closed_trade_outcome(store, symbol="005380", day_iso="2026-12-24", pnl_pct=3.5)
            self.assertEqual(ux_state.get_recent_loss_streak(store)["consecutive_losses"], 0)

    def test_intraday_over_gap_cancel_alert(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)
            ux_state.save_frozen_plan_record(store, "2026-12-29", {
                "symbol": "005930",
                "day": "2026-12-28",
                "entry_cap_krw": 70700,
                "protect_stop_krw": 67000,
                "cancel_above_open_krw": 71800,
            })

            def _fake_sock(_sock, payload):
                op = payload.get("op")
                if op == "calendar_day":
                    return {"status": "ok", "market_open_day": True, "opnd_yn": "Y"}
                if op == "quote":
                    return {"status": "ok", "price_krw": 73000, "change_pct": 4.2, "volume": 1000, "vi_cls_code": "0"}
                if op == "daily_fills":
                    return {"status": "ok", "response": {"output1": [], "output2": {}}}
                return {"status": "ok", "response": {"output1": [], "output2": [{}]}}

            with patch.object(daily_pipeline, "now", return_value="2026-12-29T09:10:00+09:00"):
                rep = daily_pipeline.run_intraday_check(
                    store, "2026-12-29", symbols=["005930"], socket_caller=_fake_sock, notify=False,
                )
            kinds = [a["kind"] for a in rep["detected_alerts"]]
            self.assertIn("over_gap_cancel", kinds)


class V27PitDailyUpdaterTests(unittest.TestCase):
    def test_holiday_silent_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "pit.sqlite3"
            _init_pit_db(db)
            res = pit_daily_updater.run_daily_pit_update(
                day_iso="2027-01-02",  # Saturday
                pit_db_path=db,
                store=Path(tmp) / "daily",
                socket_caller=lambda _s, _p: {"status": "unavailable"},
            )
            self.assertEqual(res["status"], "market_closed_silent")
            self.assertTrue(res["holiday_silent"])
            self.assertFalse(res["order_authorized"])

    def test_daily_upsert_and_top_n_plus_held_union(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            db = tmp_p / "pit.sqlite3"
            store = tmp_p / "daily"
            _init_pit_db(db)

            # Seed pre_open.json with a watch/promoted symbol outside top-1
            pre_dir = store / "daily" / "2026-12-30"
            pre_dir.mkdir(parents=True)
            (pre_dir / "pre_open.json").write_text(json.dumps({"symbols": ["005380"]}), encoding="utf-8")

            class _FakeInputs:
                @staticmethod
                def krx_daily_rows(market, _day, _key):
                    if market == "KOSPI":
                        return [
                            {"ISU_SRT_CD": "005930", "ISU_NM": "삼성전자", "TDD_OPNPRC": "70000", "TDD_HGPRC": "71000",
                             "TDD_LWPRC": "69500", "TDD_CLSPRC": "70500", "ACC_TRDVOL": "100000", "ACC_TRDVAL": "7000000000",
                             "CMPPREVDD_PRC": "500", "FLUC_RT": "0.71", "MKTCAP": "400000000000000", "LIST_SHRS": "5900000000"},
                            {"ISU_SRT_CD": "005380", "ISU_NM": "현대차", "TDD_OPNPRC": "200000", "TDD_HGPRC": "205000",
                             "TDD_LWPRC": "199000", "TDD_CLSPRC": "203000", "ACC_TRDVOL": "1000", "ACC_TRDVAL": "200000000",
                             "CMPPREVDD_PRC": "3000", "FLUC_RT": "1.50", "MKTCAP": "40000000000000", "LIST_SHRS": "200000000"},
                        ]
                    return []

            def _fake_sock(_sock, payload):
                op = payload.get("op")
                if op == "calendar_day":
                    return {"status": "ok", "market_open_day": True, "opnd_yn": "Y"}
                if op == "index_snapshot":
                    code = payload.get("code")
                    return {"status": "ok", "index_level": 5250.0 if code == "0001" else 900.0, "volume": 100000}
                if op == "balance":
                    return {"status": "ok", "response": {"output1": [{"pdno": "000660"}], "output2": [{}]}}
                return {"status": "unavailable"}

            fetched_syms: list[str] = []

            def _fake_flow(sym: str, day_iso: str):
                fetched_syms.append(sym)
                return [(sym, day_iso, 100, 7050000, 50, 3525000, -150, -10575000, "test_flow")]

            with patch.dict("os.environ", {"KRX_API_KEY": "dummy_test_key"}):
                res = pit_daily_updater.run_daily_pit_update(
                    day_iso="2026-12-30",
                    pit_db_path=db,
                    store=store,
                    env_file=None,
                    top_n=1,
                    inputs_mod=_FakeInputs(),
                    socket_caller=_fake_sock,
                    flow_fetcher=_fake_flow,
                    ml_scorer=lambda d: {"status": "ok", "day": d},
                    pause_s=0.0,
                )

            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["ohlcv_rows"], 2)
            self.assertEqual(res["index_rows"], 2)
            self.assertEqual(set(fetched_syms), {"005930", "005380", "000660"})
            self.assertFalse(res["order_authorized"])

            conn = sqlite3.connect(str(db))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM daily_ohlcv WHERE day='2026-12-30'").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM index_ohlcv WHERE day='2026-12-30'").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM investor_flow_pit WHERE day='2026-12-30'").fetchone()[0], 3)
            self.assertEqual(conn.execute("SELECT status FROM ingest_checkpoints WHERE task_key='daily_pit_update:2026-12-30'").fetchone()[0], "ok")
            conn.close()


if __name__ == "__main__":
    unittest.main()
