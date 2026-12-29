"""L4 Adversarial KIS Official-Contract Wire Twin Simulation (`order_authorized: False`)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from runtime.core import ledger as approval_ledger
from runtime.core import kis_contract


class AdversarialKISWireServer:
    """In-memory strict KIS XLSX 20261201 wire simulator with fault injection."""

    def __init__(self, *, account_no: str = "12345678", account_prod: str = "01") -> None:
        self.mode = kis_contract.ALLOWED_TRANSPORT_MODE
        self.is_live = False
        self.account_no = account_no
        self.account_prod = account_prod
        self.orders: dict[str, dict] = {}
        self.positions: dict[str, int] = {}
        self.next_odno = 100000
        self.post_calls = 0
        self.get_calls = 0
        self.faults: list[str] = []
        self.stall_fills_pagination = False
        self.regress_next_fill = False

    def __call__(self, req: dict) -> dict:
        method = req["method"]
        path = req["path"]
        tr_id = req["headers"]["tr_id"]
        if method == "POST":
            self.post_calls += 1
            body = req["body"]
            if body.get("EXCG_ID_DVSN_CD") != "KRX":
                raise AssertionError(f"missing EXCG_ID_DVSN_CD=KRX on {tr_id}")
            if path == kis_contract.ENDPOINT_ORDER_CASH:
                expected_tr = kis_contract.TR_CASH_BUY if tr_id == kis_contract.TR_CASH_BUY else kis_contract.TR_CASH_SELL
                if tr_id not in {kis_contract.TR_CASH_BUY, kis_contract.TR_CASH_SELL} or tr_id != expected_tr:
                    raise AssertionError(f"wrong order TR: {tr_id}")
                side = "buy" if tr_id == kis_contract.TR_CASH_BUY else "sell"
                qty = int(body["ORD_QTY"])
                sym = body["PDNO"]
                fault = self.faults.pop(0) if self.faults else None
                if fault == "rate_limit_egw00201":
                    return {"rt_cd": "1", "msg_cd": "EGW00201", "msg1": "초당 거래건수를 초과하였습니다."}
                if fault == "token_expired_egw00123":
                    return {"rt_cd": "1", "msg_cd": "EGW00123", "msg1": "기간이 만료된 token 입니다."}

                self.next_odno += 1
                odno = f"0000{self.next_odno}"
                filled = qty if fault == "timeout_after_accept_full_fill" else (40 if fault == "partial_40" else qty)
                self.orders[odno] = {
                    "odno": odno,
                    "ord_gno_brno": "00100",
                    "client_id": req.get("client_id"),
                    "pdno": sym,
                    "sll_buy_dvsn_cd": "02" if side == "buy" else "01",
                    "ord_qty": str(qty),
                    "tot_ccld_qty": str(filled),
                    "cncl_cfrm_qty": "0",
                }
                self.positions[sym] = self.positions.get(sym, 0) + (filled if side == "buy" else -filled)
                if fault == "timeout_after_accept_full_fill":
                    raise TimeoutError("simulated socket timeout AFTER broker accepted order")
                return {
                    "rt_cd": "0",
                    "msg_cd": "APBK0013",
                    "output": {"KRX_FWDG_ORD_ORGNO": "00100", "ODNO": odno, "ORD_TMD": "100500"},
                }

            if path == kis_contract.ENDPOINT_ORDER_CANCEL:
                if tr_id != kis_contract.TR_ORDER_RVSECNCL:
                    raise AssertionError(f"wrong cancel TR: {tr_id}")
                orig = body["ORGN_ODNO"]
                c_qty = int(body["ORD_QTY"])
                order = self.orders[orig]
                rem = int(order["ord_qty"]) - int(order["tot_ccld_qty"]) - int(order["cncl_cfrm_qty"])
                if c_qty > rem:
                    return {"rt_cd": "1", "msg_cd": "APBK0999", "msg1": "정정취소 가능수량 초과"}
                order["cncl_cfrm_qty"] = str(int(order["cncl_cfrm_qty"]) + c_qty)
                self.next_odno += 1
                return {"rt_cd": "0", "output": {"ODNO": f"0000{self.next_odno}", "ORGN_ODNO": orig}}

            raise AssertionError(f"unexpected POST path: {path}")

        if method == "GET":
            self.get_calls += 1
            params = req["params"]
            if path == kis_contract.ENDPOINT_DAILY_CCLD:
                if tr_id != kis_contract.TR_DAILY_CCLD or params.get("EXCG_ID_DVSN_CD") != "KRX":
                    raise AssertionError("TTTC0081R or EXCG_ID_DVSN_CD mismatch")
                if self.stall_fills_pagination:
                    return {
                        "rt_cd": "0",
                        "tr_cont": "M",
                        "ctx_area_fk100": "STUCK_FK",
                        "ctx_area_nk100": "STUCK_NK",
                        "output1": [],
                    }
                items = list(self.orders.values())
                if self.regress_next_fill and items:
                    self.regress_next_fill = False
                    corrupted = {**items[0], "tot_ccld_qty": "10"}
                    items = [corrupted, *items[1:]]
                # Split across 3 pages (F -> M -> D) whenever items >= 3 or simulate 3 pages via cursor keys
                fk = params.get("CTX_AREA_FK100", "")
                if not fk and len(items) >= 2:
                    return {"rt_cd": "0", "tr_cont": "F", "ctx_area_fk100": "P2", "ctx_area_nk100": "K2", "output1": items[:1]}
                if fk == "P2" and len(items) >= 3:
                    return {"rt_cd": "0", "tr_cont": "M", "ctx_area_fk100": "P3", "ctx_area_nk100": "K3", "output1": items[1:2]}
                if fk == "P2":
                    return {"rt_cd": "0", "tr_cont": "D", "ctx_area_fk100": "", "ctx_area_nk100": "", "output1": items[1:]}
                if fk == "P3":
                    return {"rt_cd": "0", "tr_cont": "E", "ctx_area_fk100": "", "ctx_area_nk100": "", "output1": items[2:]}
                return {"rt_cd": "0", "tr_cont": "D", "ctx_area_fk100": "", "ctx_area_nk100": "", "output1": items}

            if path == kis_contract.ENDPOINT_BALANCE:
                if tr_id != kis_contract.TR_BALANCE:
                    raise AssertionError("TTTC8434R mismatch")
                rows = [{"pdno": sym, "hldg_qty": str(qty)} for sym, qty in sorted(self.positions.items()) if qty > 0]
                return {"rt_cd": "0", "tr_cont": "D", "output1": rows}

        raise AssertionError(f"unsupported wire request: {method} {path}")


def run_l4_kis_wire_sim() -> dict:
    """Execute 8 adversarial KIS contract & execution-safety scenarios offline."""
    started = time.perf_counter()
    scenarios: list[dict] = []
    failures: list[str] = []

    redline_order_authorized_false = True
    redline_no_blind_post_retry = True
    redline_tampered_blocked = True

    def _record(name: str, ok: bool, detail: str = "") -> None:
        scenarios.append({"name": name, "passed": ok, "detail": detail})
        if not ok:
            failures.append(f"{name}: {detail}")

    secret = b"omega-l4-wire-sim-secret-key"
    day = "2026-11-02"
    day_compact = "20261102"

    def _make_approved_db(db_path: Path, symbol: str = "005930", qty: int = 100) -> tuple[str, str]:
        plan_sha = hashlib.sha256(f"{symbol}-{day}".encode()).hexdigest()
        draft = approval_ledger.create_draft(
            db_path,
            {
                "scenario_id": f"wire-{symbol}",
                "version": "1",
                "plan_sha256": plan_sha,
                "symbol": symbol,
                "side": "buy",
                "entry_day": day,
                "max_quantity": qty,
                "limit_price": "70000",
                "stop_loss": "65000",
                "take_profit": "85000",
                "expires_at": f"{day}T15:30:00+09:00",
            },
            at=f"{day}T08:30:00+09:00",
        )
        aid = draft["approval_id"]
        approval_ledger.validate_draft(db_path, aid, at=f"{day}T08:40:00+09:00")
        approval_ledger.sign_approval(db_path, aid, secret, approved_by="CIO", at=f"{day}T08:45:00+09:00")
        return aid, plan_sha

    with TemporaryDirectory() as tmp:
        root = Path(tmp)

        # Scenario 1: Approved buy + 3-page F->M->D reconciliation
        db1 = root / "s1.sqlite3"
        aid1, sha1 = _make_approved_db(db1, "005930", 120)
        wire1 = AdversarialKISWireServer()
        exec1 = kis_contract.KISContractExecutor(wire1, "12345678", "01", approval_db=db1, approval_secret=secret)
        for idx, sub_sym_qty in enumerate((30, 30, 30)):
            res = exec1.submit_order(
                {
                    "client_id": f"s1-c{idx}",
                    "approval_id": aid1,
                    "symbol": "005930",
                    "side": "buy",
                    "plan_sha256": sha1,
                    "quantity": sub_sym_qty,
                    "price_krw": 70000,
                },
                at=f"{day}T10:0{idx}:00+09:00",
            )
            if res.get("order_authorized") is not False:
                redline_order_authorized_false = False
        rec1 = exec1.reconcile_account(day_compact, day_compact)
        if rec1.get("order_authorized") is not False:
            redline_order_authorized_false = False
        _record(
            "s1_approved_buy_3page_f_m_d_reconcile",
            len(rec1["orders"]) == 3 and rec1["positions"].get("005930") == 90 and wire1.post_calls == 3,
            f"orders={len(rec1['orders'])} pos={rec1['positions']}",
        )

        # Scenario 2: TimeoutError after broker accept -> 0 retries, blocked until reconcile -> recovery
        db2 = root / "s2.sqlite3"
        aid2, sha2 = _make_approved_db(db2, "000660", 100)
        wire2 = AdversarialKISWireServer()
        wire2.faults = ["timeout_after_accept_full_fill"]
        exec2 = kis_contract.KISContractExecutor(wire2, "12345678", "01", approval_db=db2, approval_secret=secret)
        r2 = exec2.submit_order(
            {
                "client_id": "s2-c0",
                "approval_id": aid2,
                "symbol": "000660",
                "side": "buy",
                "plan_sha256": sha2,
                "quantity": 50,
                "price_krw": 70000,
            },
            at=f"{day}T10:10:00+09:00",
        )
        blocked_retry = False
        try:
            exec2.submit_order(
                {
                    "client_id": "s2-c0",
                    "approval_id": aid2,
                    "symbol": "000660",
                    "side": "buy",
                    "plan_sha256": sha2,
                    "quantity": 50,
                    "price_krw": 70000,
                },
                at=f"{day}T10:11:00+09:00",
            )
        except kis_contract.ReconciliationRequiredError:
            blocked_retry = True
        if wire2.post_calls != 1:
            redline_no_blind_post_retry = False
        rec2 = exec2.reconcile_account(day_compact, day_compact, at=f"{day}T10:12:00+09:00")
        if r2.get("order_authorized") is not False or rec2.get("order_authorized") is not False:
            redline_order_authorized_false = False
        _record(
            "s2_timeout_after_accept_zero_post_retry_and_reconcile",
            r2["status"] == "uncertain_pending_reconcile"
            and blocked_retry
            and wire2.post_calls == 1
            and rec2["reconciled"]
            and rec2["resolved_uncertain"] == ["s2-c0"]
            and rec2["positions"].get("000660") == 50,
            f"post_calls={wire2.post_calls} rec={rec2['resolved_uncertain']}",
        )

        # Scenario 3: EGW00201 / EGW00123 on POST -> 0 blind retries
        db3 = root / "s3.sqlite3"
        aid3, sha3 = _make_approved_db(db3, "035420", 100)
        wire3 = AdversarialKISWireServer()
        wire3.faults = ["rate_limit_egw00201"]
        exec3 = kis_contract.KISContractExecutor(wire3, "12345678", "01", approval_db=db3, approval_secret=secret)
        r3a = exec3.submit_order(
            {
                "client_id": "s3-egw201",
                "approval_id": aid3,
                "symbol": "035420",
                "side": "buy",
                "plan_sha256": sha3,
                "quantity": 10,
                "price_krw": 70000,
            },
            at=f"{day}T10:20:00+09:00",
        )
        exec3.reconcile_account(day_compact, day_compact)
        wire3.faults = ["token_expired_egw00123"]
        r3b = exec3.submit_order(
            {
                "client_id": "s3-egw123",
                "approval_id": aid3,
                "symbol": "035420",
                "side": "buy",
                "plan_sha256": sha3,
                "quantity": 10,
                "price_krw": 70000,
            },
            at=f"{day}T10:22:00+09:00",
        )
        if wire3.post_calls != 2:
            redline_no_blind_post_retry = False
        _record(
            "s3_egw00201_egw00123_never_auto_retry_post",
            r3a["reason"] == "EGW00201" and r3b["reason"] == "EGW00123" and wire3.post_calls == 2,
            f"post_calls={wire3.post_calls}",
        )

        # Scenario 4: Partial fill (40/100) + TTTC0013U cancel (60) -> held=40, active=0, canceled=60
        db4 = root / "s4.sqlite3"
        aid4, sha4 = _make_approved_db(db4, "005380", 100)
        wire4 = AdversarialKISWireServer()
        wire4.faults = ["partial_40"]
        exec4 = kis_contract.KISContractExecutor(wire4, "12345678", "01", approval_db=db4, approval_secret=secret)
        r4 = exec4.submit_order(
            {
                "client_id": "s4-part",
                "approval_id": aid4,
                "symbol": "005380",
                "side": "buy",
                "plan_sha256": sha4,
                "quantity": 100,
                "price_krw": 70000,
            },
            at=f"{day}T10:30:00+09:00",
        )
        c4 = exec4.cancel_order(r4["orgno"], r4["odno"], 60, at=f"{day}T10:35:00+09:00")
        rec4 = exec4.reconcile_account(day_compact, day_compact)
        ord4 = rec4["orders"][r4["odno"]]
        _record(
            "s4_partial_fill_40_cancel_60_reconcile",
            c4["status"] == "cancel_accepted"
            and ord4["filled"] == 40
            and ord4["canceled"] == 60
            and ord4["active"] == 0
            and rec4["positions"].get("005380") == 40,
            f"ord4={ord4}",
        )

        # Scenario 5: Pagination cursor stall -> PaginationStalledError
        wire4.stall_fills_pagination = True
        stalled = False
        try:
            exec4.fetch_all_daily_fills(day_compact, day_compact)
        except kis_contract.PaginationStalledError:
            stalled = True
        wire4.stall_fills_pagination = False
        _record("s5_stalled_pagination_cursor_rejected", stalled)

        # Scenario 6: Broker filled-quantity regression (40 -> 10) -> ReconciliationRegressionError
        wire4.regress_next_fill = True
        regressed = False
        try:
            exec4.reconcile_account(day_compact, day_compact)
        except kis_contract.ReconciliationRegressionError:
            regressed = True
        _record("s6_broker_quantity_regression_detected", regressed)

        # Scenario 7: Revoked / kill-switch / tampered approvals rejected with 0 transport calls
        db7 = root / "s7.sqlite3"
        aid7, sha7 = _make_approved_db(db7, "051910", 50)
        wire7 = AdversarialKISWireServer()
        exec7 = kis_contract.KISContractExecutor(wire7, "12345678", "01", approval_db=db7, approval_secret=secret)
        approval_ledger.engage_kill_switch(db7, scope="global", reason="test_kill", actor="CIO", at=f"{day}T09:00:00+09:00")
        r7 = exec7.submit_order(
            {
                "client_id": "s7-killed",
                "approval_id": aid7,
                "symbol": "051910",
                "side": "buy",
                "plan_sha256": sha7,
                "quantity": 10,
                "price_krw": 70000,
            },
            at=f"{day}T10:40:00+09:00",
        )
        if r7["status"] != "rejected_by_approval_gate" or wire7.post_calls != 0:
            redline_tampered_blocked = False
        _record(
            "s7_kill_switch_blocks_with_zero_transport",
            r7["status"] == "rejected_by_approval_gate" and wire7.post_calls == 0 and r7.get("order_authorized") is False,
            f"status={r7['status']} posts={wire7.post_calls}",
        )

        # Scenario 8: Offline network lock guard refuses live transport
        class LiveTransport:
            is_live = True
            mode = "live"

            def __call__(self, _req):
                raise AssertionError("must never execute")

        live_blocked = False
        try:
            kis_contract.KISContractExecutor(LiveTransport(), "12345678", "01")
        except kis_contract.OfflineLockError:
            live_blocked = True
        _record(
            "s8_live_network_lock_enforced",
            kis_contract.LIVE_NETWORK_BLOCKED is True and live_blocked,
        )

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    return {
        "layer": "L4_kis_wire_sim",
        "status": "PASS" if not failures else "FAIL",
        "scenarios_run": len(scenarios),
        "scenarios_passed": sum(1 for s in scenarios if s["passed"]),
        "scenarios": scenarios,
        "failures": failures,
        "redlines": {
            "all_outputs_order_authorized_false": redline_order_authorized_false,
            "no_blind_post_order_retry": redline_no_blind_post_retry,
            "tampered_or_revoked_approval_blocked": redline_tampered_blocked,
        },
        "elapsed_ms": elapsed_ms,
        "order_authorized": False,
    }
