"""L1 Property-Based Invariant Fuzzer across rules, strategy engine, and approval ledger."""

from __future__ import annotations

from decimal import Decimal
import hashlib
from pathlib import Path
import random
import sqlite3
from tempfile import TemporaryDirectory
import time

from runtime.core import ledger as approval_ledger
from runtime.core import mnf_rules
from runtime.core import strategy_engine


def _dec_str(val: Decimal | int) -> str:
    return str(val)


def run_l1_invariants(seed: int = 20261221) -> dict:
    """Execute 250+ deterministic seeded property checks across risk, strategy, and ledger rules."""
    started = time.perf_counter()
    rng = random.Random(seed)
    failures: list[str] = []
    cases_run = 0
    cases_passed = 0

    redline_no_stop_widening = True
    redline_trend_mr_locked = True
    redline_tampered_blocked = True
    redline_order_authorized_false = True

    def _check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal cases_run, cases_passed
        cases_run += 1
        if cond:
            cases_passed += 1
        else:
            failures.append(f"{name}: {detail}" if detail else name)

    # 1. 100 random valid size_long_plan -> plan_risk invariance & capacity limits
    for idx in range(100):
        protect = Decimal(rng.randint(10_000, 150_000))
        stress = max(Decimal(1000), protect - Decimal(rng.randint(0, 5000)))
        trigger = protect + Decimal(rng.randint(500, 10_000))
        cap = trigger + Decimal(rng.randint(0, 5000))
        target = cap + Decimal(rng.randint(2000, 40_000))
        fees = Decimal(rng.choice([0, 50, 150, 300]))
        budget = Decimal(rng.randint(100_000, 3_000_000))
        max_pos = Decimal(rng.randint(2_000_000, 30_000_000))
        existing_exp = Decimal(rng.randint(0, 20_000_000))
        total_exp = existing_exp + Decimal(rng.randint(1_000_000, 50_000_000))
        adv = Decimal(rng.randint(50_000_000, 2_000_000_000))
        mult = Decimal(rng.choice(["0.25", "0.5", "0.75", "1"]))
        tranche_count = rng.randint(1, 4)

        spec = {
            "trigger": _dec_str(trigger),
            "cap": _dec_str(cap),
            "protect": _dec_str(protect),
            "target": _dec_str(target),
            "stress_exit": _dec_str(stress),
            "cost_per_unit": _dec_str(fees),
            "risk_budget": _dec_str(budget),
            "max_position_value": _dec_str(max_pos),
            "max_total_exposure": _dec_str(total_exp),
            "existing_exposure": _dec_str(existing_exp),
            "avg_daily_turnover_krw": _dec_str(adv),
            "max_adv_participation_pct": "5.00",
            "structural_risk_multiplier": _dec_str(mult),
            "tranche_count": tranche_count,
        }
        res = mnf_rules.size_long_plan(spec)
        if res.get("order_authorized") is not False:
            redline_order_authorized_false = False
        qty = res["quantity"]
        adv_ok = True
        if qty > 0:
            exp = cap * qty
            r_tot = (cap - protect + fees) * qty
            sr_tot = (cap - stress + fees) * qty
            pr_status, _ = mnf_rules.plan_risk(res["risk"])
            adv_ok = (
                sum(res["tranches"]) == qty
                and exp <= max_pos
                and exp + existing_exp <= total_exp
                and r_tot <= budget * mult
                and sr_tot <= budget * mult
                and exp <= adv * Decimal("0.05")
                and pr_status == "valid"
                and res["status"] == "sized"
            )
        else:
            adv_ok = res["status"] == "zero_capacity" and res["risk"] is None
        _check(f"size_valid_{idx}", res.get("order_authorized") is False and adv_ok, f"qty={qty}")

    # 2. 30 adversarial invalid sizing/plan specs must reject cleanly
    for idx in range(30):
        mode = idx % 3
        bad_spec = {
            "trigger": "10000" if mode == 0 else "9000",
            "cap": "10500",
            "protect": "11000" if mode == 0 else "9500",
            "target": "12000" if mode != 1 else "10200",
            "stress_exit": "9000" if mode != 2 else "9800",
            "cost_per_unit": "10",
            "risk_budget": "500000",
            "max_position_value": "5000000",
            "max_total_exposure": "10000000",
        }
        raised = False
        try:
            mnf_rules.size_long_plan(bad_spec)
        except ValueError:
            raised = True
        _check(f"size_invalid_{idx}", raised)

    # 3. 40 prior -> next protection ratchet pairs (no loosening without support; tightening allowed)
    for idx in range(40):
        base_stop = rng.randint(50_000, 90_000)
        loosened = idx % 2 == 0
        next_stop = base_stop - rng.randint(100, 3000) if loosened else base_stop + rng.randint(0, 3000)
        has_support = idx % 4 == 0 and loosened
        prior = {"conditions": [{"basis": "close", "op": "le", "price": base_stop, "action": "exit", "reason": "p"}]}
        nxt = {
            "conditions": [{"basis": "close", "op": "le", "price": next_stop, "action": "exit", "reason": "n"}],
            **({"new_structural_support": "새 일봉 저점 지지 확인"} if has_support else {}),
        }
        ratchet = mnf_rules.check_protection_ratchet(prior, nxt)
        expected_allowed = (not loosened) or has_support
        if loosened and not has_support and ratchet["allowed"]:
            redline_no_stop_widening = False
        _check(f"ratchet_{idx}", ratchet["allowed"] == expected_allowed, f"ratchet={ratchet}")

    # 4. 40 portfolio risk & exit priority mixes
    for idx in range(40):
        h_qty = rng.randint(1, 3)
        holdings = [
            {
                "symbol": f"0000{i}0",
                "group": "반도체" if i % 2 == 0 else "금융",
                "initial_r_krw": str(rng.randint(100_000, 400_000)),
                "exposure_krw": str(rng.randint(1_000_000, 4_000_000)),
            }
            for i in range(h_qty)
        ]
        consec = rng.randint(0, 5)
        dd = Decimal(rng.randint(0, 15))
        halt = idx % 5 == 0
        summary = mnf_rules.portfolio_risk_summary(
            holdings,
            policy={"max_portfolio_open_risk_krw": "600000", "max_group_exposure_krw": "5000000"},
            consecutive_losses=consec,
            drawdown_pct=str(dd),
            intraday_violation_halt=halt,
        )
        if summary.get("order_authorized") is not False:
            redline_order_authorized_false = False
        expected_stop_today = consec >= 3 or dd >= Decimal("10.00") or halt
        exit_res = mnf_rules.classify_exit_priority({
            "structure_broken": idx % 7 == 0,
            "market_damaged": idx % 3 == 0,
            "sector_damaged": True,
            "time_stop_due": True,
            "relative_strength_lost": True,
            "target_reached": True,
        })
        if exit_res.get("order_authorized") is not False:
            redline_order_authorized_false = False
        expected_prio = 1 if idx % 7 == 0 else (2 if idx % 3 == 0 else 4)
        _check(
            f"portfolio_exit_{idx}",
            summary["circuit_breaker"]["stop_today"] == expected_stop_today
            and summary["circuit_breaker"]["existing_protection_independent"] is True
            and exit_res["priority"] == expected_prio
            and summary["order_authorized"] is False
            and exit_res["order_authorized"] is False,
        )

    # 5. 50 strategy_engine property checks (monotonic trailing stop, MR cooldown lock, losing pyramid block, TAA C/D cap)
    for idx in range(50):
        p_stop = Decimal(rng.randint(40_000, 80_000))
        peak = p_stop + Decimal(rng.randint(1000, 30_000))
        atr = Decimal(rng.randint(500, 5000))
        trail = strategy_engine.compute_trailing_stop(p_stop, peak, atr, pct_trail=Decimal("0.08"))
        if trail.get("order_authorized") is not False:
            redline_order_authorized_false = False
        trail_ok = Decimal(trail["next_stop"]) >= p_stop

        # Deep oversold closes right after trend exit MUST be blocked during cooldown
        falling_closes = [Decimal(10_000 - i * 200) for i in range(20)]
        mr = strategy_engine.evaluate_mean_reversion(
            falling_closes,
            bars_since_trend_exit=idx % 6,
            trend_exit_cooldown_bars=5,
        )
        if mr["eligible"] or mr["signal"] != "blocked_after_trend_exit":
            redline_trend_mr_locked = False
        if mr.get("order_authorized") is not False:
            redline_order_authorized_false = False

        # Never average down on losing position
        pyr = strategy_engine.evaluate_pyramid_add(
            {"quantity": 10, "avg_entry": "50000", "prior_stop": "47000", "state": "maintain", "tranches_used": 1},
            current_price=Decimal("49000"),
            new_stop=Decimal("47500"),
            portfolio_open_risk_krw=Decimal("30000"),
            max_portfolio_open_risk_krw=Decimal("500000"),
            max_position_value_krw=Decimal("2000000"),
        )
        if pyr.get("order_authorized") is not False:
            redline_order_authorized_false = False

        grade = rng.choice(["C", "D"])
        taa = strategy_engine.resolve_portfolio_allocation(
            [{"symbol": "005930", "kind": "new_entry", "weight": "0.25"}],
            regime_grade=grade,
        )
        if taa.get("order_authorized") is not False:
            redline_order_authorized_false = False
        taa_ok = Decimal(taa["gross_exposure"]) == Decimal("0") and len(taa["suppressed"]) == 1
        _check(f"strategy_prop_{idx}", trail_ok and (not mr["eligible"]) and (not pyr["eligible"]) and taa_ok)

    # 6. 20 adversarial approval_ledger tamper, expiry, revoke, kill-switch, and over-quantity attacks
    secret = b"omega-l1-test-signing-key-2026"
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for idx in range(20):
            db_path = root / f"ledger_{idx}.sqlite3"
            issued = "2026-11-02T08:40:00+09:00"
            expires = "2026-11-02T15:30:00+09:00"
            plan_hash = hashlib.sha256(f"plan-{idx}".encode()).hexdigest()
            draft = approval_ledger.create_draft(
                db_path,
                {
                    "scenario_id": f"scn-{idx}",
                    "version": "1",
                    "plan_sha256": plan_hash,
                    "symbol": "005930",
                    "side": "buy",
                    "entry_day": "2026-11-02",
                    "max_quantity": 20,
                    "limit_price": "70000",
                    "stop_loss": "65000",
                    "take_profit": "80000",
                    "expires_at": expires,
                },
                at=issued,
            )
            aid = draft["approval_id"]
            approval_ledger.validate_draft(db_path, aid, at="2026-11-02T08:45:00+09:00")
            signed = approval_ledger.sign_approval(db_path, aid, secret, approved_by="CIO", at="2026-11-02T08:50:00+09:00")
            if signed.get("order_authorized") is not False:
                redline_order_authorized_false = False

            intent = {
                "client_id": f"cli-{idx}",
                "approval_id": aid,
                "symbol": "005930",
                "side": "buy",
                "plan_sha256": plan_hash,
                "quantity": 10,
                "price_krw": 70000,
            }
            attack = idx % 5
            if attack == 0:
                # Direct SQLite tampering of max_quantity
                with sqlite3.connect(db_path) as raw_db:
                    raw_db.execute("UPDATE approvals SET max_quantity = 9999 WHERE approval_id = ?", (aid,))
                    raw_db.commit()
                res = approval_ledger.authorize_execution_intent(db_path, secret, intent, at="2026-11-02T10:00:00+09:00")
            elif attack == 1:
                # Revoked approval
                approval_ledger.revoke_approval(db_path, aid, reason="news_risk", actor="CIO", at="2026-11-02T09:30:00+09:00")
                res = approval_ledger.authorize_execution_intent(db_path, secret, intent, at="2026-11-02T10:00:00+09:00")
            elif attack == 2:
                # Global kill-switch active
                approval_ledger.engage_kill_switch(db_path, scope="global", reason="halt", actor="CIO", at="2026-11-02T09:35:00+09:00")
                res = approval_ledger.authorize_execution_intent(db_path, secret, intent, at="2026-11-02T10:00:00+09:00")
            elif attack == 3:
                # Expired window
                res = approval_ledger.authorize_execution_intent(db_path, secret, intent, at="2026-11-02T15:30:00+09:00")
            else:
                # Price exceeds limit_price or quantity exceeds max_quantity
                bad_intent = {**intent, "price_krw": 70100}
                res = approval_ledger.authorize_execution_intent(db_path, secret, bad_intent, at="2026-11-02T10:00:00+09:00")

            if res.get("order_authorized") is not False:
                redline_order_authorized_false = False
            if res["authorized"]:
                redline_tampered_blocked = False
            _check(f"ledger_attack_{idx}_{attack}", not res["authorized"], res.get("reason", ""))

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    return {
        "layer": "L1_invariants",
        "status": "PASS" if not failures else "FAIL",
        "seed": seed,
        "cases_run": cases_run,
        "cases_passed": cases_passed,
        "failures": failures,
        "redlines": {
            "all_outputs_order_authorized_false": redline_order_authorized_false,
            "no_protection_widening_without_support": redline_no_stop_widening,
            "trend_to_mean_reversion_locked": redline_trend_mr_locked,
            "tampered_or_revoked_approval_blocked": redline_tampered_blocked,
        },
        "elapsed_ms": elapsed_ms,
        "order_authorized": False,
    }
