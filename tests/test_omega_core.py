"""Unit tests for Investment OS Omega pure-stdlib core modules."""

from __future__ import annotations

from decimal import Decimal
import hashlib
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from runtime.ops.delivery import DeliveryQueue
from runtime.core import ledger as approval_ledger
from runtime.core import kis_contract
from runtime.core import mnf_cli as mnf
from runtime.core import strategy_engine
from runtime.core import telemetry
from runtime.core import mnf_operations as mnf_ops
from runtime.core import journal
from lab.scenarios.data import write


class ApprovalLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = Path(self._tmp.name) / "approvals.sqlite3"
        self.secret = b"test-omega-secret-key-2026"
        self.plan_sha = hashlib.sha256(b"plan-v1").hexdigest()

    def _signed_approval(self) -> str:
        draft = approval_ledger.create_draft(
            self.db_path,
            {
                "scenario_id": "scn-1",
                "version": "1",
                "plan_sha256": self.plan_sha,
                "symbol": "005930",
                "side": "buy",
                "entry_day": "2026-11-02",
                "max_quantity": 20,
                "limit_price": "70000",
                "stop_loss": "65000",
                "take_profit": "85000",
                "expires_at": "2026-11-02T15:30:00+09:00",
            },
            at="2026-11-02T08:30:00+09:00",
        )
        aid = draft["approval_id"]
        approval_ledger.validate_draft(self.db_path, aid, at="2026-11-02T08:40:00+09:00")
        signed = approval_ledger.sign_approval(
            self.db_path, aid, self.secret, approved_by="CIO", at="2026-11-02T08:45:00+09:00"
        )
        self.assertFalse(signed["order_authorized"])
        return aid

    def test_lifecycle_consume_expiry_revoke_kill_switch_and_tamper(self) -> None:
        aid = self._signed_approval()
        base_intent = {
            "client_id": "c-1",
            "approval_id": aid,
            "symbol": "005930",
            "side": "buy",
            "plan_sha256": self.plan_sha,
            "quantity": 12,
            "price_krw": 70000,
        }
        ok1 = approval_ledger.authorize_execution_intent(
            self.db_path, self.secret, base_intent, at="2026-11-02T10:00:00+09:00", consume=True
        )
        self.assertTrue(ok1["authorized"])
        self.assertEqual(ok1["remaining_quantity"], 8)
        self.assertFalse(ok1["order_authorized"])

        # Remaining 8 allowed, 9 blocked
        over = approval_ledger.authorize_execution_intent(
            self.db_path, self.secret, {**base_intent, "client_id": "c-2", "quantity": 9},
            at="2026-11-02T10:05:00+09:00",
        )
        self.assertFalse(over["authorized"])
        self.assertEqual(over["reason"], "max_quantity_exceeded")

        # Expired blocked
        exp = approval_ledger.authorize_execution_intent(
            self.db_path, self.secret, {**base_intent, "client_id": "c-3", "quantity": 5},
            at="2026-11-02T15:30:00+09:00",
        )
        self.assertFalse(exp["authorized"])
        self.assertEqual(exp["reason"], "approval_expired")

        # Kill switch global blocks and release restores check
        approval_ledger.engage_kill_switch(
            self.db_path, scope="global", reason="halt", actor="CIO", at="2026-11-02T10:10:00+09:00"
        )
        killed = approval_ledger.authorize_execution_intent(
            self.db_path, self.secret, {**base_intent, "quantity": 5}, at="2026-11-02T10:11:00+09:00"
        )
        self.assertFalse(killed["authorized"])
        self.assertIn("kill_switch_active", killed["reason"])
        approval_ledger.release_kill_switch(
            self.db_path, scope="global", reason="clear", actor="CIO", at="2026-11-02T10:12:00+09:00"
        )

        # Direct SQLite column tamper caught cleanly by verify_chain
        with sqlite3.connect(self.db_path) as db:
            db.execute("UPDATE approvals SET max_quantity = 100 WHERE approval_id = ?", (aid,))
            db.commit()
        chain = approval_ledger.verify_chain(self.db_path, self.secret)
        self.assertFalse(chain["valid"])
        tampered = approval_ledger.authorize_execution_intent(
            self.db_path, self.secret, {**base_intent, "quantity": 5}, at="2026-11-02T10:15:00+09:00"
        )
        self.assertFalse(tampered["authorized"])
        self.assertTrue(tampered["reason"].startswith("ledger_integrity_failed"))


