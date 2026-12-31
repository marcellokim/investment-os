"""L9 Deep Parity & AlgoLab Gate: MNF 57 vectors, IR batch==incremental parity, AlgoLab 8 guards, Narrow MCP."""

from __future__ import annotations

from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from runtime.broker import kis_exec_mcp
from runtime.core import ledger as approval_ledger
from runtime.core import kis_contract
from runtime.core import mnf_gate_engine
from runtime.core import scenario_ir


def _digest(obj: object) -> str:
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _synthetic_daily_bars(n: int = 65) -> list[dict]:
    days: list[str] = []
    cur = date(2026, 6, 1)
    while len(days) < n:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        cur += timedelta(days=1)
    rows: list[dict] = []
    for i, d in enumerate(days):
        c = 10000 + i * 95 + (150 if i % 4 == 0 else -80)
        rows.append({
            "date": d,
            "open": c - 40,
            "high": c + 120,
            "low": c - 130,
            "close": c,
            "volume": 120_000 + (i % 7) * 15_000,
        })
    return rows


def run_l9_ir_parity_and_algolab() -> dict:
    """Execute 6 deterministic checks certifying Milestone 1 + Milestone 2 invariants."""
    started = time.perf_counter()
    checks: list[dict] = []
    failures: list[str] = []
    redline_order_authorized_false = True

    def _record(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "passed": ok, "detail": detail})
        if not ok:
            failures.append(f"{name}: {detail}")

    # 1. MNF v1.0.0 canonical 57/57 vectors via production engine
    rules_spec = mnf_gate_engine.load_canonical_rules()
    fixtures = rules_spec["test_vectors"]["fixtures"]
    cases = rules_spec["test_vectors"]["cases"]
    vec_ok = len(cases) == 57
    for case in cases:
        payload = {**fixtures[case["route"]], **case["patch"]}
        got = mnf_gate_engine.evaluate_route(rules_spec, case["route"], payload, mode="canonical_v1")
        if got != case["expected"]:
            vec_ok = False
            break
    _record("mnf_57_canonical_vectors", vec_ok, f"cases={len(cases)}")

    # 2. IR batch vs incremental SHA-256 parity across indices 25..64
    ir = scenario_ir.validate_ir({
        "schema_version": "1.0",
        "scenario_id": "l9-parity-check",
        "hypothesis": "batch vs incremental parity",
        "invalidation_clause": "below 20dma",
        "expires_at": "2027-01-30T15:30:00+09:00",
    })
    detector = scenario_ir.compile_to_live_detector(ir, rules_spec=rules_spec)
    bars = _synthetic_daily_bars(65)
    parity_ok = True
    for t in range(25, len(bars)):
        batch_out = detector(bars, end=t)
        incr_out = detector(bars[: t + 1], end=t)
        if batch_out.get("order_authorized") is not False or incr_out.get("order_authorized") is not False:
            redline_order_authorized_false = False
        if _digest(batch_out) != _digest(incr_out):
            parity_ok = False
            break
    _record("ir_batch_vs_incremental_parity", parity_ok, "checked_indices=25..64")

    # 3. AlgoLab #1/#2/#7 tick, VI, +/-30% limit, and KRX session guards
    tick_blocked = False
    try:
        kis_contract.build_cash_order_request(
            "12345678", "01", side="buy", symbol="005930", quantity=1, price_krw=50013
        )
    except kis_contract.ContractViolationError:
        tick_blocked = True

    def _noop_wire(_req):
        return {"rt_cd": "0", "tr_cont": "D", "output": {"ODNO": "999", "KRX_FWDG_ORD_ORGNO": "01"}, "output1": []}

    ex_guard = kis_contract.KISContractExecutor(
        _noop_wire, "12345678", "01", require_approval_for_buy=False, enforce_krx_session=True
    )
    vi_res = ex_guard.submit_order(
        {"client_id": "l9-vi", "symbol": "005930", "side": "buy", "quantity": 1, "price_krw": 50000},
        at="2026-12-28T10:00:00+09:00",
        market_context={"vi_active": True},
    )
    auc_res = ex_guard.submit_order(
        {"client_id": "l9-auc", "symbol": "005930", "side": "buy", "quantity": 1, "price_krw": 50000},
        at="2026-12-28T08:45:00+09:00",
    )
    lim_res = ex_guard.submit_order(
        {"client_id": "l9-lim", "symbol": "005930", "side": "buy", "quantity": 1, "price_krw": 70000},
        at="2026-12-28T10:00:00+09:00",
        market_context={"prev_close_krw": 50000},
    )
    guards_ok = (
        tick_blocked
        and vi_res["reason"] == "vi_active"
        and auc_res["reason"] == "session_phase_blocked:open_auction"
        and lim_res["reason"] == "price_outside_daily_limit"
        and len(ex_guard.transport_log) == 0
    )
    _record("algolab_tick_vi_session_guards", guards_ok)

    # 4. AlgoLab #4 SQLite crash/restart recovery + single-instance flock + SCR-44
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        state_db = root / "exec_state.sqlite3"
        ledger_db = root / "ledger.sqlite3"
        secret = b"l9-parity-gate-secret-key-2026!!"

        def _timeout_wire(req):
            if req["method"] == "POST":
                raise TimeoutError("simulated crash timeout")
            return {"rt_cd": "0", "tr_cont": "D", "output1": []}

        lock_blocked = False
        with kis_contract.KISContractExecutor(
            _timeout_wire, "12345678", "01", state_db=state_db, require_approval_for_buy=False
        ) as ex_a:
            try:
                kis_contract.KISContractExecutor(_timeout_wire, "12345678", "01", state_db=state_db)
            except kis_contract.SingleInstanceLockError:
                lock_blocked = True
            ex_a.submit_order(
                {"client_id": "l9-unc", "symbol": "005930", "side": "buy", "quantity": 2, "price_krw": 50000},
                at="2026-12-28T10:05:00+09:00",
            )

        # Simulate restart: must load uncertain_intents AND block new orders until reconcile_account()
        restart_blocked = False
        with kis_contract.KISContractExecutor(
            _noop_wire, "12345678", "01", state_db=state_db, require_approval_for_buy=False
        ) as ex_b:
            try:
                ex_b.submit_order(
                    {"client_id": "l9-new", "symbol": "005930", "side": "buy", "quantity": 1, "price_krw": 50000},
                    at="2026-12-28T10:06:00+09:00",
                )
            except kis_contract.ReconciliationRequiredError:
                restart_blocked = True
            rec = ex_b.reconcile_account("20261228", "20261228", at="2026-12-28T10:07:00+09:00")
            ex_b.orders["123"] = {"odno": "123", "symbol": "005930", "side": "buy", "quantity": 2, "filled": 1, "canceled": 0, "active": 1}
            scr44_blocked = not ex_b.can_close_trade("005930")["allowed"]

        _record(
            "algolab_sqlite_restart_and_scr44",
            lock_blocked and restart_blocked and rec["reconciled"] and scr44_blocked,
        )

        # 5. Mandate, 0.25R exploratory, same-day lockout & READ_ONLY_INTRADAY
        m = approval_ledger.create_mandate(
            ledger_db,
            {
                "strategy_id": ir["scenario_id"],
                "ir_sha256": ir["ir_sha256"],
                "allowed_patterns": ["P01"],
                "risk_profile": ir["risk_profile"],
                "equity_krw": 10_000_000,
                "max_open_risk_krw": 900_000,
                "max_exploratory_open_risk_krw": 150_000,
                "max_total_exposure_krw": 10_000_000,
                "expires_at": "2027-01-30T15:30:00+09:00",
            },
            at="2026-12-28T08:00:00+09:00",
        )
        approval_ledger.sign_mandate(ledger_db, m["mandate_id"], secret, approved_by="cio", at="2026-12-28T08:05:00+09:00")
        approval_ledger.engage_session_lockout(
            ledger_db, trading_day="2026-12-28", reason="l9_test", actor="engine", at="2026-12-28T09:30:00+09:00"
        )
        buy_blk = approval_ledger.authorize_mandate_intent(
            ledger_db, secret,
            {"mandate_id": m["mandate_id"], "ir_sha256": ir["ir_sha256"], "symbol": "005930", "side": "buy", "pattern_id": "P01"},
            at="2026-12-28T10:00:00+09:00",
        )
        sell_ok = approval_ledger.authorize_mandate_intent(
            ledger_db, secret,
            {"mandate_id": m["mandate_id"], "ir_sha256": ir["ir_sha256"], "symbol": "005930", "side": "sell", "pattern_id": "P01"},
            at="2026-12-28T10:00:00+09:00",
        )
        ro_blocked = False
        try:
            approval_ledger.assert_strategy_write_allowed("2026-12-28T11:00:00+09:00")
        except approval_ledger.IntradayReadOnlyError:
            ro_blocked = True
        _record(
            "mandate_lockout_and_readonly_intraday",
            (not buy_blk["authorized"]) and sell_ok["authorized"] and ro_blocked,
        )

        # 6. Narrow Execution MCP prompt-injection containment
        ex_mcp = kis_contract.KISContractExecutor(_noop_wire, "12345678", "01")
        ctrl = kis_exec_mcp.NarrowExecutionController(ledger_db, secret, ex_mcp)
        inj = ctrl.submit_approved_intent(
            "fake-id",
            ir["ir_sha256"],
            "ev-1",
            at="2026-12-28T10:00:00+09:00",
            symbol="005930",
            quantity=9999,
            price_krw=100,
        )
        if inj.get("order_authorized") is not False:
            redline_order_authorized_false = False
        _record(
            "narrow_exec_mcp_injection_containment",
            inj["status"] == "rejected_by_narrow_mcp" and "arbitrary_parameters_forbidden" in inj["reason"] and len(ex_mcp.transport_log) == 0,
        )

    # 7. Phase 3/4: 33-technique look-ahead invariance (byte-identical SHA-256)
    import copy as _copy
    from io import BytesIO as _BytesIO
    from runtime.analysis.fundamental import analyze_symbol_fundamentals as _analyze_fnd
    from runtime.analysis.microstructure import evaluate_ws_triangle as _eval_tri
    from runtime.analysis.technical import evaluate_all_33_techniques as _eval_33, evaluate_mtf_3role as _eval_mtf
    from runtime.ops import notify as _notify

    la_bars = _synthetic_daily_bars(130)
    la_end = 95
    la_base = _eval_33(la_bars, end=la_end)
    la_mut = _copy.deepcopy(la_bars)
    for k in range(la_end + 1, len(la_mut)):
        la_mut[k]["open"] *= 10
        la_mut[k]["high"] *= 12
        la_mut[k]["low"] = max(1, la_mut[k]["low"] // 5)
        la_mut[k]["close"] *= 9
        la_mut[k]["volume"] *= 20
    la_after = _eval_33(la_mut, end=la_end)
    _record(
        "analysis_33_techniques_lookahead_invariance",
        _digest(la_base) == _digest(la_after) and la_base.get("order_authorized") is False,
    )

    # 8. Phase 4: rcept_dt PIT invariance (future filing dropped with zero leakage)
    pit_base = _analyze_fnd(
        "005930",
        {
            "meta": {"is_financial": False},
            "financials": [
                {"bsns_year": 2025, "reprt_code": "11011", "fs_div": "CFS", "rcept_dt": "2026-03-10", "total_equity": 500, "paid_in_capital": 100, "operating_profit": 50, "ocf": 60},
            ],
            "audit_opinion": "적정",
        },
        data_cutoff="2026-12-29",
    )
    pit_with_future = _analyze_fnd(
        "005930",
        {
            "meta": {"is_financial": False},
            "financials": [
                {"bsns_year": 2025, "reprt_code": "11011", "fs_div": "CFS", "rcept_dt": "2026-03-10", "total_equity": 500, "paid_in_capital": 100, "operating_profit": 50, "ocf": 60},
                {"bsns_year": 2026, "reprt_code": "11011", "fs_div": "CFS", "rcept_dt": "2027-03-10", "total_equity": -999, "paid_in_capital": 100, "audit_opinion": "부적정"},
            ],
            "audit_opinion": "적정",
        },
        data_cutoff="2026-12-29",
    )
    _record(
        "analysis_rcept_dt_pit_invariance",
        pit_with_future.evidence["pit_filtered_future_rows"] == 1
        and pit_with_future.verdict == pit_base.verdict
        and pit_with_future.routing_tier == pit_base.routing_tier
        and pit_with_future.order_authorized is False,
    )

    # 9. Phase 4: All 4 fundamental Hard Gates MUST block
    hg_audit = _analyze_fnd("000001", {"meta": {"is_financial": False}, "financials": [{"bsns_year": 2025, "reprt_code": "11011", "fs_div": "CFS", "rcept_dt": "2026-03-10", "total_equity": 200, "paid_in_capital": 100}], "audit_opinion": "의견거절"}, data_cutoff="2026-12-29")
    hg_imp = _analyze_fnd("000002", {"meta": {"is_financial": False}, "financials": [{"bsns_year": 2025, "reprt_code": "11011", "fs_div": "CFS", "rcept_dt": "2026-03-10", "total_equity": 30, "paid_in_capital": 100}]}, data_cutoff="2026-12-29")
    hg_loss = _analyze_fnd("000003", {"meta": {"is_financial": False}, "financials": [{"bsns_year": 2025, "reprt_code": rc, "fs_div": "CFS", "rcept_dt": dt, "operating_profit": -5, "ocf": -2, "total_equity": 200, "paid_in_capital": 100} for rc, dt in [("11011", "2026-03-10"), ("11014", "2025-11-10"), ("11012", "2025-08-10"), ("11013", "2025-05-10")]]}, data_cutoff="2026-12-29")
    hg_dil = _analyze_fnd("000004", {"meta": {"is_financial": False}, "financials": [{"bsns_year": 2025, "reprt_code": "11011", "fs_div": "CFS", "rcept_dt": "2026-03-10", "total_equity": 200, "paid_in_capital": 100}], "corporate_events": [{"rcept_no": "20261101000001", "rcept_dt": "2026-11-01", "event_type": "convertible_bond"}, {"rcept_no": "20260501000001", "rcept_dt": "2026-05-01", "event_type": "paid_in_capital_increase"}]}, data_cutoff="2026-12-29")
    _record(
        "analysis_fundamental_hard_gates",
        all(e.verdict == "HARD_VETO" and e.routing_tier == "BLOCK" and e.order_authorized is False for e in (hg_audit, hg_imp, hg_loss, hg_dil)),
    )

    # 10. Phase 4: MTF_CONFLICT_WAIT, TRIANGLE_MISMATCH_WAIT & unapproved intraday discovery block
    down_bars = []
    cur_d = date(2025, 1, 2)
    px = 20000.0
    while len(down_bars) < 130:
        if cur_d.weekday() < 5:
            px *= 0.992 if len(down_bars) < 126 else 1.012
            down_bars.append({"date": cur_d.isoformat(), "open": px * 0.995, "high": px * 1.01, "low": px * 0.99, "close": px, "volume": 100_000})
        cur_d += timedelta(days=1)
    mtf_chk = _eval_mtf(down_bars, len(down_bars) - 1, intraday_aligned=True)
    unapproved = _eval_tri("000660", approved_or_held_symbols=["005930"], trades=[], orderbooks=[], data_cutoff="2026-12-29")
    mismatch = _eval_tri(
        "005930",
        approved_or_held_symbols=["005930"],
        trades=[{"price_krw": 70000, "volume": 100}, {"price_krw": 69900, "volume": 500}, {"price_krw": 69800, "volume": 800}],
        orderbooks=[{"asks": [[70000, 500], [70100, 500]], "bids": [[69900, 100], [69800, 100]], "total_ask_qty": 1000, "total_bid_qty": 200}],
        chart_bias="UP",
        data_cutoff="2026-12-29",
    )
    _record(
        "analysis_mtf_and_ws_triangle_waits",
        mtf_chk["status"] == "MTF_CONFLICT_WAIT"
        and unapproved.verdict == "HARD_VETO"
        and unapproved.routing_tier == "BLOCK"
        and mismatch.evidence.get("triangle_status") == "TRIANGLE_MISMATCH_WAIT",
    )

    # 11. Phase 4: sendDocument bundle & backlog alert idempotency (offline fake opener)
    with TemporaryDirectory() as tmp2:
        tdir = Path(tmp2)
        fenv = tdir / ".env"
        fenv.write_text("TELEGRAM_BOT_TOKEN=12345:faketoken\nTELEGRAM_HOME_CHANNEL=555666\n", encoding="utf-8")
        fenv.chmod(0o600)
        fdoc = tdir / "report.md"
        fdoc.write_text("# l9 report\n", encoding="utf-8")
        calls = 0

        class _FakeResp(_BytesIO):
            status = 200

        def _fake_open(_req, *, timeout):
            nonlocal calls
            calls += 1
            return _FakeResp(b'{"ok":true,"result":{"message_id":77,"chat":{"id":555666}}}')

        b1 = _notify.send_daily_bundle(tdir, key="l9:bundle", summary_text="요약", md_report_path=fdoc, env_path=fenv, opener=_fake_open)
        b2 = _notify.send_daily_bundle(tdir, key="l9:bundle", summary_text="요약", md_report_path=fdoc, env_path=fenv, opener=_fake_open)
        a1 = _notify.send_backlog_alert(tdir, {"backlog_id": "BL-20261231-00001111", "title": "l9 check"}, env_path=fenv, opener=_fake_open)
        a2 = _notify.send_backlog_alert(tdir, {"backlog_id": "BL-20261231-00001111", "title": "l9 check"}, env_path=fenv, opener=_fake_open)
        _record(
            "notify_senddocument_and_backlog_idempotency",
            b1["summary_status"] == "sent" and b1["document_status"] == "sent"
            and b2["summary_status"] == "duplicate_skipped" and b2["document_status"] == "duplicate_skipped"
            and a1 == "sent" and a2 == "duplicate_skipped" and calls == 3,
        )

    all_passed = not failures
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    return {
        "layer": "L9_ir_parity_and_algolab",
        "status": "PASS" if all_passed else "FAIL",
        "checks_run": len(checks),
        "checks_passed": sum(1 for c in checks if c["passed"]),
        "checks": checks,
        "failures": failures,
        "redlines": {
            "all_outputs_order_authorized_false": redline_order_authorized_false,
            "ir_parity_and_algolab_verified": all_passed,
        },
        "elapsed_ms": elapsed_ms,
        "order_authorized": False,
    }
