"""Tests for the Autonomous 7-Layer Self-Verification Lab and redline enforcement."""

from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from research import mnf_prep
from research.verify import (
    REDLINE_NAMES,
    evaluate_scorecard,
    run_l1_invariants,
    run_l2_pit_audit,
    run_l3_flight_sim,
    run_l4_kis_wire_sim,
    run_l5_ablation,
    run_l6_security_gate,
    run_l7_quant_qlib_lean,
    run_l8_ecosystem_integration,
    run_l9_ir_parity_and_algolab,
    run_self_verify,
)
from research.verify.__main__ import main as cli_main


class SelfVerifyLabTests(unittest.TestCase):
    def test_individual_layers_l1_to_l6_pass_cleanly(self) -> None:
        l1 = run_l1_invariants()
        self.assertEqual(l1["status"], "PASS", l1.get("failures"))
        self.assertGreaterEqual(l1["cases_run"], 250)
        self.assertFalse(l1["order_authorized"])

        l2 = run_l2_pit_audit()
        self.assertEqual(l2["status"], "PASS", l2.get("failures"))
        self.assertTrue(l2["redlines"]["zero_lookahead_leakage"])
        self.assertFalse(l2["order_authorized"])

        l3 = run_l3_flight_sim()
        self.assertEqual(l3["status"], "PASS", l3.get("failures"))
        self.assertFalse(l3["order_authorized"])

        l4 = run_l4_kis_wire_sim()
        self.assertEqual(l4["status"], "PASS", l4.get("failures"))
        self.assertEqual(l4["scenarios_run"], 8)
        self.assertFalse(l4["order_authorized"])

        l5 = run_l5_ablation()
        self.assertEqual(l5["status"], "PASS", l5.get("failures"))
        self.assertGreater(float(l5["bear_crash_mdd_reduction_pp"]), 0.0)
        self.assertFalse(l5["order_authorized"])

        l6 = run_l6_security_gate()
        self.assertEqual(l6["status"], "PASS", l6.get("failures"))
        self.assertFalse(l6["order_authorized"])

    def test_full_scorecard_certification_and_atomic_reports(self) -> None:
        with TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "self-verify-out"
            scorecard = run_self_verify(write_report=True, output_dir=out_dir)
            self.assertEqual(scorecard["overall_status"], "PASS", scorecard)
            self.assertEqual(scorecard["redline_failures"], [])
            self.assertEqual(scorecard["layer_failures"], [])
            self.assertFalse(scorecard["order_authorized"])
            for rname in REDLINE_NAMES:
                self.assertIs(scorecard["redlines"][rname], True, rname)

            m_map = {row["milestone"]: row["status"] for row in scorecard["milestones"]}
            self.assertEqual(m_map["M1_wsl_single_session"], "OFFLINE_CERTIFIED")
            self.assertEqual(m_map["M2_wsl_multi_day_and_review"], "OFFLINE_CERTIFIED")
            self.assertEqual(m_map["M3_sqlite_fake_broker_reconcile"], "OFFLINE_CERTIFIED")
            self.assertEqual(m_map["M7_small_live_cycle"], "BLOCKED_BY_CIO_GATE_F_REQUIRED")

            json_file = out_dir / "latest.json"
            md_file = out_dir / "latest.md"
            self.assertTrue(json_file.is_file())
            self.assertTrue(md_file.is_file())
            self.assertEqual(stat.S_IMODE(out_dir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(json_file.stat().st_mode), 0o600)
            loaded = json.loads(json_file.read_text(encoding="utf-8"))
            self.assertEqual(loaded["overall_status"], "PASS")

    def test_negative_redline_violation_triggers_hard_fail(self) -> None:
        all_true = {name: True for name in REDLINE_NAMES}
        poisoned_layers = {
            "L1": {"status": "PASS", "order_authorized": False, "redlines": all_true},
            "L2": {
                "status": "PASS",
                "order_authorized": False,
                "redlines": {"zero_lookahead_leakage": False},
            },
        }
        sc = evaluate_scorecard(poisoned_layers, require_all_redlines=True)
        self.assertEqual(sc["overall_status"], "FAIL")
        self.assertIn("zero_lookahead_leakage", sc["redline_failures"])
        self.assertFalse(sc["order_authorized"])

        with redirect_stdout(StringIO()) as buf, patch("research.verify.__main__.run_self_verify", return_value=sc):
            rc = cli_main(["--json", "--no-write"])
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(buf.getvalue())["overall_status"], "FAIL")

    def test_screen_symbols_pit_ignores_future_bars_and_count(self) -> None:
        from datetime import date, timedelta
        days = []
        d = date(2026, 7, 1)
        while len(days) < 35:
            if d.weekday() < 5:
                days.append(d.strftime("%Y%m%d"))
            d += timedelta(days=1)
        s_rows = [f"{k},{50000+i*100},{50500+i*100},{49500+i*100},{50200+i*100},200000" for i, k in enumerate(days)]
        i_rows = [f"{k},2500.00,2510.00,2490.00,2505.00,1000000" for k in days]
        through_k = days[24]
        through_iso = f"{through_k[:4]}-{through_k[4:6]}-{through_k[6:8]}"
        clean = mnf_prep.screen_symbols(
            lambda _q: {"status": "ok", "stock_csv": "\n".join(s_rows[:25]) + "\n", "kospi_csv": "\n".join(i_rows[:25]) + "\n"},
            ["005930"],
            through_date=through_iso,
            clock=lambda: f"{through_iso}T16:00:00+09:00",
        )
        with_future = mnf_prep.screen_symbols(
            lambda _q: {"status": "ok", "stock_csv": "\n".join(s_rows) + "\n", "kospi_csv": "\n".join(i_rows) + "\n"},
            ["005930"],
            through_date=through_iso,
            clock=lambda: f"{through_iso}T16:00:00+09:00",
        )
        self.assertEqual(clean, with_future)
        self.assertEqual(clean["candidates"][0]["bars"], 25)

    def test_l7_quant_gate_no_docker_and_deep_redline(self) -> None:
        l7 = run_l7_quant_qlib_lean(run_lean_docker=False)
        self.assertEqual(l7["status"], "PASS", l7.get("failures"))
        self.assertFalse(l7["order_authorized"])
        self.assertTrue(l7["redlines"]["zero_lookahead_leakage"])
        self.assertTrue(l7["redlines"]["qlib_lean_cross_verified"])
        self.assertEqual(l7["versions"]["pyqlib"], "0.9.7")
        self.assertEqual(l7["versions"]["lightgbm"], "4.7.0")

        all_true = {name: True for name in REDLINE_NAMES}
        poisoned_deep = {
            "L1": {"status": "PASS", "order_authorized": False, "redlines": all_true},
            "L7": {
                "status": "PASS",
                "order_authorized": False,
                "redlines": {"qlib_lean_cross_verified": False},
            },
        }
        sc = evaluate_scorecard(poisoned_deep, require_all_redlines=True)
        self.assertEqual(sc["overall_status"], "FAIL")
        self.assertIn("qlib_lean_cross_verified", sc["redline_failures"])

    def test_l8_ecosystem_gate_and_deep_redline(self) -> None:
        l8 = run_l8_ecosystem_integration(include_live_probes=False)
        self.assertEqual(l8["status"], "PASS", l8.get("failures"))
        self.assertGreaterEqual(l8["checks_run"], 6)
        self.assertFalse(l8["order_authorized"])
        self.assertTrue(l8["redlines"]["ecosystem_integrations_verified"])

        all_true = {name: True for name in REDLINE_NAMES}
        poisoned_l8 = {
            "L1": {"status": "PASS", "order_authorized": False, "redlines": all_true},
            "L8": {
                "status": "PASS",
                "order_authorized": False,
                "redlines": {"ecosystem_integrations_verified": False},
            },
        }
        sc = evaluate_scorecard(poisoned_l8, require_all_redlines=True)
        self.assertEqual(sc["overall_status"], "FAIL")
        self.assertIn("ecosystem_integrations_verified", sc["redline_failures"])

    def test_l9_parity_and_algolab_gate_and_deep_redline(self) -> None:
        l9 = run_l9_ir_parity_and_algolab()
        self.assertEqual(l9["status"], "PASS", l9.get("failures"))
        self.assertEqual(l9["checks_run"], 6)
        self.assertTrue(l9["redlines"]["ir_parity_and_algolab_verified"])
        self.assertFalse(l9["order_authorized"])

        all_true = {name: True for name in REDLINE_NAMES}
        poisoned_l9 = {
            "L1": {"status": "PASS", "order_authorized": False, "redlines": all_true},
            "L9": {
                "status": "PASS",
                "order_authorized": False,
                "redlines": {"ir_parity_and_algolab_verified": False},
            },
        }
        sc = evaluate_scorecard(poisoned_l9, require_all_redlines=True)
        self.assertEqual(sc["overall_status"], "FAIL")
        self.assertIn("ir_parity_and_algolab_verified", sc["redline_failures"])


if __name__ == "__main__":
    unittest.main()
