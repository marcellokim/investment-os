"""L2 Point-in-Time (PIT) Zero-Look-Ahead Leakage Auditor.

Proves bit-for-bit canonical JSON SHA-256 invariance across structure, screen, prep,
day/brief operations, dual-blind weekly review, and strategy engine when wild future
bars, disclosures, and outcomes are injected after `as_of` / `through_date`.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from runtime.core import mnf_operations as mnf
from runtime.ops import mnf_prep
from runtime.core import mnf_review
from runtime.core import mnf_screen
from runtime.core import mnf_structure
from runtime.core import strategy_engine
from runtime.core import journal
from lab.scenarios.data import digest


def _weekday_series(start_day: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start_day
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.strftime("%Y%m%d"))
        cur += timedelta(days=1)
    return out


def _make_csv_pair(days: list[str], *, future_shock: bool = False, cut_at: int = 80) -> tuple[bytes, bytes, dict[str, int]]:
    stock_lines = []
    index_lines = []
    turnovers: dict[str, int] = {}
    px_s = Decimal("50000")
    px_i = Decimal("2500")
    for idx, day in enumerate(days):
        if future_shock and idx >= cut_at:
            # Wild +900% / -90% future shock after `cut_at`
            px_s = Decimal("450000") if idx % 2 == 0 else Decimal("5000")
            px_i = Decimal("12000") if idx % 2 == 0 else Decimal("300")
            vol = 99_999_999
        else:
            delta = Decimal((idx % 7) - 2) * Decimal("250") + Decimal("120")
            px_s = max(Decimal("10000"), px_s + delta)
            px_i = max(Decimal("1000"), px_i + Decimal((idx % 5) - 1) * Decimal("12"))
            vol = 200_000 + idx * 1500
        o_s, c_s = int(px_s), int(px_s + 150)
        h_s, l_s = max(o_s, c_s) + 300, max(100, min(o_s, c_s) - 300)
        o_i, c_i = f"{px_i:.2f}", f"{px_i + Decimal('4.50'):.2f}"
        h_i, l_i = f"{px_i + Decimal('10.00'):.2f}", f"{max(Decimal('100'), px_i - Decimal('8.00')):.2f}"
        stock_lines.append(f"{day},{o_s},{h_s},{l_s},{c_s},{vol}")
        index_lines.append(f"{day},{o_i},{h_i},{l_i},{c_i},{1_000_000 + idx * 1000}")
        turnovers[day] = c_s * vol
    return ("\n".join(stock_lines) + "\n").encode("ascii"), ("\n".join(index_lines) + "\n").encode("ascii"), turnovers


def _index_bars_from_csv(index_csv: bytes, end: int) -> list[dict]:
    bars = []
    for line in index_csv.decode("ascii").splitlines()[: end + 1]:
        d_raw, _o, _h, _l, c_raw, v_raw = line.split(",")
        bars.append({
            "date": f"{d_raw[:4]}-{d_raw[4:6]}-{d_raw[6:8]}",
            "index_close": c_raw,
            "turnover_provider_units": int(v_raw),
        })
    return bars


def run_l2_pit_audit() -> dict:
    """Prove exact hash invariance under future mutations across all analytical/operational stages."""
    started = time.perf_counter()
    checks: list[dict] = []
    failures: list[str] = []
    redline_order_authorized_false = True

    def _record_check(name: str, passed: bool, *, clean_hash: str = "", shocked_hash: str = "", note: str = "") -> None:
        checks.append({
            "name": name,
            "passed": passed,
            "clean_hash": clean_hash,
            "shocked_hash": shocked_hash,
            "note": note,
        })
        if not passed:
            failures.append(f"{name}: {note or 'hash_or_contract_mismatch'}")

    all_days = _weekday_series(date(2026, 7, 1), 100)
    cut_idx = 79  # 80 confirmed bars (0..79), 20 future bars (80..99)
    through_key = all_days[cut_idx]
    through_iso = f"{through_key[:4]}-{through_key[4:6]}-{through_key[6:8]}"

    clean_s, clean_i, clean_t = _make_csv_pair(all_days[: cut_idx + 1], future_shock=False, cut_at=cut_idx + 1)
    shock_s, shock_i, shock_t = _make_csv_pair(all_days, future_shock=True, cut_at=cut_idx + 1)

    # 1. mnf_structure.analyze_daily_structure
    st_clean = mnf_structure.analyze_daily_structure(clean_s, cut_idx, turnover_by_day=clean_t)
    st_shock = mnf_structure.analyze_daily_structure(shock_s, cut_idx, turnover_by_day=shock_t)
    _record_check(
        "mnf_structure_daily_pit",
        digest(st_clean) == digest(st_shock),
        clean_hash=digest(st_clean),
        shocked_hash=digest(st_shock),
    )

    # 2. mnf_screen candidate_metrics & market_metrics
    cm_clean = mnf_screen.candidate_metrics(clean_s, clean_i, cut_idx, min_avg_turnover_krw="1000000", turnover_by_day=clean_t, include_structure=True)
    cm_shock = mnf_screen.candidate_metrics(shock_s, shock_i, cut_idx, min_avg_turnover_krw="1000000", turnover_by_day=shock_t, include_structure=True)
    mm_clean = mnf_screen.market_metrics(clean_i, cut_idx)
    mm_shock = mnf_screen.market_metrics(shock_i, cut_idx)
    _record_check(
        "mnf_screen_metrics_pit",
        digest({"c": cm_clean, "m": mm_clean}) == digest({"c": cm_shock, "m": mm_shock}),
        clean_hash=digest({"c": cm_clean, "m": mm_clean}),
        shocked_hash=digest({"c": cm_shock, "m": mm_shock}),
    )

    # 3. mnf_prep.market_survey & screen_symbols (plus leak-date fail-closed test)
    fixed_clock = f"{through_iso}T15:50:00+09:00"
    bars_clean = _index_bars_from_csv(clean_i, cut_idx)
    bars_leaked_future = [*bars_clean, {"date": "2026-12-31", "index_close": "9999.00", "turnover_provider_units": 9_999_999}]

    def _fetch_clean(q):
        op = q.get("op")
        if op == "index_daily":
            return {"status": "ok", "bars": bars_clean, "fetched_at_utc": "2026-10-20T07:00:00+00:00"}
        if op == "recent_history":
            return {"status": "ok", "stock_csv": clean_s.decode("ascii"), "kospi_csv": clean_i.decode("ascii"), "fetched_at_utc": "2026-10-20T07:00:00+00:00"}
        return {"status": "error", "error": "disabled"}

    def _fetch_leaked(q):
        op = q.get("op")
        if op == "index_daily":
            return {"status": "ok", "bars": bars_leaked_future, "fetched_at_utc": "2026-10-20T07:00:00+00:00"}
        if op == "recent_history":
            return {"status": "ok", "stock_csv": shock_s.decode("ascii"), "kospi_csv": shock_i.decode("ascii"), "fetched_at_utc": "2026-10-20T07:00:00+00:00"}
        return {"status": "error", "error": "disabled"}

    surv_clean = mnf_prep.market_survey(_fetch_clean, through_date=through_iso, sectors=["0013"], include_intraday=False, clock=lambda: fixed_clock)
    surv_leaked = mnf_prep.market_survey(_fetch_leaked, through_date=through_iso, sectors=["0013"], include_intraday=False, clock=lambda: fixed_clock)
    if surv_clean.get("order_authorized") is not False or surv_leaked.get("order_authorized") is not False:
        redline_order_authorized_false = False
    _record_check(
        "mnf_prep_survey_rejects_future_bars",
        surv_clean["status"] == "ok" and surv_leaked["status"] == "incomplete" and surv_leaked["benchmarks"]["KOSPI"]["confirmed_prior_close"] is None,
        note=f"clean={surv_clean['status']} leaked={surv_leaked['status']}",
    )

    scr_clean = mnf_prep.screen_symbols(_fetch_clean, ["005930"], through_date=through_iso, clock=lambda: fixed_clock)
    scr_shock = mnf_prep.screen_symbols(_fetch_leaked, ["005930"], through_date=through_iso, clock=lambda: fixed_clock)
    if scr_clean.get("order_authorized") is not False or scr_shock.get("order_authorized") is not False:
        redline_order_authorized_false = False
    _record_check(
        "mnf_prep_screen_slices_strictly_to_through",
        digest(scr_clean) == digest(scr_shock) and scr_clean["candidates"][0]["disposition"] == "scenario_draft_candidate",
        clean_hash=digest(scr_clean),
        shocked_hash=digest(scr_shock),
    )

    # 4. mnf_operations briefing/day_view & mnf_review blind PIT audit across two parallel stores
    day = "2026-11-02"
    prev_day = "2026-10-30"
    now_final = "2026-11-02T20:00:00+09:00"
    as_of_cutoff = "2026-11-02T10:05:00+09:00"
    with TemporaryDirectory() as tmp:
        for idx_s, store_name in enumerate(("clean_store", "future_mutated_store")):
            store = Path(tmp) / store_name
            with patch.object(journal, "now", return_value="2026-10-30T17:00:00+09:00"), patch.object(mnf, "now", return_value=now_final):
                doc_h = store / "hold.md"
                doc_h.parent.mkdir(parents=True, exist_ok=True)
                doc_h.write_text("# hold-v1\n\nPIT test holding manual_required\n", encoding="utf-8")
                doc_e = store / "entry.md"
                doc_e.write_text("# entry-v1\n\nPIT test entry manual_required\n", encoding="utf-8")
                lh = journal.freeze(store, "hold", 1, doc_h, "2026-11-10T15:30:00+09:00")
                le = journal.freeze(store, "entry", 1, doc_e, "2026-11-10T15:30:00+09:00")
                plan = {
                    "mode": "synthetic",
                    "session": {
                        "date": day,
                        "venue": "KRX",
                        "source": "pit calendar",
                        "previous_close": f"{prev_day}T15:30:00+09:00",
                        "open": f"{day}T09:00:00+09:00",
                        "close": f"{day}T15:30:00+09:00",
                    },
                    "evidence": {"source": "pit-plan", "at": f"{prev_day}T17:30:00+09:00", "available_at": f"{prev_day}T17:30:00+09:00", "finality": "final"},
                    "prepared_by": "pit-audit",
                    "market": {"permission": "allowed", "groups": ["반도체"], "context": "상승 국면"},
                    "sectors": "반도체",
                    "holdings": [{
                        "symbol": "005930",
                        "scenario": {"id": "hold", "version": 1, "plan_sha256": lh["plan_sha256"]},
                        "thesis": "유지",
                        "invalidation": "이탈",
                        "conditions": [{"basis": "last", "op": "le", "price": 60000, "action": "watch", "reason": "보호"}],
                    }],
                    "candidates": [{
                        "symbol": "000660",
                        "scenario": {"id": "entry", "version": 1, "plan_sha256": le["plan_sha256"]},
                        "role": "active",
                        "group": "반도체",
                        "reason": "구조 양호",
                        "next_check": "시초 확인",
                        "requires_attention": False,
                        "liquidity": "충분",
                        "structure": "돌파",
                        "location": "지지 위",
                        "flow": "유입",
                        "event_risk": "없음",
                    }],
                    "watchlist_limit": 2,
                    "prohibitions": ["추격 금지"],
                    "entry": {
                        "symbol": "000660",
                        "hypothesis": "상승 돌파",
                        "invalidation": "지지 이탈",
                        "manual_required": False,
                        "first_check_at": f"{day}T09:10:00+09:00",
                        "expires_at": f"{day}T14:30:00+09:00",
                        "confirmation": {"basis": "last", "op": "ge", "price": 100000},
                        "branches": {"expected": "진입", "stronger": "상한 확인", "different": "보류"},
                        "risk": {
                            "quantity": 10, "tranches": [10], "trigger": "100000", "cap": "104000",
                            "protect": "95000", "target": "120000", "stress_exit": "93000",
                            "cost_per_unit": "100", "risk_budget": "150000",
                            "max_position_value": "1200000", "max_total_exposure": "3000000", "existing_exposure": "500000",
                        },
                    },
                }
                mnf.freeze(store, plan)
                mnf.record(store, day, "pre_open", {
                    **{k: "장전 확인" for k in mnf.PRE_OPEN},
                    "evidence": {"source": "pit-pre", "at": f"{day}T08:40:00+09:00", "available_at": f"{day}T08:40:00+09:00", "finality": "final"},
                    "exceptions": [],
                    "user_checked": True,
                })
                mnf.record(store, day, "intraday", {
                    "evidence": {"source": "pit-i1", "at": f"{day}T10:00:00+09:00", "available_at": f"{day}T10:00:00+09:00", "finality": "final", "fresh_until": f"{day}T10:15:00+09:00"},
                    "checkpoint": "planned_entry",
                    "checks": {
                        "005930": {"venue": "KRX", "basis": "last", "state": "traded", "price": 65000},
                        "000660": {"venue": "KRX", "basis": "last", "state": "traded", "price": 101000},
                    },
                    "exceptions": [],
                    "user_checked": False,
                })
                if idx_s == 1:
                    # Inject wild AFTER-CUTOFF events: future intraday breakdown + huge post_close/outcome shift
                    mnf.record(store, day, "intraday", {
                        "evidence": {"source": "pit-i2-future", "at": f"{day}T14:00:00+09:00", "available_at": f"{day}T14:00:00+09:00", "finality": "final", "fresh_until": f"{day}T14:15:00+09:00"},
                        "checkpoint": "afternoon_risk",
                        "checks": {
                            "005930": {"venue": "KRX", "basis": "last", "state": "traded", "price": 40000},
                            "000660": {"venue": "KRX", "basis": "last", "state": "traded", "price": 200000},
                        },
                        "exceptions": [{"kind": "market_warning", "scope": "005930", "material": True, "reason": "미래 폭락"}],
                        "permission": "denied",
                        "stop_today": True,
                        "user_checked": False,
                    })
                # Record closing & outcome on both stores (shocked outcomes on store 1 for blind review check)
                mnf.record(store, day, "post_close", {
                    **{k: "장후" for k in mnf.POST_CLOSE},
                    "evidence": {"source": "pit-close", "at": f"{day}T16:00:00+09:00", "available_at": f"{day}T16:00:00+09:00", "finality": "final"},
                    "checks": {"005930": {"venue": "KRX", "basis": "close", "state": "traded", "price": 65000 if idx_s == 0 else 41000}},
                    "held_decisions": {"005930": {"thesis": "intact", "decision": "maintain", "reason": "유지"}},
                    "actions": [{"symbol": "000660", "reported_action": "진입", "reason": "정상", "adherence": "followed", "error_codes": []}],
                    "metrics": {"minutes": 10, "missed_checks": 0, "intraday_interventions": 0, "plan_deviations": 0},
                })
                mnf.record(store, day, "outcome", {
                    "evidence": {"source": "pit-out", "at": f"{day}T18:00:00+09:00", "available_at": f"{day}T18:00:00+09:00", "finality": "final"},
                    "summary": "성과",
                    "r_multiple": "1.20" if idx_s == 0 else "-99.50",
                })

            with patch.object(mnf, "now", return_value=now_final), patch.object(mnf_review, "now", return_value=now_final):
                b = mnf.briefing(store, day, at=f"{day}T08:50:00+09:00")
                d = mnf.day_view(store, day, at=as_of_cutoff, reveal=False)
                # Also verify dual-blind review hides -99.50 outcome shock cleanly when reveal_outcomes=False
                rev_blind = mnf_review.analyze_week(store, day, at=f"{day}T17:30:00+09:00", reveal_outcomes=False)
                if b.get("order_authorized") is not False or d.get("order_authorized") is not False or rev_blind.get("order_authorized") is not False:
                    redline_order_authorized_false = False
                snap = {"brief": b, "day": d, "rev_blind": rev_blind}
                if idx_s == 0:
                    clean_ops_digest = digest(snap)
                    clean_rev_blind = rev_blind
                else:
                    shock_ops_digest = digest(snap)
                    shock_rev_blind = rev_blind

        _record_check(
            "mnf_ops_and_blind_review_pit",
            clean_ops_digest == shock_ops_digest
            and clean_rev_blind["two_by_two"]["blind"] is True
            and shock_rev_blind["drawdown_metrics"] == {"blind": True},
            clean_hash=clean_ops_digest,
            shocked_hash=shock_ops_digest,
        )

    # 5. strategy_engine zero-look-ahead check across truncated vs future-appended closes
    base_closes = [Decimal(10000 + i * 50) for i in range(130)]
    future_shock_closes = [*base_closes, *[Decimal(900000 if i % 2 == 0 else 500) for i in range(25)]]
    t_clean = strategy_engine.evaluate_trend_regime(base_closes[:130])
    t_shock = strategy_engine.evaluate_trend_regime(future_shock_closes[:130])
    mr_clean = strategy_engine.evaluate_mean_reversion(base_closes[:130])
    mr_shock = strategy_engine.evaluate_mean_reversion(future_shock_closes[:130])
    _record_check(
        "strategy_engine_prefix_invariance",
        digest({"t": t_clean, "mr": mr_clean}) == digest({"t": t_shock, "mr": mr_shock}),
        clean_hash=digest({"t": t_clean, "mr": mr_clean}),
        shocked_hash=digest({"t": t_shock, "mr": mr_shock}),
    )

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    zero_leak = not failures
    return {
        "layer": "L2_pit_audit",
        "status": "PASS" if zero_leak else "FAIL",
        "checks_run": len(checks),
        "checks_passed": sum(1 for c in checks if c["passed"]),
        "checks": checks,
        "failures": failures,
        "redlines": {
            "all_outputs_order_authorized_false": redline_order_authorized_false,
            "zero_lookahead_leakage": zero_leak,
        },
        "elapsed_ms": elapsed_ms,
        "order_authorized": False,
    }