class KISContractTests(unittest.TestCase):
    def test_request_builders_match_official_tr_and_krx_exchange(self) -> None:
        buy = kis_contract.build_cash_order_request("12345678", "01", side="buy", symbol="005930", quantity=5, price_krw=70000)
        sell = kis_contract.build_cash_order_request("12345678", "01", side="sell", symbol="005930", quantity=5, price_krw=70000)
        cancel = kis_contract.build_cancel_request("12345678", "01", org_branch="00100", org_order_no="0001", quantity=5)
        fills = kis_contract.build_daily_fills_request("12345678", "01", start_date="20261102", end_date="20261102")
        bal = kis_contract.build_balance_request("12345678", "01")

        self.assertEqual(buy["headers"]["tr_id"], "TTTC0012U")
        self.assertEqual(sell["headers"]["tr_id"], "TTTC0011U")
        self.assertEqual(cancel["headers"]["tr_id"], "TTTC0013U")
        self.assertEqual(fills["headers"]["tr_id"], "TTTC0081R")
        self.assertEqual(bal["headers"]["tr_id"], "TTTC8434R")
        for req in (buy, sell, cancel):
            self.assertEqual(req["body"]["EXCG_ID_DVSN_CD"], "KRX")
            self.assertFalse(req["order_authorized"])
        self.assertEqual(fills["params"]["EXCG_ID_DVSN_CD"], "KRX")

    def test_buy_rejected_without_approval_ledger_and_idempotent_replay(self) -> None:
        calls = []

        def fake_transport(req):
            calls.append(req)
            if req["method"] == "POST":
                return {"rt_cd": "0", "output": {"ODNO": "001", "KRX_FWDG_ORD_ORGNO": "01"}}
            return {"rt_cd": "0", "tr_cont": "D", "output1": []}

        ex_no_db = kis_contract.KISContractExecutor(fake_transport, "12345678", "01")
        denied = ex_no_db.submit_order(
            {"client_id": "x1", "symbol": "005930", "side": "buy", "quantity": 1, "price_krw": 70000, "plan_sha256": "a" * 64},
            at="2026-11-02T10:00:00+09:00",
        )
        self.assertEqual(denied["status"], "rejected_by_approval_gate")
        self.assertEqual(len(calls), 0)

        # Explicit non-approval sell protection exit sends once and replays idempotently
        ex_sell = kis_contract.KISContractExecutor(fake_transport, "12345678", "01")
        s1 = ex_sell.submit_order(
            {"client_id": "sell-1", "symbol": "005930", "side": "sell", "quantity": 5, "price_krw": 68000, "plan_sha256": "a" * 64},
            at="2026-11-02T10:05:00+09:00",
        )
        s2 = ex_sell.submit_order(
            {"client_id": "sell-1", "symbol": "005930", "side": "sell", "quantity": 5, "price_krw": 68000, "plan_sha256": "a" * 64},
            at="2026-11-02T10:06:00+09:00",
        )
        self.assertEqual(s1["status"], "accepted")
        self.assertTrue(s2["idempotent_replay"])
        self.assertEqual(len(calls), 1)


class StrategyEngineTests(unittest.TestCase):
    def test_trend_warmup_equality_and_rs_and_mr_and_taa(self) -> None:
        warm = strategy_engine.evaluate_trend_regime([100] * 10, ma_period=20)
        self.assertEqual(warm["regime"], "warmup")
        self.assertEqual(warm["target_exposure"], "0.00")

        # Equality policy retains prior_regime='uptrend'
        flat = [100] * 20
        tied = strategy_engine.evaluate_trend_regime(flat, ma_period=20, prior_regime="uptrend")
        self.assertEqual(tied["regime"], "uptrend")

        # RS deterministic ordering
        rs = strategy_engine.rank_relative_strength(
            {"005930": [100, 120], "000660": [100, 120], "035420": [100, 95]},
            [100, 105],
            lookback=1,
            top_k=2,
        )
        self.assertEqual(rs["selected"], ["000660", "005930"])

        # MR blocks immediately after trend exit even when deeply oversold
        falling = [10000 - i * 300 for i in range(20)]
        blocked = strategy_engine.evaluate_mean_reversion(falling, bars_since_trend_exit=2, trend_exit_cooldown_bars=5)
        self.assertEqual(blocked["signal"], "blocked_after_trend_exit")
        self.assertFalse(blocked["eligible"])
        allowed = strategy_engine.evaluate_mean_reversion(falling, bars_since_trend_exit=6, trend_exit_cooldown_bars=5)
        self.assertEqual(allowed["signal"], "oversold_candidate")
        self.assertTrue(allowed["eligible"])

        # Vol targeting scales down high vol vs low vol
        low_v = strategy_engine.compute_volatility_target_weight([Decimal("0.002") if i % 2 == 0 else Decimal("-0.001") for i in range(25)])
        high_v = strategy_engine.compute_volatility_target_weight([Decimal("0.04") if i % 2 == 0 else Decimal("-0.035") for i in range(25)])
        self.assertGreater(Decimal(low_v["target_weight"]), Decimal(high_v["target_weight"]))

        # TAA exit conflict suppresses buy on same symbol & Grade B maintains 30% cash floor
        taa = strategy_engine.resolve_portfolio_allocation(
            [
                {"symbol": "005930", "kind": "protection_exit"},
                {"symbol": "005930", "kind": "new_entry", "weight": "0.25"},
                {"symbol": "000660", "kind": "new_entry", "weight": "0.50"},
                {"symbol": "035420", "kind": "new_entry", "weight": "0.50"},
            ],
            regime_grade="B",
        )
        self.assertEqual(Decimal(taa["target_cash_weight"]), Decimal("0.3000"))
        self.assertEqual(taa["suppressed"][0]["reason"], "conflict_suppressed_by_exit")
        self.assertFalse(taa["order_authorized"])


