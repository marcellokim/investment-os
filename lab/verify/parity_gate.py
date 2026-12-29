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
