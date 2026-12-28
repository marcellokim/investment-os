"""Offline tests for Narrow Execution MCP (`ops/kis_exec_mcp.py`) and Gate D/F-dev `ExecService`."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ops import kis_exec_mcp, kis_exec_service
from research import approval_ledger, kis_contract, scenario_ir

SECRET = b"test-narrow-mcp-secret-key-2026!"


class NarrowExecMcpAndServiceTest(unittest.TestCase):
    def test_narrow_mcp_approval_and_mandate_and_injection_blocked(self) -> None:
        with TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "ledger.sqlite3"
            calls = []

            def fake_wire(req):
                calls.append(req)
                if req["method"] == "POST":
                    return {"rt_cd": "0", "output": {"ODNO": f"0099{len(calls)}", "KRX_FWDG_ORD_ORGNO": "00100"}}
                return {"rt_cd": "0", "tr_cont": "D", "output1": []}

            plan_sha = sha256(b"plan-xyz").hexdigest()
            draft = approval_ledger.create_draft(
                ledger,
                {
                    "scenario_id": "s1",
                    "version": "1",
                    "plan_sha256": plan_sha,
                    "symbol": "005930",
                    "side": "buy",
                    "entry_day": "2026-12-28",
                    "max_quantity": 2,
                    "limit_price": "50000",
                    "stop_loss": "48000",
                    "take_profit": "55000",
                    "expires_at": "2026-12-28T15:30:00+09:00",
                },
                at="2026-12-28T08:00:00+09:00",
            )
            aid = draft["approval_id"]
            approval_ledger.validate_draft(ledger, aid, at="2026-12-28T08:10:00+09:00")
            approval_ledger.sign_approval(ledger, aid, SECRET, approved_by="cio", at="2026-12-28T08:15:00+09:00")

            ex = kis_contract.KISContractExecutor(fake_wire, "12345678", "01", approval_db=ledger, approval_secret=SECRET)
            ctrl = kis_exec_mcp.NarrowExecutionController(ledger, SECRET, ex)

            # Prompt-injection attempt supplying arbitrary symbol/qty/price MUST fail with 0 transport calls!
            inj = ctrl.submit_approved_intent(
                aid, plan_sha, "ev-0", at="2026-12-28T10:00:00+09:00", symbol="000660", quantity=100, price_krw=1000
            )
            self.assertEqual(inj["status"], "rejected_by_narrow_mcp")
            self.assertEqual(len(calls), 0)

            # Legitimate HMAC reference-only submit succeeds strictly using ledger values
            ok = ctrl.submit_approved_intent(aid, plan_sha, "ev-1", at="2026-12-28T10:01:00+09:00")
            self.assertEqual(ok["status"], "accepted")
            self.assertEqual(calls[0]["body"]["PDNO"], "005930")
            self.assertEqual(calls[0]["body"]["ORD_QTY"], "2")
            self.assertFalse(ok["order_authorized"])

            # Mandate + reservation path
            ir = scenario_ir.validate_ir({
                "schema_version": "1.0",
                "scenario_id": "mandate-test",
                "hypothesis": "test",
                "invalidation_clause": "inval",
                "expires_at": "2027-01-30T15:30:00+09:00",
                "patterns": ["P01"],
            })
            m = approval_ledger.create_mandate(
                ledger,
                {
                    "strategy_id": ir["scenario_id"],
                    "ir_sha256": ir["ir_sha256"],
                    "allowed_patterns": ["P01"],
                    "risk_profile": ir["risk_profile"],
                    "equity_krw": 10_000_000,
                    "max_open_risk_krw": 500_000,
                    "max_exploratory_open_risk_krw": 150_000,
                    "max_total_exposure_krw": 10_000_000,
                    "expires_at": "2027-01-30T15:30:00+09:00",
                },
                at="2026-12-28T08:00:00+09:00",
            )
            approval_ledger.sign_mandate(ledger, m["mandate_id"], SECRET, approved_by="cio", at="2026-12-28T08:05:00+09:00")
            res = approval_ledger.reserve_budget(
                ledger, m["mandate_id"], symbol="000270", sector_group="auto",
                open_risk_krw=100_000, exposure_krw=1_000_000,
                at="2026-12-28T09:30:00+09:00", expires_at="2026-12-28T15:30:00+09:00",
            )
            m_ok = ctrl.submit_approved_intent(
                m["mandate_id"], ir["ir_sha256"], "ev-m1",
                reference_kind="mandate", reservation_id=res["reservation_id"],
                at="2026-12-28T10:05:00+09:00",
                market_context={"entry_price_krw": 100_000, "pattern_id": "P01"},
            )
            self.assertEqual(m_ok["status"], "accepted")
            self.assertEqual(calls[1]["body"]["PDNO"], "000270")
            self.assertEqual(calls[1]["body"]["ORD_QTY"], "10")

            snap = ctrl.read_account_snapshot()
            self.assertEqual(len(snap["active_orders"]), 2)
            self.assertFalse(snap["order_authorized"])

            # Kill-switch blocks subsequent submits via mandate too!
            ctrl.trigger_kill_switch("global", "test", at="2026-12-28T10:10:00+09:00")
            blocked = ctrl.submit_approved_intent(
                m["mandate_id"], ir["ir_sha256"], "ev-m2",
                reference_kind="mandate", reservation_id=res["reservation_id"],
                at="2026-12-28T10:11:00+09:00",
                market_context={"entry_price_krw": 100_000, "pattern_id": "P01"},
            )
            self.assertEqual(blocked["status"], "rejected_by_approval_gate")
            self.assertIn("kill_switch_active", blocked["reason"])

    def test_exec_service_gate_d_and_dev_micro_live_caps_and_auto_relock(self) -> None:
        with TemporaryDirectory() as tmp:
            seen = []

            def fake_http(req):
                seen.append(req)
                if req["path"] == kis_exec_service.HASHKEY_PATH:
                    return {"HASH": "FAKEHASHKEY123"}
                return {"rt_cd": "0", "output": {"ODNO": "0001"}, "output1": []}

            # Gate D: account-read-only allows balance/fills, rejects orders
            svc_ro = kis_exec_service.ExecService(
                "key", "sec", "12345678", "01", Path(tmp) / "ro", mode="account-read-only", transport=fake_http
            )
            self.assertTrue(svc_ro.is_dev_live_locked())
            self.assertEqual(svc_ro.dispatch({"op": "balance"})["status"], "ok")
            with self.assertRaises(kis_exec_service.ExecServiceError):
                svc_ro.dispatch({
                    "op": "dev_order_cash", "side": "buy", "symbol": "005930",
                    "quantity": 1, "price_krw": 5000,
                })

            # Gate F-dev: <=10,000 KRW, qty<=1, limit-only, valid tick, hashkey, one-time token, auto-relock
            tok = "cio-one-time-token-123"
            tok_hash = sha256(tok.encode("utf-8")).hexdigest()
            svc_dev = kis_exec_service.ExecService(
                "key", "sec", "12345678", "01", Path(tmp) / "dev",
                mode="dev-micro-live", transport=fake_http, cio_confirmation_token_hash=tok_hash,
            )
            with self.assertRaisesRegex(kis_exec_service.ExecServiceError, "10000"):
                svc_dev.dispatch({
                    "op": "dev_order_cash", "side": "buy", "symbol": "005930",
                    "quantity": 1, "price_krw": 15000, "cio_confirmation_token": tok,
                })
            with self.assertRaisesRegex(kis_exec_service.ExecServiceError, "quantity"):
                svc_dev.dispatch({
                    "op": "dev_order_cash", "side": "buy", "symbol": "005930",
                    "quantity": 2, "price_krw": 4000, "cio_confirmation_token": tok,
                })
            with self.assertRaisesRegex(kis_exec_service.ExecServiceError, "limit"):
                svc_dev.dispatch({
                    "op": "dev_order_cash", "side": "buy", "symbol": "005930",
                    "quantity": 1, "price_krw": 4000, "order_type": "01", "cio_confirmation_token": tok,
                })
            with self.assertRaisesRegex(kis_exec_service.ExecServiceError, "invalid_krx_tick"):
                svc_dev.dispatch({
                    "op": "dev_order_cash", "side": "buy", "symbol": "005930",
                    "quantity": 1, "price_krw": 4003, "cio_confirmation_token": tok,
                })

            ok = svc_dev.dispatch({
                "op": "dev_order_cash", "side": "buy", "symbol": "069500",
                "quantity": 1, "price_krw": 9500, "instrument_type": "etf", "cio_confirmation_token": tok,
            })
            self.assertEqual(ok["status"], "ok")
            self.assertTrue(ok["dev_live_locked"])
            self.assertTrue(svc_dev.is_dev_live_locked())
            self.assertEqual(seen[-1]["headers"]["hashkey"], "FAKEHASHKEY123")
            self.assertFalse(ok["order_authorized"])

            # Second attempt MUST be rejected by auto-relock!
            with self.assertRaisesRegex(kis_exec_service.ExecServiceError, "locked"):
                svc_dev.dispatch({
                    "op": "dev_order_cash", "side": "buy", "symbol": "069500",
                    "quantity": 1, "price_krw": 9500, "instrument_type": "etf", "cio_confirmation_token": tok,
                })


if __name__ == "__main__":
    unittest.main()