class TelemetryTests(unittest.TestCase):
    def test_computes_kpis_counterfactuals_and_delivery_noise(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            day = "2026-11-02"
            now_ts = "2026-11-02T20:00:00+09:00"
            with patch.object(journal, "now", return_value="2026-10-30T17:00:00+09:00"), patch.object(mnf_ops, "now", return_value=now_ts):
                doc = root / "d.md"
                doc.write_text("# cand-v1\n\ntest manual_required\n", encoding="utf-8")
                ref = journal.freeze(root, "cand", 1, doc, "2026-11-10T15:30:00+09:00")
                mnf_ops.freeze(root, {
                    "mode": "synthetic",
                    "session": {
                        "date": day,
                        "venue": "KRX",
                        "source": "sim",
                        "previous_close": "2026-10-30T15:30:00+09:00",
                        "open": "2026-11-02T09:00:00+09:00",
                        "close": "2026-11-02T15:30:00+09:00",
                    },
                    "evidence": {"source": "sim", "at": "2026-10-30T18:00:00+09:00", "available_at": "2026-10-30T18:00:00+09:00", "finality": "final"},
                    "prepared_by": "cio",
                    "market": {"permission": "allowed", "groups": ["반도체"], "context": "상승"},
                    "sectors": "반도체",
                    "holdings": [],
                    "candidates": [{"symbol": "005930", "scenario": {"id": "cand", "version": 1, "plan_sha256": ref["plan_sha256"]},
                                    "role": "observe", "group": "반도체", "reason": "관찰", "next_check": "종가", "requires_attention": True}],
                    "watchlist_limit": 2,
                    "prohibitions": ["추격 금지"],
                    "entry": None,
                    "no_entry_reason": "관찰",
                })
                mnf_ops.record(root, day, "post_close", {
                    **{k: "ok" for k in mnf_ops.POST_CLOSE},
                    "evidence": {"source": "cio", "at": "2026-11-02T16:00:00+09:00", "available_at": "2026-11-02T16:00:00+09:00", "finality": "final"},
                    "checks": {},
                    "held_decisions": {},
                    "actions": [{"symbol": "005930", "reported_action": "현금", "reason": "규율 위반 예시", "adherence": "deviation", "error_codes": ["R1"]}],
                    "metrics": {"minutes": 45, "missed_checks": 0, "intraday_interventions": 1, "plan_deviations": 1},
                })
                mnf_ops.record(root, day, "outcome", {
                    "evidence": {"source": "cio", "at": "2026-11-02T17:00:00+09:00", "available_at": "2026-11-02T17:00:00+09:00", "finality": "final"},
                    "summary": "outcome",
                    "blocked_candidates": [
                        {"symbol": "000660", "hypothetical_r": "-1.50"},
                        {"symbol": "035420", "hypothetical_r": "0.50"},
                    ],
                })
            q = DeliveryQueue(root / "delivery.sqlite3")
            q.enqueue("k1", "999", f"{day} · test")
            kpis = telemetry.compute_operational_kpis(root, chat_id="999")
            self.assertEqual(kpis["sessions_total"], 1)
            self.assertEqual(kpis["survival_violation_count"], 1)
            self.assertEqual(kpis["blocked_trade_counterfactual"]["saved_loss_r"], "1.50")
            self.assertEqual(kpis["blocked_trade_counterfactual"]["missed_winner_r"], "0.50")
            self.assertIn("survival_violations_present", kpis["overhead_alarms"])
            self.assertIn("review_minutes_exceeded", kpis["overhead_alarms"])
            self.assertFalse(kpis["order_authorized"])

    def test_cli_telemetry_and_strategy_eval_read_only(self) -> None:
        from contextlib import redirect_stdout
        from io import StringIO
        import json
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec = root / "taa.json"
            write(spec, {
                "regime_grade": "B",
                "signals": [
                    {"symbol": "005930", "kind": "new_entry", "weight": "0.50"},
                    {"symbol": "000660", "kind": "new_entry", "weight": "0.50"},
                ],
            })
            with redirect_stdout(StringIO()) as out_t:
                self.assertEqual(mnf.main(["--store", str(root), "telemetry"]), 0)
            res_t = json.loads(out_t.getvalue())
            self.assertEqual(res_t["sessions_total"], 0)
            self.assertFalse(res_t["order_authorized"])

            with redirect_stdout(StringIO()) as out_s:
                self.assertEqual(mnf.main(["--store", str(root), "strategy-eval", str(spec)]), 0)
            res_s = json.loads(out_s.getvalue())
            self.assertEqual(res_s["target_cash_weight"], "0.3000")
            self.assertFalse(res_s["order_authorized"])


if __name__ == "__main__":
    unittest.main()
