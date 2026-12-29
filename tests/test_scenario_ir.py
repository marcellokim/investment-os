"""Unit tests for Executable Scenario IR, Mandate/Reservation ledger v2, lockouts, and CLI."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from runtime.core import ledger as approval_ledger
from runtime.core import mnf_cli as mnf
from runtime.core import mnf_rules
from runtime.core import scenario_ir
from tests.test_mnf_patterns import _make_bars_from_closes

SECRET = b"test-secret-key-at-least-32-bytes-long!"


def _sample_ir() -> dict:
    return {
        "schema_version": "1.0",
        "scenario_id": "swing-leader-v1",
        "version": "1.0.0",
        "hypothesis": "주도 업종 내 눌림목 재상승 스윙",
        "invalidation_clause": "20일선 이탈 후 종가 회복 실패",
        "expires_at": "2027-01-15T15:30:00+09:00",
        "patterns": ["P01", "P02", "P03"],
        "enabled_patterns": ["P01", "P02"],
    }


class ScenarioIrAndLedgerV2Test(unittest.TestCase):
    def test_ir_validation_and_four_targets(self) -> None:
        ir = scenario_ir.validate_ir(_sample_ir())
        self.assertEqual(len(ir["ir_sha256"]), 64)
        self.assertFalse(ir["order_authorized"])
        self.assertEqual(ir["risk_profile"]["risk_per_trade_pct"], "1.50")

        # Target 1: Quant compiler
        q = scenario_ir.compile_to_quant(ir)
        self.assertEqual(q["ir_sha256"], ir["ir_sha256"])
        self.assertFalse(q["execution"]["signal_bar_close_same_bar_fill"])
        self.assertTrue(q["execution"]["enforce_krx_ticks"])
        self.assertFalse(q["order_authorized"])

        # Target 2: Live detector (identical causal execution)
        det = scenario_ir.compile_to_live_detector(ir)
        c_p01 = [10000 + i * 100 for i in range(25)] + [12400, 12200, 12000, 11850, 12150]
        bars = _make_bars_from_closes(c_p01)
        bars[-1] = {**bars[-1], "open": 11900, "high": 12200, "low": 11850, "close": 12180, "volume": 130_000}
        out = det(bars, gate_payload={"fresh": True, "stop_new_risk": False, "market_ok": True,
                                      "strategy_ok": True, "schedule_ok": True, "sector_ok": True,
                                      "liquidity_ok": True, "invalidation_clear": True, "daily_structure_ok": True,
                                      "entry_in_range": True, "cancel_clear": True, "exit_defined": True,
                                      "gap_plan_defined": True, "entry": 12180, "invalidation": 11800,
                                      "estimated_cost": 25, "modeled_slippage": 20, "risk_budget": 150000,
                                      "exposure_cap_qty": 200, "liquidity_cap_qty": 200})
        self.assertIn("P01", out["matched_patterns"])
        self.assertEqual(out["gate_result"]["decision"], "REVIEW_NEW_RISK")
        self.assertFalse(out["order_authorized"])

        # Target 3: Execution plan (KRX tick alignment + G06 + exploratory 0.25R)
        ex_std = scenario_ir.compile_to_execution_plan(
            ir, symbol="005930", entry_krw=50013, invalidation_krw=48507,
            target_krw=54999, stress_exit_krw=48000, equity_krw=10_000_000,
        )
        self.assertEqual(ex_std["prices_krw"]["entry"], 50000)
        self.assertEqual(ex_std["prices_krw"]["invalidation"], 48500)
        self.assertEqual(ex_std["effective_risk_budget_krw"], 150000)
        self.assertEqual(ex_std["status"], "sized")
        self.assertFalse(ex_std["order_authorized"])

        ex_exp = scenario_ir.compile_to_execution_plan(
            ir, symbol="005930", entry_krw=50000, invalidation_krw=48500,
            target_krw=55000, stress_exit_krw=48000, equity_krw=10_000_000, exploratory=True,
        )
        self.assertEqual(ex_exp["effective_risk_budget_krw"], 37500)
        self.assertLess(ex_exp["quantity"], ex_std["quantity"])

        # Target 4: Attribution -> lesson & backlog
        attr = scenario_ir.compile_to_attribution(
            ir, {"trade_id": "t-1", "symbol": "005930", "realized_r": "-0.8", "rule_gap": True, "summary": "missing tick filter"}
        )
        self.assertEqual(attr["bucket"], "rule_gap")
        self.assertIsNotNone(attr["backlog_candidate"])
        self.assertFalse(attr["order_authorized"])

    def test_mnf_rules_aggressive_policy_and_tick_enforcement(self) -> None:
        krw_pol = mnf_rules.resolve_krw_risk_policy(20_000_000)
        self.assertEqual(krw_pol["risk_budget_krw"], 300_000)
        self.assertEqual(krw_pol["exploratory_risk_budget_krw"], 75_000)
        self.assertEqual(krw_pol["max_exploratory_open_risk_krw"], 300_000)
        self.assertEqual(krw_pol["max_portfolio_open_risk_krw"], 1_800_000)
        self.assertEqual(krw_pol["daily_loss_limit_krw"], 900_000)
        self.assertEqual(krw_pol["weekly_loss_limit_krw"], 1_800_000)
        self.assertFalse(krw_pol["order_authorized"])

        with self.assertRaises(ValueError):
            mnf_rules.size_long_plan({
                "trigger": "50013", "cap": "50100", "protect": "48500", "target": "55000", "stress_exit": "48000",
                "cost_per_unit": "50", "risk_budget": "150000", "max_position_value": "2500000",
                "max_total_exposure": "10000000", "enforce_krx_tick": True,
            })

        summary = mnf_rules.portfolio_risk_summary(
            [{"group": "semi", "open_risk_krw": 100000, "exposure_krw": 1000000, "exploratory": True}],
            policy=krw_pol,
            weekly_loss_krw="1900000",
        )
        self.assertTrue(summary["circuit_breaker"]["same_day_hard_lockout"])
        self.assertIn("weekly_loss_limit_reached", summary["circuit_breaker"]["reasons"])

    def test_ledger_v2_mandate_reservations_lockout_and_tamper_detection(self) -> None:
        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "ledger.sqlite3"
            ir = scenario_ir.validate_ir(_sample_ir())
            m = approval_ledger.create_mandate(
                db,
                {
                    "strategy_id": ir["scenario_id"],
                    "ir_sha256": ir["ir_sha256"],
                    "allowed_patterns": ["P01", "P02"],
                    "risk_profile": ir["risk_profile"],
                    "equity_krw": 10_000_000,
                    "max_open_risk_krw": 300_000,
                    "max_exploratory_open_risk_krw": 150_000,
                    "max_total_exposure_krw": 10_000_000,
                    "expires_at": "2027-01-15T15:30:00+09:00",
                },
                at="2026-12-28T08:00:00+09:00",
            )
            signed = approval_ledger.sign_mandate(db, m["mandate_id"], SECRET, approved_by="cio", at="2026-12-28T08:10:00+09:00")
            self.assertEqual(signed["state"], "approved")

            # Authorize buy matching mandate
            ok = approval_ledger.authorize_mandate_intent(
                db, SECRET,
                {"mandate_id": m["mandate_id"], "ir_sha256": ir["ir_sha256"], "symbol": "005930", "side": "buy", "pattern_id": "P01"},
                at="2026-12-28T09:10:00+09:00",
            )
            self.assertTrue(ok["authorized"])
            self.assertFalse(ok["order_authorized"])

            # Disallowed pattern rejected
            bad_pat = approval_ledger.authorize_mandate_intent(
                db, SECRET,
                {"mandate_id": m["mandate_id"], "ir_sha256": ir["ir_sha256"], "symbol": "005930", "side": "buy", "pattern_id": "P08"},
                at="2026-12-28T09:10:00+09:00",
            )
            self.assertFalse(bad_pat["authorized"])

            # Batch score allocation: tie -> CIO, higher score -> allocated first, overflow -> deferred
            alloc = approval_ledger.allocate_candidates_by_policy(
                db, m["mandate_id"],
                [
                    {"symbol": "005930", "score": "9.0", "open_risk_krw": 150_000, "exposure_krw": 2_000_000},
                    {"symbol": "000660", "score": "7.0", "open_risk_krw": 150_000, "exposure_krw": 2_000_000},
                    {"symbol": "005380", "score": "6.0", "open_risk_krw": 150_000, "exposure_krw": 2_000_000},
                    {"symbol": "000270", "score": "5.0", "open_risk_krw": 50_000, "exposure_krw": 500_000, "requires_cio_judgment": True},
                    {"symbol": "035420", "score": "8.0", "open_risk_krw": 50_000, "exposure_krw": 500_000},
                    {"symbol": "035720", "score": "8.0", "open_risk_krw": 50_000, "exposure_krw": 500_000},
                ],
                mode="batch_score",
                at="2026-12-28T09:15:00+09:00",
                expires_at="2026-12-28T15:30:00+09:00",
            )
            self.assertEqual([c["symbol"] for c in alloc["allocated"]], ["005930", "000660"])
            self.assertEqual([c["symbol"] for c in alloc["deferred"]], ["005380"])
            self.assertEqual({c["symbol"] for c in alloc["cio_selection_required"]}, {"000270", "035420", "035720"})

            # Same-day irreversible lockout blocks new buy while allowing protective sell!
            approval_ledger.engage_session_lockout(
                db, trading_day="2026-12-28", reason="daily_-3r", actor="engine", at="2026-12-28T10:00:00+09:00"
            )
            self.assertTrue(approval_ledger.is_locked_out(db, trading_day="2026-12-28")["locked"])
            blocked_buy = approval_ledger.authorize_mandate_intent(
                db, SECRET,
                {"mandate_id": m["mandate_id"], "ir_sha256": ir["ir_sha256"], "symbol": "005930", "side": "buy", "pattern_id": "P01"},
                at="2026-12-28T10:05:00+09:00",
            )
            self.assertFalse(blocked_buy["authorized"])
            allowed_sell = approval_ledger.authorize_mandate_intent(
                db, SECRET,
                {"mandate_id": m["mandate_id"], "ir_sha256": ir["ir_sha256"], "symbol": "005930", "side": "sell", "pattern_id": "P01"},
                at="2026-12-28T10:05:00+09:00",
            )
            self.assertTrue(allowed_sell["authorized"])
            with self.assertRaises(approval_ledger.HardLockoutError):
                approval_ledger.release_session_lockout(
                    db, trading_day="2026-12-28", current_day="2026-12-28", reason="override", actor="cio", at="2026-12-28T11:00:00+09:00"
                )
            approval_ledger.release_session_lockout(
                db, trading_day="2026-12-28", current_day="2026-12-29", reason="next_day", actor="system", at="2026-12-29T08:00:00+09:00"
            )
            self.assertFalse(approval_ledger.is_locked_out(db, trading_day="2026-12-28")["locked"])

            # Chain intact before tampering
            self.assertTrue(approval_ledger.verify_chain(db, SECRET)["valid"])

            # Direct DB tamper on budget_reservations MUST be detected!
            con = sqlite3.connect(db)
            con.execute("UPDATE budget_reservations SET open_risk_krw = 1")
            con.commit()
            con.close()
            tampered = approval_ledger.verify_chain(db, SECRET)
            self.assertFalse(tampered["valid"])
            self.assertIn("tampered_reservation", tampered["reason"])

    def test_intraday_readonly_guard_and_mnf_cli_commands(self) -> None:
        with self.assertRaises(approval_ledger.IntradayReadOnlyError):
            approval_ledger.assert_strategy_write_allowed("2026-12-28T10:30:00+09:00", market_open_day=True)
        # Off-hours allowed
        approval_ledger.assert_strategy_write_allowed("2026-12-28T16:00:00+09:00", market_open_day=True)

        with TemporaryDirectory() as tmp:
            ir_path = Path(tmp) / "ir.json"
            ir_path.write_text(json.dumps(_sample_ir()), encoding="utf-8")
            self.assertEqual(mnf.main(["--store", tmp, "validate-ir", str(ir_path)]), 0)


if __name__ == "__main__":
    unittest.main()
