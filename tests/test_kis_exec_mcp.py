"""Offline tests for Narrow Execution MCP (`ops/kis_exec_mcp.py`) and Gate D/F-dev `ExecService`."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from runtime.broker import kis_exec_mcp
from runtime.broker import kis_exec_service
from runtime.core import ledger as approval_ledger
from runtime.core import kis_contract
from runtime.core import scenario_ir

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
            self.assertTrue(ok["hashkey_used"])
            self.assertTrue(svc_dev.is_dev_live_locked())
            self.assertEqual(seen[-1]["headers"]["hashkey"], "FAKEHASHKEY123")
            self.assertFalse(ok["order_authorized"])

            # Optional hashkey failure (HTTP 500) must not block order submission over TLS
            def fake_http_no_hk(req):
                if req["path"] == kis_exec_service.HASHKEY_PATH:
                    raise kis_exec_service.ExecServiceError("hashkey: HTTP 500")
                seen.append(req)
                return {"rt_cd": "0", "output": {"ODNO": "0002"}}

            svc_no_hk = kis_exec_service.ExecService(
                "key", "sec", "12345678", "01", Path(tmp) / "dev_no_hk",
                mode="dev-micro-live", transport=fake_http_no_hk, cio_confirmation_token_hash=tok_hash,
            )
            ok2 = svc_no_hk.dispatch({
                "op": "dev_order_cash", "side": "buy", "symbol": "005880",
                "quantity": 1, "price_krw": 1800, "instrument_type": "stock", "cio_confirmation_token": tok,
            })
            self.assertEqual(ok2["status"], "ok")
            self.assertFalse(ok2["hashkey_used"])
            self.assertNotIn("hashkey", seen[-1]["headers"])
            self.assertTrue(ok2["dev_live_locked"])
            self.assertFalse(ok2["order_authorized"])

            # Second attempt MUST be rejected by auto-relock!
            with self.assertRaisesRegex(kis_exec_service.ExecServiceError, "locked"):
                svc_dev.dispatch({
                    "op": "dev_order_cash", "side": "buy", "symbol": "069500",
                    "quantity": 1, "price_krw": 9500, "instrument_type": "etf", "cio_confirmation_token": tok,
                })

            # Explicit lock op on a fresh service
            svc_lock = kis_exec_service.ExecService(
                "key", "sec", "12345678", "01", Path(tmp) / "lock",
                mode="dev-micro-live", transport=fake_http, cio_confirmation_token_hash=tok_hash,
            )
            self.assertFalse(svc_lock.is_dev_live_locked())
            res_lock = svc_lock.dispatch({"op": "engage_lock", "reason": "cio_halt"})
            self.assertTrue(res_lock["dev_live_locked"])
            self.assertTrue(svc_lock.is_dev_live_locked())
            self.assertFalse(res_lock["order_authorized"])

    def test_live_http_transport_framing_token_cache_and_single_post(self) -> None:
        import json

        class _FakeResp:
            def __init__(self, status: int, body: dict) -> None:
                self.status = status
                self._raw = json.dumps(body).encode("utf-8")

            def read(self, limit: int) -> bytes:
                return self._raw[:limit]

        class _FakeConn:
            def __init__(self, host, port, *, context=None, timeout=None, log=None, replies=None):
                self.host, self.port = host, port
                self.log = log
                self.replies = replies
                self.closed = False

            def request(self, method, path, body=None, headers=None):
                self.log.append((method, path, body, headers))

            def getresponse(self):
                return self.replies.pop(0)

            def close(self):
                self.closed = True

        with TemporaryDirectory() as tmp:
            log = []
            replies = [
                _FakeResp(200, {"access_token": "tok-abc", "expires_in": 86400}),
                _FakeResp(200, {"rt_cd": "0", "output1": []}),
                _FakeResp(200, {"HASH": "hk-999"}),
                _FakeResp(500, {"error": "super-secret-leak"}),
            ]

            def factory(host, port, *, context=None, timeout=None):
                return _FakeConn(host, port, context=context, timeout=timeout, log=log, replies=replies)

            tr = kis_exec_service._LiveKISHTTPTransport(
                "app-k", "app-s", Path(tmp), clock=lambda: 1700000000.0, connection_factory=factory
            )
            # First balance call issues token + GET balance
            bal = tr({"method": "GET", "path": "/uapi/domestic-stock/v1/trading/inquire-balance", "params": {"CANO": "12345678"}})
            self.assertEqual(bal["rt_cd"], "0")
            # Hashkey POST
            hk = tr({"method": "POST", "path": kis_exec_service.HASHKEY_PATH, "body": {"PDNO": "005930"}})
            self.assertEqual(hk["HASH"], "hk-999")
            # Single non-retried POST on HTTP 500 — no secret leak
            with self.assertRaises(kis_exec_service.ExecServiceError) as ctx:
                tr({"method": "POST", "path": "/uapi/domestic-stock/v1/trading/order-cash", "body": {"PDNO": "005930"}})
            self.assertIn("HTTP 500", str(ctx.exception))
            self.assertNotIn("super-secret-leak", str(ctx.exception))
            self.assertNotIn("app-s", str(ctx.exception))
            # Total HTTP calls = 4 (1 token + 1 balance + 1 hashkey + 1 non-retried order POST)
            self.assertEqual(len(log), 4)
            self.assertEqual(log[0][1], "/oauth2/tokenP")
            self.assertIn("CANO=12345678", log[1][1])
            self.assertEqual(log[1][3]["authorization"], "Bearer tok-abc")
            # /uapi/hashkey MUST send official KIS base headers including Bearer token
            self.assertEqual(log[2][1], kis_exec_service.HASHKEY_PATH)
            self.assertEqual(log[2][3]["authorization"], "Bearer tok-abc")
            self.assertEqual(log[2][3]["Content-Type"], "application/json")
            self.assertEqual(log[2][3]["charset"], "UTF-8")
            # Token cached encrypted on disk
            self.assertNotIn(b"tok-abc", (Path(tmp) / "token.enc").read_bytes())

    def test_set_mode_preserves_credentials_without_reentry(self) -> None:
        import json
        from unittest.mock import patch

        with TemporaryDirectory() as tmp:
            cred = Path(tmp) / "exec.cred"
            cred.write_bytes(b"encrypted-placeholder")
            sdir = Path(tmp) / "state"
            sdir.mkdir()
            (sdir / "dev-live-lock").write_text("1\n", encoding="utf-8")
            (sdir / "dev-token-used").write_text("1\n", encoding="utf-8")

            store = {
                "blob": json.dumps({
                    "appkey": "ak-1",
                    "appsecret": "as-1",
                    "cano": "12345678",
                    "acnt_prdt_cd": "01",
                    "mode": "account-read-only",
                }).encode("utf-8")
            }

            class _Done:
                def __init__(self, returncode=0, stdout=b""):
                    self.returncode = returncode
                    self.stdout = stdout

            def fake_run(cmd, input=None, **kwargs):
                if "decrypt" in cmd:
                    return _Done(0, store["blob"])
                if "encrypt" in cmd:
                    store["blob"] = input
                    Path(cmd[-1]).write_bytes(b"re-encrypted")
                    return _Done(0)
                raise AssertionError(cmd)

            with patch.object(kis_exec_service.os, "geteuid", return_value=0), \
                 patch.object(kis_exec_service.subprocess, "run", side_effect=fake_run):
                tok = kis_exec_service.set_mode("dev-micro-live", sealed_path=cred, state_dir=sdir)
                self.assertTrue(isinstance(tok, str) and len(tok) >= 16)
                self.assertFalse((sdir / "dev-live-lock").exists())
                self.assertFalse((sdir / "dev-token-used").exists())
                updated = json.loads(store["blob"])
                self.assertEqual(updated["mode"], "dev-micro-live")
                self.assertEqual(updated["appkey"], "ak-1")
                self.assertEqual(updated["cano"], "12345678")
                self.assertEqual(updated["cio_confirmation_token_hash"], sha256(tok.encode("utf-8")).hexdigest())

                tok2 = kis_exec_service.set_mode("account-read-only", sealed_path=cred, state_dir=sdir)
                self.assertIsNone(tok2)
                reverted = json.loads(store["blob"])
                self.assertEqual(reverted["mode"], "account-read-only")
                self.assertNotIn("cio_confirmation_token_hash", reverted)
                self.assertEqual(reverted["appsecret"], "as-1")

    def test_broker_echoed_cano_redacted_and_ctx_area_replaced_by_opaque_cursor(self) -> None:
        import json

        with TemporaryDirectory() as tmp:
            seen_reqs = []

            def fake_wire(req):
                seen_reqs.append(req)
                return {
                    "rt_cd": "0",
                    "tr_cont": "M",
                    "ctx_area_fk100": "12345678^01^N^N^01^01^N^   ",
                    "ctx_area_nk100": "NEXTKEY999   ",
                    "output1": [{"ctac_tlno": "01000001111", "inqr_ip_addr": "198.51.100.7"}],
                    "msg1": "ok for account 12345678 and key my-app-key",
                }

            svc = kis_exec_service.ExecService(
                "my-app-key", "my-app-secret", "12345678", "01",
                Path(tmp) / "ro", mode="account-read-only", transport=fake_wire,
            )

            bal = svc.dispatch({"op": "balance"})
            bal_json = json.dumps(bal)
            self.assertNotIn("12345678", bal_json)
            self.assertNotIn("my-app-key", bal_json)
            self.assertNotIn("01000001111", bal_json)
            self.assertNotIn("198.51.100.7", bal_json)
            self.assertNotIn("ctx_area_fk100", bal["response"])
            self.assertNotIn("ctx_area_nk100", bal["response"])
            self.assertIn("[REDACTED_CANO]", bal["response"]["msg1"])
            self.assertIn("[REDACTED]", bal["response"]["msg1"])
            self.assertEqual(bal["response"]["output1"][0]["ctac_tlno"], "[REDACTED_PII]")
            self.assertEqual(bal["response"]["output1"][0]["inqr_ip_addr"], "[REDACTED_PII]")
            cursor = bal["response"]["page_cursor"]
            self.assertTrue(isinstance(cursor, str) and cursor.startswith("cur-"))

            # Paginated follow-up using opaque cursor restores original KIS fk100/nk100
            svc.dispatch({"op": "balance", "page_cursor": cursor})
            self.assertEqual(seen_reqs[-1]["params"]["CTX_AREA_FK100"], "12345678^01^N^N^01^01^N^   ")
            self.assertEqual(seen_reqs[-1]["params"]["CTX_AREA_NK100"], "NEXTKEY999   ")

            # Cross-op and unknown cursor rejected
            with self.assertRaisesRegex(kis_exec_service.ExecServiceError, "page_cursor"):
                svc.dispatch({"op": "daily_fills", "start_date": "20261228", "end_date": "20261228", "page_cursor": cursor})
            with self.assertRaisesRegex(kis_exec_service.ExecServiceError, "page_cursor"):
                svc.dispatch({"op": "balance", "page_cursor": "cur-unknown"})


if __name__ == "__main__":
    unittest.main()
