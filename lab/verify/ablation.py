"""L5 Multi-Regime Scientific Ablation, Sensitivity Surface & Counterfactual Engine (02 §6.2, §6.4)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
import math
from pathlib import Path
import time

from runtime.core import strategy_engine

REGIMES = ("bull_trend", "bear_crash", "choppy_sideways", "gap_shock", "sector_rotation")
MA_GRID = (60, 80, 100, 120, 150, 200)
VARIANTS = (
    "B0_buy_and_hold_eq",
    "S1_unfiltered_breakout",
    "S2_plus_trend_gate",
    "S3_plus_rs_momentum",
    "S4_plus_structure_vol",
    "S5_full_omega_taa",
)

_COMM_BPS = Decimal("0.00015")
_SLIP_BPS = Decimal("0.00050")
_SELL_TAX = Decimal("0.00180")
_INITIAL_CASH = Decimal("10000000")


def _generate_regime_bars(regime: str, n_days: int = 260) -> tuple[list[str], list[float], dict[str, list[dict]]]:
    """Generate deterministic multi-regime daily OHLCV bars (6 stocks + KOSPI)."""
    days: list[str] = []
    cur = date(2025, 1, 2)
    while len(days) < n_days:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        cur += timedelta(days=1)

    bench_closes: list[float] = []
    b_px = 2500.0
    for t in range(n_days):
        if t < 120:
            ret = 0.0012 + 0.006 * math.sin(t / 7.0)
        elif regime == "bull_trend":
            ret = 0.0022 + 0.008 * math.sin(t / 8.0)
        elif regime == "bear_crash":
            # Severe downtrend punctuated by periodic sharp relief rallies that punish unfiltered breakouts
            relief = 0.028 if (t % 25 in (10, 11)) else 0.0
            ret = -0.0075 + relief + 0.007 * math.sin(t / 5.0)
        elif regime == "choppy_sideways":
            ret = 0.015 * math.sin(t / 3.2)
        elif regime == "gap_shock":
            ret = -0.065 if t in (145, 185, 225) else (0.0020 + 0.007 * math.cos(t / 5.0))
        else:  # sector_rotation
            ret = 0.0015 + 0.006 * math.sin(t / 8.0)
        b_px = max(800.0, round(b_px * (1.0 + ret), 2))
        bench_closes.append(b_px)

    stocks: dict[str, list[dict]] = {}
    symbols = [f"000{i}10" for i in range(1, 7)]
    for s_idx, sym in enumerate(symbols):
        rows: list[dict] = []
        px = 40000.0 + s_idx * 8000.0
        for t in range(n_days):
            b_ret = (bench_closes[t] / bench_closes[t - 1] - 1.0) if t > 0 else 0.001
            if regime == "bull_trend":
                alpha = (0.0014 - s_idx * 0.0004) + 0.008 * math.sin((t + s_idx * 2) / 5.0)
            elif regime == "bear_crash":
                bounce = 0.032 if (t >= 120 and (t + s_idx) % 23 == 0) else 0.0
                alpha = bounce - 0.0020 * (s_idx % 3) + 0.006 * math.cos((t + s_idx) / 4.0)
            elif regime == "choppy_sideways":
                alpha = 0.022 * math.sin((t + s_idx * 2) / 2.5)
            elif regime == "gap_shock":
                gap = -0.095 if (t in (145, 185, 225) and s_idx % 2 == 0) else 0.0
                alpha = gap + 0.007 * math.sin((t + s_idx) / 4.0)
            else:  # sector_rotation: half cycle 1 leaders (0,1,2) -> half cycle 2 leaders (3,4,5)
                leader_phase = ((t - 120) // 65) % 2 if t >= 120 else 0
                is_leader = (s_idx < 3) if leader_phase == 0 else (s_idx >= 3)
                alpha = (0.0040 + 0.008 * math.sin(t / 4.5)) if is_leader else -0.0025

            prev_c = px
            open_px = max(1000.0, round(prev_c * (1.0 + alpha * 0.45 + b_ret * 0.4), 0))
            close_px = max(1000.0, round(prev_c * (1.0 + alpha + b_ret * 1.05), 0))
            high_px = round(max(open_px, close_px) * 1.012, 0)
            low_px = round(min(open_px, close_px) * 0.988, 0)
            rows.append({
                "date": days[t],
                "open": Decimal(str(int(open_px))),
                "high": Decimal(str(int(high_px))),
                "low": Decimal(str(int(low_px))),
                "close": Decimal(str(int(close_px))),
                "volume": 250_000 + (t % 11) * 20_000 + (100_000 if alpha > 0.002 else 0),
            })
            px = close_px
        stocks[sym] = rows
    return days, bench_closes, stocks


def _round_lot(cash: Decimal, price: Decimal) -> int:
    if price <= 0 or cash <= 0:
        return 0
    return int(cash // (price * (Decimal(1) + _COMM_BPS + _SLIP_BPS)))


def _simulate_variant(
    variant: str,
    days: list[str],
    bench_closes: list[float],
    stocks: dict[str, list[dict]],
    *,
    ma_period: int = 120,
    warmup: int = 120,
) -> dict:
    """Strictly causal t-close signal -> (t+1)-open fill simulation with costs & MDD."""
    symbols = sorted(stocks)
    cash = _INITIAL_CASH
    shares: dict[str, int] = {s: 0 for s in symbols}
    entry_px: dict[str, Decimal] = {}
    stop_px: dict[str, Decimal] = {}
    peak_px: dict[str, Decimal] = {}
    pending_target_weights: dict[str, Decimal] = {}
    blocked_counterfactual_rs: list[Decimal] = []

    equity_curve: list[Decimal] = []
    peak_equity = _INITIAL_CASH
    max_dd = Decimal(0)
    trades = 0
    closed_pnls: list[Decimal] = []

    for t in range(warmup, len(days)):
        # 1. Execute pending orders strictly at today's OPEN (`t+1` after `t` signal!)
        if pending_target_weights:
            # Estimate open equity for target sizing
            open_eq = cash + sum(shares[s] * stocks[s][t]["open"] for s in symbols)
            # Sells first
            for s in symbols:
                cur_q = shares[s]
                if cur_q <= 0:
                    continue
                target_w = pending_target_weights.get(s, Decimal(0))
                if target_w == 0:
                    fill_px = stocks[s][t]["open"]
                    proceeds = Decimal(cur_q) * fill_px * (Decimal(1) - _COMM_BPS - _SLIP_BPS - _SELL_TAX)
                    cost_basis = Decimal(cur_q) * entry_px[s] * (Decimal(1) + _COMM_BPS + _SLIP_BPS)
                    closed_pnls.append(proceeds - cost_basis)
                    cash += proceeds
                    shares[s] = 0
                    entry_px.pop(s, None)
                    stop_px.pop(s, None)
                    peak_px.pop(s, None)
                    trades += 1
            # Buys second
            for s in symbols:
                if shares[s] > 0:
                    continue
                target_w = pending_target_weights.get(s, Decimal(0))
                if target_w > 0:
                    budget = min(cash, open_eq * target_w)
                    fill_px = stocks[s][t]["open"]
                    qty = _round_lot(budget, fill_px)
                    if qty > 0:
                        cost = Decimal(qty) * fill_px * (Decimal(1) + _COMM_BPS + _SLIP_BPS)
                        if cost <= cash:
                            cash -= cost
                            shares[s] = qty
                            entry_px[s] = fill_px
                            peak_px[s] = fill_px
                            stop_px[s] = fill_px * Decimal("0.94")
                            trades += 1
            pending_target_weights = {}

        # Check equity at today's close
        close_eq = cash + sum(shares[s] * stocks[s][t]["close"] for s in symbols)
        equity_curve.append(close_eq)
        if close_eq >= peak_equity:
            peak_equity = close_eq
        elif peak_equity > 0:
            dd = (peak_equity - close_eq) / peak_equity
            if dd > max_dd:
                max_dd = dd

        if t == len(days) - 1:
            break  # Do not emit fake fills beyond end of sample

        # 2. Generate next-open target weights strictly from data [: t + 1]
        if variant == "B0_buy_and_hold_eq":
            if t == warmup:
                w = Decimal("1") / Decimal(len(symbols))
                pending_target_weights = {s: w for s in symbols}
            continue

        bench_slice = [Decimal(str(x)) for x in bench_closes[: t + 1]]
        trend = strategy_engine.evaluate_trend_regime(bench_slice, ma_period=ma_period)
        uptrend = trend["regime"] == "uptrend"

        rs_selected: set[str] = set()
        if variant in {"S3_plus_rs_momentum", "S4_plus_structure_vol", "S5_full_omega_taa"}:
            sym_closes = {s: [bar["close"] for bar in stocks[s][: t + 1]] for s in symbols}
            rs = strategy_engine.rank_relative_strength(sym_closes, bench_slice, lookback=20, top_k=2)
            rs_selected = set(rs["selected"])

        # Candidate breakouts & stop checks
        signals: list[dict] = []
        holdings_for_taa: list[dict] = []
        next_weights: dict[str, Decimal] = {}

        for s in symbols:
            bars_s = stocks[s][: t + 1]
            c_now = bars_s[-1]["close"]
            prior_20_close_high = max(b["close"] for b in bars_s[-21:-1])

            if shares[s] > 0:
                peak_px[s] = max(peak_px.get(s, c_now), c_now)
                if variant in {"S4_plus_structure_vol", "S5_full_omega_taa"}:
                    atr = sum(b["high"] - b["low"] for b in bars_s[-14:]) / Decimal(14)
                    trail = strategy_engine.compute_trailing_stop(
                        stop_px[s], peak_px[s], atr_14=atr, atr_mult=Decimal("2.5")
                    )
                    stop_px[s] = Decimal(trail["next_stop"])
                exit_hit = c_now <= stop_px[s] or (variant != "S1_unfiltered_breakout" and not uptrend)
                if exit_hit:
                    signals.append({"symbol": s, "kind": "protection_exit"})
                else:
                    w_held = (Decimal(shares[s]) * c_now) / close_eq
                    holdings_for_taa.append({"symbol": s, "weight": str(w_held)})
                    next_weights[s] = w_held
                continue

            # New closing Donchian-20 breakout signal
            breakout = c_now > prior_20_close_high
            if not breakout:
                continue

            # Track counterfactual 10-bar R if S5 blocks what S1 would take!
            gate_ok = True
            if variant != "S1_unfiltered_breakout" and not uptrend:
                gate_ok = False
            if gate_ok and variant in {"S3_plus_rs_momentum", "S4_plus_structure_vol", "S5_full_omega_taa"}:
                if s not in rs_selected:
                    gate_ok = False
            if gate_ok and variant in {"S4_plus_structure_vol", "S5_full_omega_taa"}:
                # Require positive 20-bar slope
                sma20 = sum(b["close"] for b in bars_s[-20:]) / Decimal(20)
                if c_now <= sma20:
                    gate_ok = False

            if not gate_ok:
                if variant == "S5_full_omega_taa" and t + 11 < len(days):
                    fut_enter = stocks[s][t + 1]["open"]
                    fut_exit = stocks[s][t + 11]["close"]
                    risk_unit = max(Decimal(1), fut_enter * Decimal("0.06"))
                    hypo_r = (fut_exit - fut_enter) / risk_unit
                    blocked_counterfactual_rs.append(hypo_r)
                continue

            if variant in {"S4_plus_structure_vol", "S5_full_omega_taa"}:
                rets = [
                    (bars_s[i]["close"] / bars_s[i - 1]["close"] - Decimal(1))
                    for i in range(max(1, len(bars_s) - 20), len(bars_s))
                ]
                vt = strategy_engine.compute_volatility_target_weight(
                    rets, target_annual_vol=Decimal("0.18"), max_weight=Decimal("0.25"), min_obs=15
                )
                w_cand = Decimal(vt["target_weight"])
            else:
                w_cand = Decimal("0.20")
            signals.append({"symbol": s, "kind": "new_entry", "weight": str(w_cand)})

        if variant == "S5_full_omega_taa":
            regime_grade = "A" if uptrend else "C"
            resolved = strategy_engine.resolve_portfolio_allocation(
                signals, regime_grade=regime_grade, holdings=holdings_for_taa
            )
            for act in resolved["actions"]:
                if act["kind"] == "protection_exit":
                    next_weights[act["symbol"]] = Decimal(0)
                elif act["kind"] == "new_entry":
                    next_weights[act["symbol"]] = Decimal(act["allocated_weight"])
        else:
            for sig in signals:
                if sig["kind"] == "protection_exit":
                    next_weights[sig["symbol"]] = Decimal(0)
                elif sig["kind"] == "new_entry":
                    next_weights[sig["symbol"]] = Decimal(sig["weight"])
            total_w = sum((v for v in next_weights.values() if v > 0), Decimal(0))
            if total_w > Decimal("1.00") and total_w > 0:
                scale = Decimal("1.00") / total_w
                next_weights = {k: (v * scale if v > 0 else v) for k, v in next_weights.items()}

        pending_target_weights = next_weights

    final_equity = equity_curve[-1] if equity_curve else _INITIAL_CASH
    cum_ret_pct = (final_equity / _INITIAL_CASH - Decimal(1)) * Decimal(100)
    mdd_pct = max_dd * Decimal(100)
    calmar = (cum_ret_pct / mdd_pct) if mdd_pct > 0 else None

    positive_pnls = sorted((p for p in closed_pnls if p > 0), reverse=True)
    top2_pnl = sum(positive_pnls[:2], Decimal(0))
    gross_pos_pnl = sum(positive_pnls, Decimal(0))
    ex_top2_equity = final_equity - top2_pnl
    ex_top2_ret_pct = (ex_top2_equity / _INITIAL_CASH - Decimal(1)) * Decimal(100)
    outlier_dep = (top2_pnl / gross_pos_pnl) if gross_pos_pnl > 0 else Decimal(0)

    return {
        "variant": variant,
        "final_equity_krw": f"{final_equity:.0f}",
        "cumulative_return_pct": f"{cum_ret_pct:.2f}",
        "ex_top2_return_pct": f"{ex_top2_ret_pct:.2f}",
        "outlier_dependency_ratio": f"{outlier_dep:.2f}",
        "max_drawdown_pct": f"{mdd_pct:.2f}",
        "calmar_ratio": f"{calmar:.2f}" if calmar is not None else "NA",
        "trades": trades,
        "closed_trades": len(closed_pnls),
        "blocked_counterfactual_count": len(blocked_counterfactual_rs),
        "blocked_counterfactual_net_r": f"{sum(blocked_counterfactual_rs, Decimal(0)):.2f}",
        "negative_balance": cash < 0 or any(q < 0 for q in shares.values()),
        "order_authorized": False,
    }


def _exploratory_local_kis_check(kis_history_root: Path | None) -> dict:
    root = kis_history_root or (Path.home() / ".local" / "share" / "investment-os" / "kis-history")
    if not root.is_dir():
        return {"status": "skipped_no_local_cache", "scope": "exploratory_small_sample_not_live_proof"}
    datasets = sorted(p for p in root.iterdir() if p.is_dir() and p.name.startswith("kis-history-"))
    if not datasets:
        return {"status": "skipped_no_local_cache", "scope": "exploratory_small_sample_not_live_proof"}
    return {
        "status": "checked_local_cache",
        "scope": "exploratory_small_sample_not_live_proof",
        "dataset_count": len(datasets),
        "sample_ids": [d.name for d in datasets[:3]],
    }


def run_l5_ablation(seed: int = 20261221, *, kis_history_root: Path | None = None) -> dict:
    """Run 5-regime x 6-variant causal ablation + MA(60..200) surface + counterfactual R."""
    started = time.perf_counter()
    _ = seed  # deterministic grid
    failures: list[str] = []
    redline_order_authorized_false = True

    matrix: dict[str, dict[str, dict]] = {}
    for regime in REGIMES:
        days, bench_closes, stocks = _generate_regime_bars(regime)
        reg_res: dict[str, dict] = {}
        for variant in VARIANTS:
            res = _simulate_variant(variant, days, bench_closes, stocks, ma_period=120, warmup=120)
            if res.get("order_authorized") is not False:
                redline_order_authorized_false = False
            if res["negative_balance"]:
                failures.append(f"{regime}/{variant}: negative_balance")
            reg_res[variant] = res
        matrix[regime] = reg_res

    # Verify crisis protection & non-degenerate trade execution invariants
    bear_b0_mdd = Decimal(matrix["bear_crash"]["B0_buy_and_hold_eq"]["max_drawdown_pct"])
    bear_s5_mdd = Decimal(matrix["bear_crash"]["S5_full_omega_taa"]["max_drawdown_pct"])
    if not bear_s5_mdd < bear_b0_mdd:
        failures.append(f"bear_crash: expected S5 MDD ({bear_s5_mdd}%) < B0 MDD ({bear_b0_mdd}%)")
    if matrix["bull_trend"]["S5_full_omega_taa"]["trades"] <= 0:
        failures.append("bull_trend/S5_full_omega_taa: expected > 0 trades")
    if matrix["sector_rotation"]["S5_full_omega_taa"]["trades"] <= 0:
        failures.append("sector_rotation/S5_full_omega_taa: expected > 0 trades")
    if matrix["bear_crash"]["S1_unfiltered_breakout"]["trades"] <= 0:
        failures.append("bear_crash/S1_unfiltered_breakout: expected > 0 relief-rally trades for ablation comparison")

    # MA(60..200) stability surface on bull_trend & bear_crash (no cherry-picking!)
    ma_surface: dict[str, dict[str, dict]] = {}
    for regime in ("bull_trend", "bear_crash"):
        days, bench_closes, stocks = _generate_regime_bars(regime, n_days=300)
        ma_surface[regime] = {
            str(ma): _simulate_variant("S2_plus_trend_gate", days, bench_closes, stocks, ma_period=ma, warmup=200)
            for ma in MA_GRID
        }

    # AlgoLab #5: Start-date rolling sensitivity (offsets 0, 5, 10, 15, 20 trading days)
    start_date_offsets = (0, 5, 10, 15, 20)
    start_date_sensitivity: dict[str, dict] = {}
    for regime in ("bull_trend", "sector_rotation"):
        days, bench_closes, stocks = _generate_regime_bars(regime, n_days=280)
        offset_rets: dict[str, str] = {}
        vals: list[Decimal] = []
        for off in start_date_offsets:
            sim = _simulate_variant("S5_full_omega_taa", days, bench_closes, stocks, ma_period=120, warmup=120 + off)
            if sim["negative_balance"]:
                failures.append(f"start_date_sensitivity/{regime}/offset={off}: negative_balance")
            offset_rets[str(off)] = sim["cumulative_return_pct"]
            vals.append(Decimal(sim["cumulative_return_pct"]))
        start_date_sensitivity[regime] = {
            "offsets": list(start_date_offsets),
            "returns_pct": offset_rets,
            "min_return_pct": f"{min(vals):.2f}",
            "max_return_pct": f"{max(vals):.2f}",
            "spread_pp": f"{(max(vals) - min(vals)):.2f}",
        }

    exploratory = _exploratory_local_kis_check(kis_history_root)
    elapsed_ms = int((time.perf_counter() - started) * 1000)

    return {
        "layer": "L5_ablation",
        "status": "PASS" if not failures else "FAIL",
        "regimes": list(REGIMES),
        "variants": list(VARIANTS),
        "ablation_matrix": matrix,
        "ma_sensitivity_surface": ma_surface,
        "start_date_sensitivity": start_date_sensitivity,
        "bear_crash_mdd_reduction_pp": f"{(bear_b0_mdd - bear_s5_mdd):.2f}",
        "exploratory_kis_history": exploratory,
        "failures": failures,
        "redlines": {
            "all_outputs_order_authorized_false": redline_order_authorized_false,
        },
        "elapsed_ms": elapsed_ms,
        "order_authorized": False,
    }
