"""Offline unit tests for Investment OS v2.4 (KIS extended read, VTS exec, LightGBM, investor flow, 3-panel chart, Lightweight Charts HTML)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import unittest

from lab.scenarios import kis_pykis_client
from lab.verify.security_gate import run_l6_security_gate
from runtime.analysis import pit_reader
from runtime.broker import kis_exec_mcp, kis_quote_check
from runtime.ops import chart_renderer, ml_ranker_bridge


class V24EcosystemTests(unittest.TestCase):
    def test_lightgbm_47_native_loads_via_bundled_libgomp_without_sudo(self) -> None:
        venv_py = ml_ranker_bridge.DEFAULT_VENV_PYTHON
        venv_lib = ml_ranker_bridge.DEFAULT_VENV_LIB
        if not venv_py.is_file():
            self.skipTest("scenario-venv not installed")
        env = dict(os.environ)
        env["LD_LIBRARY_PATH"] = f"{venv_lib}:{env.get('LD_LIBRARY_PATH', '')}".strip(":")
        cp = subprocess.run(
            [str(venv_py), "-c", "import lightgbm as lgb; print(lgb.__version__)"],
            env=env, capture_output=True, text=True, timeout=15, check=False,
        )
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertTrue(cp.stdout.strip().startswith("4."))

    def test_kis_extended_investor_flow_parsers_and_no_order_flag(self) -> None:
        sample = [
            {
                "stck_bsop_date": "20261229",
                "stck_clpr": "179100",
                "prsn_ntby_qty": "-1000",
                "frgn_ntby_qty": "600",
                "orgn_ntby_qty": "400",
                "frgn_ntby_tr_pbmn": "107460000",
                "orgn_ntby_tr_pbmn": "71640000",
                "prsn_ntby_tr_pbmn": "-179100000",
            }
        ]
        by_day, ordered = kis_quote_check._parse_investor_flow_rows(sample)
        self.assertIn("20261229", by_day)
        self.assertEqual(ordered[0]["date"], "2026-12-29")
        self.assertEqual(ordered[0]["foreign_net_qty"], 600)
        self.assertEqual(ordered[0]["institution_net_qty"], 400)

    def test_vts_paper_executor_blocks_live_host_and_fails_closed_without_creds(self) -> None:
        with TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("", encoding="utf-8")
            env.chmod(0o600)

            with self.assertRaises(kis_exec_mcp.LiveHostForbiddenError):
                kis_exec_mcp.VTSPaperExecutor(env_path=env, host="openapi.koreainvestment.com")

            ex = kis_exec_mcp.VTSPaperExecutor(env_path=env)
            res = ex.submit_order({"symbol": "005930", "side": "buy", "quantity": 1, "price_krw": 70000}, at="2026-12-31T10:00:00+09:00")
            self.assertEqual(res["status"], "vts_credentials_not_configured")
            self.assertTrue(res["vts_paper_only"])
            self.assertFalse(res["live_order_authorized"])
            self.assertFalse(res["order_authorized"])
            self.assertTrue(kis_exec_mcp.LIVE_NETWORK_BLOCKED)

    def test_pykis_client_package_installed_and_read_only(self) -> None:
        st = kis_pykis_client.PyKisResearchClient.package_status()
        self.assertFalse(st["order_authorized"])
        if ml_ranker_bridge.DEFAULT_VENV_PYTHON.is_file():
            cp = subprocess.run(
                [str(ml_ranker_bridge.DEFAULT_VENV_PYTHON), "-c", "import pykis; print(pykis.__version__)"],
                capture_output=True, text=True, timeout=15, check=False,
            )
            self.assertEqual(cp.returncode, 0, cp.stderr)

    def test_pit_reader_investor_flow_and_ml_score_zero_lookahead(self) -> None:
        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "pit.sqlite3"
            conn = sqlite3.connect(str(db))
            conn.row_factory = sqlite3.Row
            conn.execute(
                """CREATE TABLE investor_flow_pit (
                    symbol TEXT, day TEXT, foreign_net_qty INT, foreign_net_krw INT,
                    inst_net_qty INT, inst_net_krw INT, retail_net_qty INT, retail_net_krw INT, source TEXT
                )"""
            )
            conn.execute(
                """CREATE TABLE ml_rank_scores (
                    day TEXT, symbol TEXT, score REAL, percentile REAL, decile INT, overheated_warn INT, model_version TEXT
                )"""
            )
            conn.executemany(
                "INSERT INTO investor_flow_pit VALUES (?,?,?,?,?,?,?,?,?)",
                [
                    ("005930", "2026-12-28", 10, 1000, 5, 500, -15, -1500, "test"),
                    ("005930", "2026-12-29", 20, 2000, 10, 1000, -30, -3000, "test"),
                    ("005930", "2026-12-30", 99, 9999, 99, 9999, -198, -19998, "future"),
                ],
            )
            conn.executemany(
                "INSERT INTO ml_rank_scores VALUES (?,?,?,?,?,?,?)",
                [
                    ("2026-12-29", "005930", 0.5, 82.0, 9, 0, "lgbm_ranker_v24"),
                    ("2026-12-30", "005930", 9.9, 99.0, 10, 0, "lgbm_ranker_v24"),
                ],
            )
            conn.commit()

            flows = pit_reader.load_investor_flow_as_of(conn, "005930", "2026-12-29", lookback=10)
            self.assertEqual([r["day"] for r in flows], ["2026-12-28", "2026-12-29"])
            score = pit_reader.load_ml_score_as_of(conn, "005930", "2026-12-29")
            self.assertEqual(score["day"], "2026-12-29")
            self.assertEqual(score["percentile"], 82.0)
            conn.close()

    def test_chart_renderer_3panel_png_and_lightweight_charts_html(self) -> None:
        if not pit_reader.DEFAULT_PIT_DB.is_file():
            self.skipTest("PIT DB missing")
        with TemporaryDirectory() as tmp:
            png_out = Path(tmp) / "005930_3p.png"
            html_out = Path(tmp) / "005930.html"
            res_png = chart_renderer.render_symbol_chart_png("005930", png_out, cutoff_day="2026-12-29")
            self.assertTrue(png_out.is_file())
            self.assertEqual(res_png["status"], "ok")
            self.assertIn(res_png.get("panel3_mode"), {"investor_flow", "rsi14"})
            self.assertFalse(res_png["order_authorized"])

            res_html = chart_renderer.render_interactive_chart_html("005930", html_out, cutoff_day="2026-12-29")
            self.assertEqual(res_html["status"], "ok")
            txt = html_out.read_text(encoding="utf-8")
            self.assertIn("LightweightCharts", txt)
            self.assertIn("Apache-2.0", txt)
            self.assertIn("order_authorized: false", txt)

    def test_l6_security_gate_passes_with_vts_only_kis_exec(self) -> None:
        res = run_l6_security_gate()
        self.assertEqual(res["status"], "PASS", json.dumps(res["failures"], ensure_ascii=False))
        self.assertTrue(res["redlines"]["no_secrets_or_trading_mcp_exposed"])
        self.assertFalse(res["order_authorized"])

    def test_vts_kill_switch_blocks_invos_ux_vts_order_and_narrow_mcp(self) -> None:
        import importlib.util
        from hashlib import sha256
        from runtime.core import ledger as approval_ledger
        from runtime.ops import ux_state

        plugin_path = Path(__file__).resolve().parents[1] / "runtime" / "hermes" / "profile" / "plugins" / "invos-ux" / "__init__.py"
        spec = importlib.util.spec_from_file_location("invos_ux_v24_test", plugin_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = root / ".local" / "daily"
            backlog = root / "backlog"
            env_file = root / ".env"
            env_file.write_text(
                "KIS_VTS_APP_KEY=dummy-key\n"
                "KIS_VTS_APP_SECRET=dummy-secret\n"
                "KIS_VTS_CANO=50000000\n"
                "KIS_VTS_ACNT_PRDT_CD=01\n",
                encoding="utf-8",
            )
            env_file.chmod(0o600)

            rec = ux_state.register_pending_action(
                store,
                kind="plan_freeze",
                symbol="005930",
                payload={
                    "symbol": "005930",
                    "research_qty": 1,
                    "entry_cap_krw": 70000,
                    "stop_price_krw": 66000,
                    "target_price_krw": 78000,
                },
            )
            aid = rec["action_id"]

            # 1) Engage global kill-switch via Telegram callback
            kill_res = mod._dispatch_callback_sync(
                "invos:vts_kill:global",
                chat_id="12345",
                repo_root=root,
                store=store,
                backlog_root=backlog,
                env_path=env_file,
            )
            self.assertFalse(kill_res["order_authorized"])
            self.assertIn("킬스위치", kill_res["reply_html"])

            # 2) Subsequent invos:vts_order MUST be blocked by approval_ledger BEFORE any network call
            ord_res = mod._dispatch_callback_sync(
                f"invos:vts_order:{aid}",
                chat_id="12345",
                repo_root=root,
                store=store,
                backlog_root=backlog,
                env_path=env_file,
            )
            self.assertEqual(ord_res.get("status"), "rejected_by_approval_gate")
            self.assertIn("kill_switch_active", ord_res.get("reason", ""))
            self.assertFalse(ord_res["order_authorized"])

            # 3) NarrowExecutionController + VTSPaperExecutor with kill-switch active makes 0 opener calls
            calls = []

            def forbid_opener(*args, **kwargs):
                calls.append(args)
                raise AssertionError("network opener MUST NOT be called when kill-switch is active")

            ledger_db = root / ".local" / "vts" / "approval_ledger.sqlite3"
            secret_key = (root / ".local" / "vts" / "ledger.key").read_bytes()
            at_iso = ux_state.now()
            plan_sha = sha256(b"direct-vts-test").hexdigest()
            draft = approval_ledger.create_draft(
                ledger_db,
                {
                    "scenario_id": "vts-kill-direct",
                    "version": "1",
                    "plan_sha256": plan_sha,
                    "symbol": "005930",
                    "side": "buy",
                    "entry_day": at_iso[:10],
                    "max_quantity": 1,
                    "limit_price": "70000",
                    "stop_loss": "66000",
                    "take_profit": "78000",
                    "expires_at": "2099-12-31T15:30:00+09:00",
                },
                at=at_iso,
            )
            approval_ledger.validate_draft(ledger_db, draft["approval_id"], at=at_iso)
            approval_ledger.sign_approval(ledger_db, draft["approval_id"], secret_key, approved_by="cio", at=at_iso)
            ex = kis_exec_mcp.VTSPaperExecutor(
                env_path=env_file, opener=forbid_opener, approval_db=ledger_db, approval_secret=secret_key
            )
            ctrl = kis_exec_mcp.NarrowExecutionController(ledger_db, secret_key, ex)
            blocked = ctrl.submit_approved_intent(draft["approval_id"], plan_sha, "ev-kill", at=at_iso)
            self.assertEqual(blocked["status"], "rejected_by_approval_gate")
            self.assertIn("kill_switch_active", blocked["reason"])
            self.assertEqual(calls, [])
            self.assertFalse(blocked["order_authorized"])

    def test_calibrated_registry_v25_integrity(self) -> None:
        reg_path = Path(__file__).resolve().parents[1] / "runtime" / "analysis" / "calibrated_registry.json"
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
        self.assertTrue(str(reg["version"]).startswith("v2.5"))
        self.assertFalse(reg["order_authorized"])
        ml_meta = reg["summary"]["ml_ranker_v25"]
        self.assertEqual(ml_meta["model_version"], "lgbm_reg_v25")
        self.assertTrue(ml_meta["survivorship_free"])
        self.assertGreater(float(ml_meta["oos_rank_ic"]), 0.10)
        self.assertGreater(float(ml_meta["oos_nw_tstat"]), 20.0)
        self.assertEqual(ml_meta["positive_folds"], "9/9")
        rev = reg["features"]["flow_ml.SWING_TREND_REVERSAL+mtf+ks11+flow_buy5d"]
        self.assertEqual(rev["authority"], "REPORT_ONLY")
        self.assertEqual(rev["status"], "CANDIDATE_FLOW_CAVEAT")
        self.assertIn("survivorship", rev["caveat"])
        v25_t32 = reg["features"]["v25_10y.T32+weekly_mtf+ks11_sma60"]
        self.assertTrue(v25_t32["oos_passed"])
        self.assertEqual(v25_t32["authority"], "routing_025r_10r")

    def test_daily_scanner_ml_bot25_veto_and_ks11_gate(self) -> None:
        from unittest.mock import patch
        from runtime.analysis import daily_scanner

        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "pit.sqlite3"
            conn = sqlite3.connect(str(db))
            conn.executescript(
                """
                CREATE TABLE symbols_meta (
                    symbol TEXT PRIMARY KEY, name TEXT, market TEXT, sector_name TEXT,
                    is_delisted INT DEFAULT 0, ever_managed INT DEFAULT 0
                );
                CREATE TABLE daily_ohlcv (
                    day TEXT, symbol TEXT, open REAL, high REAL, low REAL, close REAL,
                    volume INT, turnover_krw REAL, state TEXT DEFAULT 'traded'
                );
                CREATE TABLE index_ohlcv (day TEXT, index_code TEXT, close REAL);
                CREATE TABLE ml_rank_scores (
                    day TEXT, symbol TEXT, score REAL, percentile REAL, decile INT,
                    overheated_warn INT, model_version TEXT
                );
                """
            )
            conn.executemany(
                "INSERT INTO symbols_meta VALUES (?,?,?,?,0,0)",
                [
                    ("000001", "HOLD_LOW", "KOSPI", "전기·전자"),
                    ("000002", "VETO_LOW", "KOSPI", "전기·전자"),
                    ("000003", "PASS_HIGH", "KOSPI", "전기·전자"),
                ],
            )
            for d in ("2026-12-28", "2026-12-29"):
                for sym in ("000001", "000002", "000003"):
                    conn.execute(
                        "INSERT INTO daily_ohlcv VALUES (?,?,?,?,?,?,?,?, 'traded')",
                        (d, sym, 10000, 10200, 9900, 10100, 100000, 50_000_000_000),
                    )
            conn.executemany(
                "INSERT INTO ml_rank_scores VALUES (?,?,?,?,?,?,?)",
                [
                    ("2026-12-29", "000001", -0.5, 12.0, 2, 1, "lgbm_reg_v25"),
                    ("2026-12-29", "000002", -0.4, 18.0, 2, 1, "lgbm_reg_v25"),
                    ("2026-12-29", "000003", 0.6, 85.0, 9, 0, "lgbm_reg_v25"),
                ],
            )
            conn.commit()
            conn.close()

            class _FakeRes:
                def __init__(self, d):
                    self._d = d
                def to_dict(self):
                    return self._d

            with (
                patch.object(daily_scanner, "analyze_market_regime_from_pit", return_value=_FakeRes({"verdict": "NEUTRAL"})),
                patch.object(daily_scanner, "analyze_symbol_fundamentals_from_pit", return_value=_FakeRes({"verdict": "PASS"})),
                patch.object(
                    daily_scanner,
                    "analyze_symbol_technicals_from_pit",
                    return_value=_FakeRes({"verdict": "PASS", "evidence": {"routing_promoted_ids": ["T32+weekly_mtf"], "mtf_3role": {"status": "ALIGNED", "higher_tf_weekly": "UP"}}}),
                ),
            ):
                scan = daily_scanner.scan_daily_universe("2026-12-29", held_symbols=["000001"], pit_db_path=db)

            self.assertEqual([h["symbol"] for h in scan["holdings"]], ["000001"])
            self.assertTrue(scan["holdings"][0]["ml_rank"]["overheated_warn"])
            self.assertEqual([p["symbol"] for p in scan["promoted"]], ["000003"])
            self.assertEqual(scan["ml_vetoed_count"], 1)
            self.assertEqual(scan["ml_vetoed"][0]["symbol"], "000002")
            self.assertFalse(scan["ks11_bear_gate"]["active"])
            self.assertFalse(scan["order_authorized"])

    def test_ml_benchmark_newey_west_and_purge_embargo(self) -> None:
        import math
        from lab.scenarios import ml_model_benchmark as mb

        # Positively autocorrelated positive AR(1) series -> NW HAC t-stat MUST be strictly smaller than naive IID t-stat
        import random

        rng = random.Random(42)
        seq = []
        val = 0.0
        for _ in range(400):
            val = 0.8 * val + rng.gauss(0.0, 1.0)
            seq.append(val + 0.5)
        mean = sum(seq) / len(seq)
        sd = math.sqrt(sum((x - mean) ** 2 for x in seq) / len(seq))
        naive_t = mean / (sd / math.sqrt(len(seq)))
        nw_t = mb.newey_west_tstat(seq, max_lag=5)
        self.assertGreater(nw_t, 0.0)
        self.assertLess(nw_t, naive_t)

        # Bonferroni multiple-testing adjustment penalizes p-value
        p_raw = mb.bonferroni_pvalue(2.2, n_trials=1)
        p_adj = mb.bonferroni_pvalue(2.2, n_trials=6)
        self.assertGreaterEqual(p_adj, p_raw)
        self.assertLessEqual(p_adj, 1.0)

        # Expanding folds enforce strict purge + embargo gap (>= 21 trading days)
        synth_days = []
        for yr in (2022, 2023, 2024, 2025, 2026):
            for mo in range(1, 13):
                for d in range(1, 22):
                    synth_days.append(f"{yr}-{mo:02d}-{d:02d}")
        folds = mb.build_expanding_folds(synth_days)
        self.assertEqual([f["year"] for f in folds], [2023, 2024, 2025, 2026])
        for f in folds:
            self.assertGreaterEqual(f["test_start"] - f["train_idxs"][-1], mb.TOTAL_GAP_BARS)
            self.assertGreaterEqual(f["gap_bars"], 21)

        # 10-year synthetic calendar (2017..2026) -> 9 expanding folds (2018..2026), every gap >= 21
        synth_10y = []
        for yr in range(2017, 2027):
            for mo in range(1, 13):
                for d in range(1, 22):
                    synth_10y.append(f"{yr}-{mo:02d}-{d:02d}")
        folds_10y = mb.build_expanding_folds(synth_10y, test_years=tuple(range(2018, 2027)))
        self.assertEqual([f["year"] for f in folds_10y], list(range(2018, 2027)))
        for f in folds_10y:
            self.assertGreaterEqual(f["test_start"] - f["train_idxs"][-1], mb.TOTAL_GAP_BARS)
            self.assertGreaterEqual(f["gap_bars"], 21)
