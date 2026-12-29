"""Unit tests covering all 8 AlgoLab KIS blindspots sealed in Milestone 2."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from research import kis_contract
from research.scenarios import fills
from research.verify.ablation import run_l5_ablation


def _ok_wire(req):
    if req["method"] == "POST":
        return {"rt_cd": "0", "output": {"ODNO": "000123", "KRX_FWDG_ORD_ORGNO": "00100"}}
    return {"rt_cd": "0", "tr_cont": "D", "output1": []}


class AlgoLabBlindspotsTest(unittest.TestCase):
    def test_blindspot_1_krx_tick_and_limit_only_enforced(self) -> None:
        with self.assertRaises(kis_contract.ContractViolationError):
            kis_contract.build_cash_order_request(
                "12345678", "01", side="buy", symbol="005930", quantity=1, price_krw=50013
            )
        with self.assertRaises(kis_contract.ContractViolationError):
            kis_contract.build_cash_order_request(
                "12345678", "01", side="buy", symbol="005930", quantity=1, price_krw=50000, order_type="01"
            )
        ok = kis_contract.build_cash_order_request(
            "12345678", "01", side="buy", symbol="005930", quantity=1, price_krw=50000, order_type="00"
        )
        self.assertEqual(ok["body"]["ORD_DVSN"], "00")
        self.assertFalse(ok["order_authorized"])

    def test_blindspot_2_vi_and_daily_price_limits_and_fill_lock(self) -> None:
        ex = kis_contract.KISContractExecutor(_ok_wire, "12345678", "01", require_approval_for_buy=False)
        vi = ex.submit_order(
            {"client_id": "vi-1", "symbol": "005930", "side": "buy", "quantity": 1, "price_krw": 50000},
            at="2026-12-28T10:00:00+09:00",
            market_context={"vi_cls_code": "01"},
        )
        self.assertEqual(vi["reason"], "vi_active")
        # Live KIS returns vi_cls_code="N" when VI is inactive
        vi_inactive = ex.submit_order(
            {"client_id": "vi-n-ok", "symbol": "005930", "side": "buy", "quantity": 1, "price_krw": 50000},
            at="2026-12-28T10:00:00+09:00",
            market_context={"vi_cls_code": "N"},
        )
        self.assertEqual(vi_inactive["status"], "accepted")
        ex.transport_log.clear()
        over = ex.submit_order(
            {"client_id": "lim-1", "symbol": "005930", "side": "buy", "quantity": 1, "price_krw": 70000},
            at="2026-12-28T10:00:00+09:00",
            market_context={"prev_close_krw": 50000},
        )
        self.assertEqual(over["reason"], "price_outside_daily_limit")
        locked = ex.submit_order(
            {"client_id": "lim-2", "symbol": "005930", "side": "buy", "quantity": 1, "price_krw": 65000},
            at="2026-12-28T10:00:00+09:00",
            market_context={"prev_close_krw": 50000, "at_upper_limit": True},
        )
        self.assertEqual(locked["reason"], "upper_limit_locked")
        self.assertEqual(len(ex.transport_log), 0)

        self.assertTrue(fills.is_price_limit_locked({"high": 13000, "low": 13000}, 10000, side="buy"))
        self.assertFalse(fills.is_price_limit_locked({"high": 13000, "low": 12500}, 10000, side="buy"))
        self.assertTrue(fills.is_price_limit_locked({"high": 7000, "low": 7000}, 10000, side="sell"))

    def test_blindspot_4_sqlite_persistence_single_instance_lock_and_scr44(self) -> None:
        with TemporaryDirectory() as tmp:
            state_db = Path(tmp) / "state.sqlite3"
            calls = []

            def crash_wire(req):
                calls.append(req["method"])
                if req["method"] == "POST":
                    raise TimeoutError("drop")
                return {"rt_cd": "0", "tr_cont": "D", "output1": []}

            with kis_contract.KISContractExecutor(
                crash_wire, "12345678", "01", state_db=state_db, require_approval_for_buy=False
            ) as ex1:
                with self.assertRaises(kis_contract.SingleInstanceLockError):
                    kis_contract.KISContractExecutor(crash_wire, "12345678", "01", state_db=state_db)
                r = ex1.submit_order(
                    {"client_id": "crash-1", "symbol": "005930", "side": "buy", "quantity": 3, "price_krw": 50000},
                    at="2026-12-28T10:00:00+09:00",
                )
                self.assertEqual(r["status"], "uncertain_pending_reconcile")

            # Restart: persisted uncertain intent + boot_reconcile_required must block new submissions
            with kis_contract.KISContractExecutor(
                _ok_wire, "12345678", "01", state_db=state_db, require_approval_for_buy=False
            ) as ex2:
                self.assertTrue(ex2.boot_reconcile_required)
                self.assertIn("crash-1", ex2.uncertain_intents)
                with self.assertRaises(kis_contract.ReconciliationRequiredError):
                    ex2.submit_order(
                        {"client_id": "after-1", "symbol": "005930", "side": "buy", "quantity": 1, "price_krw": 50000},
                        at="2026-12-28T10:05:00+09:00",
                    )
                rec = ex2.reconcile_account("20261228", "20261228", at="2026-12-28T10:06:00+09:00")
                self.assertTrue(rec["reconciled"])
                self.assertFalse(ex2.boot_reconcile_required)

                # Now place order and verify SCR-44 open_order_reserved_qty & can_close_trade
                acc = ex2.submit_order(
                    {"client_id": "open-1", "symbol": "005930", "side": "buy", "quantity": 4, "price_krw": 50000},
                    at="2026-12-28T10:07:00+09:00",
                )
                self.assertEqual(acc["status"], "accepted")
                self.assertEqual(ex2.open_order_reserved_qty("005930"), 4)
                self.assertFalse(ex2.can_close_trade("005930")["allowed"])

                canceled = ex2.cancel_session_open_orders(at="2026-12-28T15:15:00+09:00")
                self.assertEqual(canceled["count"], 1)

    def test_blindspot_7_krx_session_blocking(self) -> None:
        ex = kis_contract.KISContractExecutor(
            _ok_wire, "12345678", "01", require_approval_for_buy=False, enforce_krx_session=True
        )
        for ts, expected in (
            ("2026-12-28T08:40:00+09:00", "session_phase_blocked:open_auction"),
            ("2026-12-28T15:25:00+09:00", "session_phase_blocked:close_auction"),
            ("2026-12-28T16:10:00+09:00", "session_phase_blocked:after_hours"),
        ):
            res = ex.submit_order(
                {"client_id": f"sess-{ts}", "symbol": "005930", "side": "buy", "quantity": 1, "price_krw": 50000},
                at=ts,
            )
            self.assertEqual(res["reason"], expected)
        self.assertEqual(len(ex.transport_log), 0)

    def test_blindspot_5_ablation_start_date_sensitivity_and_ex_top2(self) -> None:
        l5 = run_l5_ablation()
        self.assertEqual(l5["status"], "PASS")
        self.assertIn("start_date_sensitivity", l5)
        for regime in ("bull_trend", "sector_rotation"):
            sds = l5["start_date_sensitivity"][regime]
            self.assertEqual(sds["offsets"], [0, 5, 10, 15, 20])
            self.assertIn("spread_pp", sds)
        sample = l5["ablation_matrix"]["bull_trend"]["S5_full_omega_taa"]
        self.assertIn("ex_top2_return_pct", sample)
        self.assertIn("outlier_dependency_ratio", sample)

    def test_live_kis_tttc0081r_cancel_semantics_rmn_qty(self) -> None:
        """Replay real KIS TTTC0081R cancel shape: parent keeps cncl_cfrm_qty=0 with rmn_qty=0."""
        def cancel_wire(req):
            if req["path"] == kis_contract.ENDPOINT_DAILY_CCLD:
                return {
                    "rt_cd": "0",
                    "tr_cont": "D",
                    "output1": [
                        {
                            "odno": "0007432100",
                            "orgn_odno": "0006621100",
                            "ord_gno_brno": "91257",
                            "sll_buy_dvsn_cd": "02",
                            "sll_buy_dvsn_cd_name": "매수취소*",
                            "pdno": "005880",
                            "ord_qty": "1",
                            "tot_ccld_qty": "0",
                            "cncl_cfrm_qty": "0",
                            "rmn_qty": "0",
                        },
                        {
                            "odno": "0006621100",
                            "orgn_odno": "",
                            "ord_gno_brno": "91257",
                            "sll_buy_dvsn_cd": "02",
                            "sll_buy_dvsn_cd_name": "현금매수",
                            "pdno": "005880",
                            "ord_qty": "1",
                            "tot_ccld_qty": "0",
                            "cncl_cfrm_qty": "0",
                            "rmn_qty": "0",
                        },
                    ],
                }
            return {"rt_cd": "0", "tr_cont": "D", "output1": []}

        ex = kis_contract.KISContractExecutor(cancel_wire, "12345678", "01", require_approval_for_buy=False)
        rec = ex.reconcile_account("20261229", "20261229", at="2026-12-29T10:42:00+09:00")
        self.assertEqual(rec["orders"]["0006621100"]["active"], 0)
        self.assertEqual(rec["orders"]["0006621100"]["canceled"], 1)
        self.assertEqual(rec["orders"]["0007432100"]["active"], 0)
        self.assertTrue(rec["orders"]["0007432100"]["is_cancel_order"])
        self.assertEqual(ex.open_order_reserved_qty("005880"), 0)
        self.assertTrue(ex.can_close_trade("005880")["allowed"])
        self.assertEqual(rec["untracked_orders"], ["0006621100"])


if __name__ == "__main__":
    unittest.main()
