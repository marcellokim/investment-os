"""10-year (`2018–2026`) v2.7 MNF Management Rules Ablation (`M1..M8`).

Reuses the 4 promoted v2.6 `strategy_policies` unchanged (no new entry fitting)
and tests unimplemented MNF trade/risk/regime management rules one at a time
with an exact exit-day, true ISO-week G06 1R portfolio simulator:

- `M1`: Entry over-gap-up filter (`(open[t+1] / close[t] - 1) > max_gap_up_pct`)
- `M2`: Partial TP1 (`+X R` take 50% profit, P1-first conservative same-bar rule)
        + move remaining stop to breakeven
- `M3`: Time stop (exit flat/weak trades after `N` bars without `+0.5R` or TP1)
- `M4`: Consecutive-loss streak sizing decay (`0.5x` after `k` losses; optional cooldown)
- `M5`: Intermediate 3-gear market exposure (`1.0x STRONG_BULL / 0.5x CAUTION_HALF / 0.0x BEAR`)
- `M6`: Causal 3-day bounce confirmation (`D1 -> D2 -> D3`) unlocking `0.25R` probes below SMA60
- `M7`: Counter-trend leader lane (`0.25R / max 1`, top-30 turnover + 20d breakout + RS >= +6%)
- `M8`: Winning-trade pyramiding (`+0.5x` add at `O[j+1]` after `+X R` new high, stop -> avg entry)

Anti-overfit policy (CIO Choice `2A` balanced):
- Every rule must improve (or hold Calmar within `-0.01` while cutting MDD >= `1.5%p`)
  on **BOTH** IS (`2018–2022`) AND OOS (`2023–2026`).
- Greedy combination keeps a rule only if its marginal addition does not hurt OOS
  Calmar/MDD balance.
- `order_authorized: False` always.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo

from lab.scenarios import oos_ablation_5y as ab
from lab.scenarios import v26_strategy_veto_matrix as v26

SEOUL = ZoneInfo("Asia/Seoul")
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = REPO_ROOT / ".local" / "datasets" / "krx-pit-5y" / "pit.sqlite3"
DEFAULT_REGISTRY = REPO_ROOT / "runtime" / "analysis" / "calibrated_registry.json"
DEFAULT_REPORT = REPO_ROOT / "lab" / "scenarios" / "krx-v27-management-ablation-report.md"
DEFAULT_JSON = REPO_ROOT / ".local" / "models" / "v27_management_ablation.json"
MODEL_VERSION = "lgbm_reg_v25"
IS_END_DATE = "2022-12-29"
VETO_PCT = 25.0


def _iso_week_id(day_iso: str) -> tuple[int, int]:
    iso = date.fromisoformat(day_iso).isocalendar()
    return (iso.year, iso.week)


def _compute_ks11_arrays(conn: sqlite3.Connection, days: list[str]) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    T = len(days)
    day_idx = {d: i for i, d in enumerate(days)}
    op = np.full(T, np.nan, dtype=np.float64)
    hi = np.full(T, np.nan, dtype=np.float64)
    lo = np.full(T, np.nan, dtype=np.float64)
    cl = np.full(T, np.nan, dtype=np.float64)
    rows = conn.execute(
        "SELECT day, open, high, low, close FROM index_ohlcv WHERE index_code = 'KS11' ORDER BY day ASC"
    ).fetchall()
    for r in rows:
        idx = day_idx.get(str(r["day"]))
        if idx is None:
            continue
        op[idx] = float(r["open"] or np.nan)
        hi[idx] = float(r["high"] or np.nan)
        lo[idx] = float(r["low"] or np.nan)
        cl[idx] = float(r["close"] or np.nan)

    sma20 = np.full(T, np.nan, dtype=np.float64)
    sma60 = np.full(T, np.nan, dtype=np.float64)
    ret1d = np.full(T, np.nan, dtype=np.float64)
    ret5d = np.full(T, np.nan, dtype=np.float64)
    for t in range(T):
        if t >= 19 and np.all(np.isfinite(cl[t - 19 : t + 1])):
            sma20[t] = float(cl[t - 19 : t + 1].mean())
        if t >= 59 and np.all(np.isfinite(cl[t - 59 : t + 1])):
            sma60[t] = float(cl[t - 59 : t + 1].mean())
        if t >= 1 and np.isfinite(cl[t]) and np.isfinite(cl[t - 1]) and cl[t - 1] > 0:
            ret1d[t] = (cl[t] / cl[t - 1] - 1.0) * 100.0
        if t >= 5 and np.isfinite(cl[t]) and np.isfinite(cl[t - 5]) and cl[t - 5] > 0:
            ret5d[t] = (cl[t] / cl[t - 5] - 1.0) * 100.0
    return {
        "open": op, "high": hi, "low": lo, "close": cl,
        "sma20": sma20, "sma60": sma60, "ret1d": ret1d, "ret5d": ret5d,
    }


def _compute_breadth_and_gear(
    data: dict[str, Any],
    ks: dict[str, Any],
    liquid,
) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    C = data["C"]
    T, _N = C.shape
    adv_ratio = np.full(T, np.nan, dtype=np.float64)
    for t in range(1, T):
        m = liquid[t] & np.isfinite(C[t]) & np.isfinite(C[t - 1]) & (C[t - 1] > 0)
        cnt = int(m.sum())
        if cnt >= 20:
            adv_ratio[t] = float((C[t, m] > C[t - 1, m]).sum()) / cnt

    # M5: 3-gear market exposure state
    # 0 = BEAR_DEFENSIVE, 1 = CAUTION_HALF, 2 = STRONG_BULL
    gear = np.ones(T, dtype=np.int8)
    cl, s20, s60, r1 = ks["close"], ks["sma20"], ks["sma60"], ks["ret1d"]
    for t in range(T):
        if not (np.isfinite(cl[t]) and np.isfinite(s60[t])):
            gear[t] = 1
            continue
        if cl[t] < s60[t]:
            gear[t] = 0
            continue
        adv = adv_ratio[t] if np.isfinite(adv_ratio[t]) else 0.5
        s20_ok = np.isfinite(s20[t])
        concentrated_illusion = np.isfinite(r1[t]) and r1[t] > 0.25 and adv < 0.45
        if s20_ok and cl[t] >= s20[t] and s20[t] >= s60[t] and adv >= 0.45 and not concentrated_illusion:
            gear[t] = 2
        elif (s20_ok and cl[t] < s20[t]) or adv < 0.42 or concentrated_illusion:
            gear[t] = 1
        else:
            gear[t] = 2

    # M6: Causal D1 -> D2 -> D3 bounce shift confirmation while KS11 < SMA60
    bounce_active = np.zeros(T, dtype=bool)
    op, hi, lo = ks["open"], ks["high"], ks["low"]
    stage = 0  # 0=none, 1=d1_seen, 2=d2_seen, 3=active
    d1_low = np.nan
    d1_open = np.nan
    d1_high = np.nan
    active_ttl = 0
    for t in range(1, T):
        if not (np.isfinite(cl[t]) and np.isfinite(s60[t])):
            stage = 0
            continue
        if cl[t] >= s60[t]:
            stage = 0
            active_ttl = 0
            continue
        adv = adv_ratio[t] if np.isfinite(adv_ratio[t]) else 0.0
        if stage == 3:
            if cl[t] >= d1_low and active_ttl > 0:
                bounce_active[t] = True
                active_ttl -= 1
            else:
                stage = 0
                active_ttl = 0
            continue
        if stage == 1:
            if np.isfinite(lo[t]) and lo[t] >= d1_low and cl[t] >= d1_open:
                stage = 2
                continue
            stage = 0
        elif stage == 2:
            if cl[t] > d1_high and adv >= 0.50:
                stage = 3
                active_ttl = 4  # current bar + 4 more = up to 5 bars
                bounce_active[t] = True
                continue
            if not (np.isfinite(lo[t]) and lo[t] >= d1_low and cl[t] >= d1_open):
                stage = 0
            else:
                continue
        if stage == 0 and np.isfinite(r1[t]) and r1[t] >= 1.2 and adv >= 0.55 and np.isfinite(lo[t]) and np.isfinite(op[t]) and np.isfinite(hi[t]):
            stage = 1
            d1_low = float(lo[t])
            d1_open = float(op[t])
            d1_high = float(hi[t])

    return {"adv_ratio": adv_ratio, "gear": gear, "bounce_active": bounce_active}


def _compute_counter_trend_leader_mask(
    data: dict[str, Any],
    ks: dict[str, Any],
    liquid,
    ml_pass_bot25,
    not_t35_overheat,
):
    """M7: Top-30 turnover + 20-bar breakout + strong close + 5d RS >= +6% vs KS11 below SMA60."""
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    O, H, L, C, TO = data["O"], data["H"], data["L"], data["C"], data["TO"]
    T, N = C.shape
    df_H = pd.DataFrame(H)
    df_C = pd.DataFrame(C)
    hi20_prev = df_H.rolling(20, min_periods=20).max().shift(1).to_numpy()
    c_lag5 = df_C.shift(5).to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        rng = H - L
        c_pos = np.where(rng > 0, (C - L) / rng, 0.5)
        ret5 = np.where(c_lag5 > 0, (C / c_lag5 - 1.0) * 100.0, np.nan)

    ks_below_sma60 = np.isfinite(ks["close"]) & np.isfinite(ks["sma60"]) & (ks["close"] < ks["sma60"])
    mask = np.zeros((T, N), dtype=bool)
    for t in range(25, T):
        if not ks_below_sma60[t] or not np.isfinite(ks["ret5d"][t]):
            continue
        elig = liquid[t] & np.isfinite(TO[t]) & (TO[t] > 0)
        idxs = np.where(elig)[0]
        if len(idxs) == 0:
            continue
        top30 = idxs[np.argsort(-TO[t, idxs])[:30]]
        rs_ok = np.isfinite(ret5[t, top30]) & ((ret5[t, top30] - ks["ret5d"][t]) >= 6.0)
        bo_ok = np.isfinite(hi20_prev[t, top30]) & (C[t, top30] > hi20_prev[t, top30]) & (C[t, top30] > O[t, top30])
        cp_ok = c_pos[t, top30] >= 0.70
        ok = rs_ok & bo_ok & cp_ok & ml_pass_bot25[t, top30] & not_t35_overheat[t, top30]
        if np.any(ok):
            mask[t, top30[ok]] = True
    return mask


def _compute_v27_forward_outcomes(
    O,
    H,
    L,
    C,
    *,
    max_hold: int = ab.MAX_HOLD_BARS,
    cost_pct: float = ab.ROUND_TRIP_COST_PCT,
    max_gap_up_pct: float | None = None,
    min_gap_down_pct: float | None = None,
    partial_tp1_r: float | None = None,
    partial_frac: float = 0.5,
    move_stop_to_be: bool = True,
    time_stop_bars: int | None = None,
    pyramid_r_trigger: float | None = None,
    pyramid_add_frac: float = 0.5,
):
    """Causal forward outcomes with exact exit-bar offset and optional M1/M2/M3/M8 rules."""
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    T, N = C.shape
    ret_pct = np.full((T, N), np.nan, dtype=np.float32)
    r_mult = np.full((T, N), np.nan, dtype=np.float32)
    init_risk_pct = np.full((T, N), np.nan, dtype=np.float32)
    exit_offset = np.full((T, N), 0, dtype=np.int16)
    gap_skipped = np.zeros((T, N), dtype=bool)

    low5 = pd.DataFrame(L).rolling(5, min_periods=1).min().to_numpy(dtype=np.float64)
    low10 = pd.DataFrame(L).rolling(10, min_periods=1).min().to_numpy(dtype=np.float64)

    for t in range(20, T - max_hold - 1):
        entry = O[t + 1]
        prev_c = C[t]
        valid = np.isfinite(entry) & (entry > 0.0) & np.isfinite(prev_c) & (prev_c > 0.0)
        if not np.any(valid):
            continue

        # M1: Entry gap filter
        if max_gap_up_pct is not None or min_gap_down_pct is not None:
            gap_pct = (entry / prev_c) - 1.0
            skip = np.zeros(N, dtype=bool)
            if max_gap_up_pct is not None:
                skip |= valid & (gap_pct > max_gap_up_pct)
            if min_gap_down_pct is not None:
                skip |= valid & (gap_pct < min_gap_down_pct)
            if np.any(skip):
                gap_skipped[t, skip] = True
                valid &= ~skip
        if not np.any(valid):
            continue

        stop0 = np.maximum(np.where(np.isfinite(low5[t]), low5[t], entry * 0.93), entry * 0.93)
        stop0 = np.minimum(stop0, entry * 0.99)
        risk = entry - stop0
        valid &= np.isfinite(risk) & (risk > 0.0)
        if not np.any(valid):
            continue

        exited = ~valid
        exit_off = np.zeros(N, dtype=np.int16)
        trail_on = np.zeros(N, dtype=bool)
        trail_stop = stop0.copy()
        stop_active = stop0.copy()

        # M2: Partial TP1 state
        tp1_done = np.zeros(N, dtype=bool)
        tp1_ret_gross = np.zeros(N, dtype=np.float64)
        tp1_px = entry + partial_tp1_r * risk if partial_tp1_r is not None else None
        rem_exit_px = np.full(N, np.nan, dtype=np.float64)

        # M8: Pyramid state (profit expressed relative to initial 1.0x notional)
        pyr_armed = np.zeros(N, dtype=bool)
        pyr_done = np.zeros(N, dtype=bool)
        pyr_entry = np.full(N, np.nan, dtype=np.float64)
        max_close_seen = entry.copy()

        for step in range(max_hold):
            j = t + 1 + step
            active = ~exited
            if not np.any(active):
                break
            op_j, hi_j, lo_j, cl_j = O[j], H[j], L[j], C[j]
            ok_j = np.isfinite(cl_j) & np.isfinite(lo_j) & np.isfinite(op_j) & np.isfinite(hi_j)

            # M8: Execute scheduled pyramid add at O[j] (scheduled at close of j-1)
            if pyramid_r_trigger is not None and np.any(active & pyr_armed & ok_j):
                exec_add = active & pyr_armed & ok_j & (op_j > 0.0)
                if np.any(exec_add):
                    pyr_entry[exec_add] = op_j[exec_add]
                    pyr_done[exec_add] = True
                    avg_entry = (entry[exec_add] + pyramid_add_frac * op_j[exec_add]) / (1.0 + pyramid_add_frac)
                    stop_active[exec_add] = np.maximum(stop_active[exec_add], avg_entry)
                pyr_armed[active] = False

            # P1-first conservative check: intraday hard stop BEFORE TP1
            hit_init = active & ok_j & (lo_j <= stop_active)
            if np.any(hit_init):
                rem_exit_px[hit_init] = np.minimum(op_j[hit_init], stop_active[hit_init])
                exited[hit_init] = True
                exit_off[hit_init] = j - t

            still = active & ~hit_init & ok_j

            # M2: Partial TP1 check on intraday high (only if not stopped out on bar j)
            if tp1_px is not None and np.any(still & ~tp1_done):
                hit_tp1 = still & ~tp1_done & (hi_j >= tp1_px)
                if np.any(hit_tp1):
                    fill_tp1 = np.maximum(op_j[hit_tp1], tp1_px[hit_tp1])
                    tp1_ret_gross[hit_tp1] = (fill_tp1 / entry[hit_tp1] - 1.0) * 100.0
                    tp1_done[hit_tp1] = True
                    if move_stop_to_be:
                        stop_active[hit_tp1] = np.maximum(stop_active[hit_tp1], entry[hit_tp1])

            # Close-confirmed trailing stop
            hit_trail = still & trail_on & (cl_j <= trail_stop)
            if np.any(hit_trail):
                rem_exit_px[hit_trail] = cl_j[hit_trail]
                exited[hit_trail] = True
                exit_off[hit_trail] = j - t

            alive = still & ~hit_trail

            # M3: Time stop for stagnant trades
            if time_stop_bars is not None and step == time_stop_bars - 1 and np.any(alive):
                stagnant = alive & ~tp1_done & ~trail_on & (cl_j <= entry * 1.005)
                if np.any(stagnant):
                    rem_exit_px[stagnant] = cl_j[stagnant]
                    exited[stagnant] = True
                    exit_off[stagnant] = j - t
                    alive = alive & ~stagnant

            if np.any(alive):
                # Activate / update 10-bar low trailing stop once close >= +0.5R
                activate = alive & ~trail_on & ((cl_j - entry) >= 0.5 * risk)
                trail_on |= activate
                upd = alive & trail_on & np.isfinite(low10[j])
                trail_stop[upd] = np.maximum(trail_stop[upd], low10[j][upd])

                # M8: Arm pyramid add for next open when winning close makes new high within first 6 bars
                if pyramid_r_trigger is not None and step <= 5 and step < max_hold - 1:
                    can_arm = (
                        alive
                        & ~pyr_done
                        & ~tp1_done
                        & (cl_j >= entry + pyramid_r_trigger * risk)
                        & (cl_j > max_close_seen)
                    )
                    if np.any(can_arm):
                        pyr_armed[can_arm] = True
                max_close_seen = np.where(alive, np.maximum(max_close_seen, cl_j), max_close_seen)

        # Max-hold exit for survivors
        rem = ~exited
        if np.any(rem):
            last_cl = C[t + max_hold]
            ok_last = rem & np.isfinite(last_cl)
            rem_exit_px[ok_last] = last_cl[ok_last]
            exit_off[ok_last] = max_hold

        done = valid & np.isfinite(rem_exit_px)
        if np.any(done):
            rem_gross = (rem_exit_px[done] / entry[done] - 1.0) * 100.0
            if partial_tp1_r is not None:
                tp_hit = tp1_done[done]
                gross = np.where(
                    tp_hit,
                    partial_frac * tp1_ret_gross[done] + (1.0 - partial_frac) * rem_gross,
                    rem_gross,
                )
            else:
                gross = rem_gross
            net_pct = gross - cost_pct

            if pyramid_r_trigger is not None:
                pd_d = pyr_done[done]
                if np.any(pd_d):
                    p_en = pyr_entry[done]
                    p_ex = rem_exit_px[done]
                    add_net = pyramid_add_frac * ((p_ex / np.where(pd_d, p_en, 1.0) - 1.0) * 100.0 - cost_pct)
                    net_pct = np.where(pd_d, net_pct + add_net, net_pct)

            r_pct_den = (risk[done] / entry[done]) * 100.0
            ret_pct[t, done] = net_pct.astype(np.float32)
            r_mult[t, done] = (net_pct / np.maximum(r_pct_den, 0.25)).astype(np.float32)
            init_risk_pct[t, done] = r_pct_den.astype(np.float32)
            exit_offset[t, done] = exit_off[done]

    return ret_pct, r_mult, init_risk_pct, exit_offset, gap_skipped


def _simulate_v27_portfolio(
    data: dict[str, Any],
    policies: list[dict[str, Any]],
    mask_by_sid: dict[str, Any],
    ret_pct,
    init_risk_pct,
    exit_offset,
    ml_pct,
    *,
    start_idx: int,
    end_idx: int,
    gear_arr=None,
    use_market_gear: bool = False,
    bounce_active=None,
    use_bounce_3d: bool = False,
    loss_streak_k: int | None = None,
    loss_streak_mult: float = 0.5,
    cooldown_at_k: int | None = None,
    cooldown_days: int = 0,
    leader_mask=None,
    use_counter_trend_leader: bool = False,
    use_exact_iso_week: bool = True,
) -> dict[str, Any]:
    """Exact exit-day, ISO-week CB G06 1R portfolio simulator for v2.7."""
    import numpy as np  # noqa: PLC0415

    days = data["days"]
    TO = data["TO"]
    init_eq = 100_000_000.0
    eq = init_eq
    peak = init_eq
    max_dd = 0.0
    trades = 0
    wins = 0
    exp_trades = 0
    cb_daily_hits = 0
    cb_weekly_hits = 0
    weekly_pnl = 0.0
    cur_week: Any = None
    consecutive_losses = 0
    cooldown_left = 0
    decay_trades = 0
    half_gear_trades = 0
    m6_trades = 0
    m7_trades = 0

    open_positions: list[tuple[int, float, float, bool]] = []  # (exit_t, pnl, risk, is_exp)
    trades_by_strat: dict[str, int] = {p["strategy_id"]: 0 for p in policies}
    if use_counter_trend_leader:
        trades_by_strat["M7_COUNTER_TREND_LEADER"] = 0

    # For positive-year count (mark realized PnL by exit year)
    yr_pnl: dict[str, float] = {}
    yr_trades: dict[str, int] = {}

    # Pre-split base policies and optional M6 fallback masks
    sma60_sids = {p["strategy_id"] for p in policies if p.get("market_gate") == "ks11_sma60"}

    for t in range(start_idx, end_idx):
        day_s = days[t]
        wk = _iso_week_id(day_s) if use_exact_iso_week else day_s[:7]
        if wk != cur_week:
            cur_week = wk
            weekly_pnl = 0.0

        still_open = []
        day_pnl = 0.0
        closed_today: list[float] = []
        for ex_t, pnl_krw, rk_krw, is_exp in open_positions:
            if ex_t <= t:
                eq += pnl_krw
                day_pnl += pnl_krw
                weekly_pnl += pnl_krw
                closed_today.append(pnl_krw)
                yr_key = day_s[:4]
                yr_pnl[yr_key] = yr_pnl.get(yr_key, 0.0) + pnl_krw
                yr_trades[yr_key] = yr_trades.get(yr_key, 0) + 1
            else:
                still_open.append((ex_t, pnl_krw, rk_krw, is_exp))
        open_positions = still_open

        for pnl_krw in closed_today:
            if pnl_krw > 0:
                consecutive_losses = 0
                wins += 1
            else:
                consecutive_losses += 1
                if cooldown_at_k is not None and cooldown_days > 0 and consecutive_losses >= cooldown_at_k:
                    cooldown_left = max(cooldown_left, cooldown_days)

        if eq > peak:
            peak = eq
        if peak > 0:
            max_dd = max(max_dd, (peak - eq) / peak * 100.0)

        one_r = eq * 0.015
        if one_r <= 0:
            break
        if day_pnl <= -3.0 * one_r:
            cb_daily_hits += 1
            continue
        if weekly_pnl <= -6.0 * one_r:
            cb_weekly_hits += 1
            continue
        if cooldown_left > 0:
            cooldown_left -= 1
            continue

        # Dynamic risk multipliers (M4 loss-streak, M5 market gear)
        ls_mult = 1.0
        if loss_streak_k is not None and consecutive_losses >= loss_streak_k:
            ls_mult = loss_streak_mult

        g_val = int(gear_arr[t]) if (use_market_gear and gear_arr is not None) else 2
        m_gear_mult = 1.0 if (not use_market_gear or g_val == 2) else 0.5
        b3_on = bool(use_bounce_3d and bounce_active is not None and bounce_active[t])

        open_r_used = sum(p[2] for p in open_positions)
        exp_r_used = sum(p[2] for p in open_positions if p[3])
        if open_r_used >= 6.0 * one_r:
            continue

        merged: dict[int, tuple[float, str, float, float, str]] = {}  # si -> (cap_r, sid, ml, tov, tag)
        for pol in policies:
            sid = pol["strategy_id"]
            base_cap_r = float(pol["routing_risk_cap_r"])
            quota = int(pol["max_daily_candidates"])
            m_arr = mask_by_sid[sid][t]
            tag = "base"
            if use_bounce_3d and b3_on and sid in sma60_sids and f"__M6__{sid}" in mask_by_sid:
                # Below SMA60 with confirmed 3-day bounce -> unlock 0.25R probe
                m_m6 = mask_by_sid[f"__M6__{sid}"][t]
                m_use = m_arr | m_m6
                eff_cap = 0.25 if not np.any(m_arr) and np.any(m_m6) else base_cap_r
                tag = "m6" if eff_cap == 0.25 and sid not in ("", ) and base_cap_r > 0.25 else tag
            else:
                m_use = m_arr
                eff_cap = base_cap_r

            m = m_use & np.isfinite(ret_pct[t]) & np.isfinite(init_risk_pct[t]) & (exit_offset[t] > 0)
            cands = np.where(m)[0]
            if len(cands) == 0:
                continue
            mls = np.where(np.isfinite(ml_pct[t, cands]), ml_pct[t, cands], -1.0)
            tovs = np.where(np.isfinite(TO[t, cands]), TO[t, cands], 0.0)
            order = np.lexsort((-tovs, -mls))[:quota]
            for idx_pos in order:
                si = int(cands[idx_pos])
                c_tag = tag
                c_cap = eff_cap
                if use_bounce_3d and b3_on and sid in sma60_sids and not m_arr[si]:
                    c_cap = 0.25
                    c_tag = "m6"
                prev = merged.get(si)
                if prev is None or c_cap > prev[0]:
                    merged[si] = (c_cap, sid, float(mls[idx_pos]), float(tovs[idx_pos]), c_tag)

        # M7: Counter-trend leader lane (0.25R / max 1 below SMA60)
        if use_counter_trend_leader and leader_mask is not None:
            m7 = leader_mask[t] & np.isfinite(ret_pct[t]) & np.isfinite(init_risk_pct[t]) & (exit_offset[t] > 0)
            c7 = np.where(m7)[0]
            if len(c7) > 0:
                mls7 = np.where(np.isfinite(ml_pct[t, c7]), ml_pct[t, c7], -1.0)
                tovs7 = np.where(np.isfinite(TO[t, c7]), TO[t, c7], 0.0)
                idx7 = int(c7[np.lexsort((-tovs7, -mls7))[0]])
                if idx7 not in merged:
                    merged[idx7] = (0.25, "M7_COUNTER_TREND_LEADER", float(mls7[0]), float(tovs7[0]), "m7")

        ranked = sorted(merged.items(), key=lambda kv: (-kv[1][0], -kv[1][2], -kv[1][3]))
        for si, (cap_r, sid, _ml_s, _tov_s, tag) in ranked:
            # Apply M4 + M5 multipliers (never amplify above cap_r)
            eff_mult = ls_mult * m_gear_mult
            is_exp = (cap_r <= 0.25) or (tag in ("m6", "m7"))
            trade_r_budget = one_r * cap_r * eff_mult
            if open_r_used + trade_r_budget > 6.0 * one_r:
                continue
            if is_exp and exp_r_used + trade_r_budget > 1.0 * one_r:
                continue
            risk_frac = max(float(init_risk_pct[t, si]) / 100.0, 0.01)
            notional = min(trade_r_budget / risk_frac, eq * 0.25 * m_gear_mult)
            actual_risk = notional * risk_frac
            pnl = notional * (float(ret_pct[t, si]) / 100.0)
            ex_t = t + int(exit_offset[t, si])
            open_positions.append((ex_t, pnl, actual_risk, is_exp))
            open_r_used += actual_risk
            if is_exp:
                exp_r_used += actual_risk
                exp_trades += 1
            if ls_mult < 1.0:
                decay_trades += 1
            if m_gear_mult < 1.0:
                half_gear_trades += 1
            if tag == "m6":
                m6_trades += 1
            if tag == "m7":
                m7_trades += 1
            trades += 1
            trades_by_strat[sid] = trades_by_strat.get(sid, 0) + 1

    for _ex_t, pnl_krw, _rk, _ie in open_positions:
        eq += pnl_krw
        if pnl_krw > 0:
            wins += 1
    if eq > peak:
        peak = eq
    if peak > 0:
        max_dd = max(max_dd, (peak - eq) / peak * 100.0)

    years_n = max((end_idx - start_idx) / 252.0, 0.5)
    cagr = ((eq / init_eq) ** (1.0 / years_n) - 1.0) * 100.0 if eq > 0 else -100.0
    calmar = round(cagr / max_dd, 3) if max_dd > 0 else 0.0
    pos_yrs = sum(1 for y, p in yr_pnl.items() if p > 0)
    tot_yrs = len(yr_pnl)
    return {
        "final_equity_krw": int(round(eq)),
        "cagr_pct": round(cagr, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "calmar": calmar,
        "trades": trades,
        "win_rate": round(wins / trades, 4) if trades > 0 else 0.0,
        "exploratory_trades": exp_trades,
        "decay_trades": decay_trades,
        "half_gear_trades": half_gear_trades,
        "m6_trades": m6_trades,
        "m7_trades": m7_trades,
        "cb_daily_hits": cb_daily_hits,
        "cb_weekly_hits": cb_weekly_hits,
        "positive_years": f"{pos_yrs}/{tot_yrs}",
        "trades_by_strategy": trades_by_strat,
    }


def _passes_window(cand: dict[str, Any], base: dict[str, Any]) -> bool:
    dc = cand["calmar"] - base["calmar"]
    dm = base["max_drawdown_pct"] - cand["max_drawdown_pct"]  # positive = MDD reduced
    if dc >= 0.005:
        return True
    if dc >= -0.010 and dm >= 1.5:
        return True
    return False


def _passes_both(res: dict[str, Any], base: dict[str, Any]) -> bool:
    return _passes_window(res["is"], base["is"]) and _passes_window(res["oos"], base["oos"])


def _balanced_score(res: dict[str, Any], base: dict[str, Any]) -> float:
    is_dc = res["is"]["calmar"] - base["is"]["calmar"]
    oos_dc = res["oos"]["calmar"] - base["oos"]["calmar"]
    is_dm = (base["is"]["max_drawdown_pct"] - res["is"]["max_drawdown_pct"]) / 10.0
    oos_dm = (base["oos"]["max_drawdown_pct"] - res["oos"]["max_drawdown_pct"]) / 10.0
    return round(min(is_dc, oos_dc) * 2.0 + (is_dc + oos_dc) * 0.5 + (is_dm + oos_dm) * 0.25, 4)


def run_ablation(
    db_path: Path = DEFAULT_DB,
    registry_path: Path = DEFAULT_REGISTRY,
    report_path: Path = DEFAULT_REPORT,
    json_out: Path = DEFAULT_JSON,
) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    reg = json.loads(registry_path.read_text(encoding="utf-8"))
    pol_map = reg.get("strategy_policies") or {}
    policies = list(pol_map.values())
    if not policies:
        raise RuntimeError("No promoted strategy_policies found in calibrated_registry.json")

    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        data = ab._build_matrices(conn)
        days, symbols, T, N = data["days"], data["symbols"], data["T"], data["N"]
        day_idx, sym_idx = data["day_idx"], data["sym_idx"]
        ks = _compute_ks11_arrays(conn, days)

        ml_pct = np.full((T, N), np.nan, dtype=np.float32)
        for r in conn.execute(
            "SELECT day, symbol, percentile FROM ml_rank_scores WHERE model_version = ?",
            (MODEL_VERSION,),
        ):
            ti = day_idx.get(r["day"])
            si = sym_idx.get(r["symbol"])
            if ti is not None and si is not None:
                ml_pct[ti, si] = float(r["percentile"])

        vec = v26._compute_all_v26_signals(conn, data)
    finally:
        conn.close()

    sigs, filters, liquid = vec["signals"], vec["filters"], vec["liquid"]
    ml_pass_bot25 = (~np.isfinite(ml_pct)) | (ml_pct > VETO_PCT)
    ctx = _compute_breadth_and_gear(data, ks, liquid)
    leader_mask = _compute_counter_trend_leader_mask(
        data, ks, liquid, ml_pass_bot25, filters["not_t35_overheat"]
    )

    # Build exact policy masks (and M6 bounce-unlocked masks for SMA60 strategies)
    mask_by_sid: dict[str, Any] = {}
    for pol in policies:
        sid = pol["strategy_id"]
        m = sigs[pol["base_technique"]].copy()
        if pol.get("require_weekly_mtf_up"):
            m &= filters["weekly_mtf"]
        ml_v = pol.get("ml_veto") or {}
        if ml_v.get("enabled"):
            m &= ml_pass_bot25
        if (pol.get("t35_overheat_veto") or {}).get("enabled"):
            m &= filters["not_t35_overheat"]

        mg = pol.get("market_gate")
        if mg == "ks11_sma60":
            mask_by_sid[sid] = m & filters["ks11_sma60"]
            # M6 unlocks same signal when bounce_active is True (strictly below SMA60)
            m6 = m & (~filters["ks11_sma60"]) & np.broadcast_to(ctx["bounce_active"][:, None], (T, N))
            mask_by_sid[f"__M6__{sid}"] = m6
        elif mg == "ks11_regime":
            mask_by_sid[sid] = m & filters["ks11_regime"]
        else:
            mask_by_sid[sid] = m

    win_start = next(i for i, d in enumerate(days) if d >= "2018-01-01")
    is_end_idx = max(i for i, d in enumerate(days) if d <= IS_END_DATE)
    oos_start_idx = min(T - 1, is_end_idx + ab.EMBARGO_BARS + 1)
    win_end = T - ab.MAX_HOLD_BARS - 1

    outcome_cache: dict[tuple, tuple] = {}

    def get_outcomes(oc_cfg: dict[str, Any]):
        key = tuple(sorted(oc_cfg.items()))
        if key not in outcome_cache:
            outcome_cache[key] = _compute_v27_forward_outcomes(
                data["O"], data["H"], data["L"], data["C"], **oc_cfg
            )
        return outcome_cache[key]

    def eval_cfg(name: str, family: str, oc_cfg: dict[str, Any], pf_cfg: dict[str, Any]) -> dict[str, Any]:
        rp, _rm, ir, eo, _gs = get_outcomes(oc_cfg)
        full = _simulate_v27_portfolio(
            data, policies, mask_by_sid, rp, ir, eo, ml_pct,
            start_idx=win_start, end_idx=win_end,
            gear_arr=ctx["gear"], bounce_active=ctx["bounce_active"], leader_mask=leader_mask,
            **pf_cfg,
        )
        is_r = _simulate_v27_portfolio(
            data, policies, mask_by_sid, rp, ir, eo, ml_pct,
            start_idx=win_start, end_idx=is_end_idx + 1,
            gear_arr=ctx["gear"], bounce_active=ctx["bounce_active"], leader_mask=leader_mask,
            **pf_cfg,
        )
        oos_r = _simulate_v27_portfolio(
            data, policies, mask_by_sid, rp, ir, eo, ml_pct,
            start_idx=oos_start_idx, end_idx=win_end,
            gear_arr=ctx["gear"], bounce_active=ctx["bounce_active"], leader_mask=leader_mask,
            **pf_cfg,
        )
        return {"name": name, "family": family, "oc_cfg": oc_cfg, "pf_cfg": pf_cfg, "full": full, "is": is_r, "oos": oos_r}

    # Baseline (exact exit-day + true ISO week CB)
    base = eval_cfg("v27_baseline", "BASE", {}, {})
    print(f"[v27] BASE full={base['full']['cagr_pct']}%/{base['full']['max_drawdown_pct']}%/{base['full']['calmar']} "
          f"IS={base['is']['cagr_pct']}%/{base['is']['max_drawdown_pct']}%/{base['is']['calmar']} "
          f"OOS={base['oos']['cagr_pct']}%/{base['oos']['max_drawdown_pct']}%/{base['oos']['calmar']}", flush=True)

    # Pre-registered single-change candidates for M1..M8
    candidates: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = [
        # M1: Entry over-gap-up filter
        ("M1_gap_2.5pct", "M1", {"max_gap_up_pct": 0.025}, {}),
        ("M1_gap_3.5pct", "M1", {"max_gap_up_pct": 0.035}, {}),
        ("M1_gap_5.0pct", "M1", {"max_gap_up_pct": 0.050}, {}),
        ("M1_gap_3.5_dn4", "M1", {"max_gap_up_pct": 0.035, "min_gap_down_pct": -0.04}, {}),
        # M2: Partial TP1 + move stop to breakeven
        ("M2_tp1_1.5R", "M2", {"partial_tp1_r": 1.5, "partial_frac": 0.5, "move_stop_to_be": True}, {}),
        ("M2_tp1_2.0R", "M2", {"partial_tp1_r": 2.0, "partial_frac": 0.5, "move_stop_to_be": True}, {}),
        ("M2_tp1_2.5R", "M2", {"partial_tp1_r": 2.5, "partial_frac": 0.5, "move_stop_to_be": True}, {}),
        # M3: Time stop
        ("M3_time_5d", "M3", {"time_stop_bars": 5}, {}),
        ("M3_time_7d", "M3", {"time_stop_bars": 7}, {}),
        ("M3_time_10d", "M3", {"time_stop_bars": 10}, {}),
        # M4: Loss-streak decay
        ("M4_loss2_half", "M4", {}, {"loss_streak_k": 2, "loss_streak_mult": 0.5}),
        ("M4_loss3_half", "M4", {}, {"loss_streak_k": 3, "loss_streak_mult": 0.5}),
        ("M4_loss2_half_cd1", "M4", {}, {"loss_streak_k": 2, "loss_streak_mult": 0.5, "cooldown_at_k": 4, "cooldown_days": 1}),
        # M5: 3-gear market exposure
        ("M5_3gear_half", "M5", {}, {"use_market_gear": True}),
        # M6: 3-day bounce confirmation below SMA60
        ("M6_bounce_3d", "M6", {}, {"use_bounce_3d": True}),
        # M7: Counter-trend leader lane
        ("M7_ct_leader", "M7", {}, {"use_counter_trend_leader": True}),
        # M8: Winning-trade pyramiding
        ("M8_pyr_1.0R", "M8", {"pyramid_r_trigger": 1.0, "pyramid_add_frac": 0.5}, {}),
        ("M8_pyr_1.5R", "M8", {"pyramid_r_trigger": 1.5, "pyramid_add_frac": 0.5}, {}),
    ]

    all_single: list[dict[str, Any]] = []
    by_family: dict[str, list[dict[str, Any]]] = {}
    for cname, fam, oc_cfg, pf_cfg in candidates:
        res = eval_cfg(cname, fam, oc_cfg, pf_cfg)
        res["passes_both"] = _passes_both(res, base)
        res["is_pass"] = _passes_window(res["is"], base["is"])
        res["oos_pass"] = _passes_window(res["oos"], base["oos"])
        res["balanced_score"] = _balanced_score(res, base)
        all_single.append(res)
        by_family.setdefault(fam, []).append(res)
        print(
            f"[v27] {cname:20s} | FULL {res['full']['cagr_pct']:+6.2f}%/{res['full']['max_drawdown_pct']:5.2f}%/{res['full']['calmar']:5.3f} "
            f"| IS {res['is']['calmar']:5.3f}({'Y' if res['is_pass'] else 'n'}) "
            f"| OOS {res['oos']['calmar']:5.3f}({'Y' if res['oos_pass'] else 'n'}) "
            f"| {'PASS' if res['passes_both'] else 'drop'}",
            flush=True,
        )

    # Pick at most 1 best passing variant per family
    family_winners: list[dict[str, Any]] = []
    family_status: dict[str, dict[str, Any]] = {}
    for fam in ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"):
        items = by_family.get(fam, [])
        passing = [x for x in items if x["passes_both"]]
        best_any = max(items, key=lambda x: x["balanced_score"]) if items else None
        if passing:
            best = max(passing, key=lambda x: x["balanced_score"])
            family_winners.append(best)
            family_status[fam] = {
                "status": "CANDIDATE_PASS",
                "selected": best["name"],
                "oc_cfg": best["oc_cfg"],
                "pf_cfg": best["pf_cfg"],
                "full": best["full"],
                "is": best["is"],
                "oos": best["oos"],
                "balanced_score": best["balanced_score"],
            }
        else:
            family_status[fam] = {
                "status": "REPORT_ONLY",
                "selected": best_any["name"] if best_any else "",
                "reason": "failed_is_or_oos_dual_gate",
                "best_is_pass": best_any["is_pass"] if best_any else False,
                "best_oos_pass": best_any["oos_pass"] if best_any else False,
                "full": best_any["full"] if best_any else {},
                "is": best_any["is"] if best_any else {},
                "oos": best_any["oos"] if best_any else {},
            }

    # Greedy combination of dual-passing winners
    family_winners.sort(key=lambda x: x["balanced_score"], reverse=True)
    cur_oc: dict[str, Any] = {}
    cur_pf: dict[str, Any] = {}
    cur_res = base
    promoted_names: list[str] = []
    promoted_families: list[str] = []
    combo_trace: list[dict[str, Any]] = []

    for cand in family_winners:
        trial_oc = {**cur_oc, **cand["oc_cfg"]}
        trial_pf = {**cur_pf, **cand["pf_cfg"]}
        trial = eval_cfg(f"combo+{cand['name']}", cand["family"], trial_oc, trial_pf)
        # Accept marginal addition if OOS Calmar improves (or MDD cut >= 1.5%p with Calmar >= -0.01)
        # AND does not worsen OOS MDD relative to baseline by > 0.5%p
        oos_ok = (
            (trial["oos"]["calmar"] > cur_res["oos"]["calmar"] + 0.002)
            or (
                trial["oos"]["calmar"] >= cur_res["oos"]["calmar"] - 0.010
                and (cur_res["oos"]["max_drawdown_pct"] - trial["oos"]["max_drawdown_pct"]) >= 1.5
            )
        ) and (trial["oos"]["max_drawdown_pct"] <= base["oos"]["max_drawdown_pct"] + 0.5)
        is_ok = (
            (trial["is"]["calmar"] >= cur_res["is"]["calmar"] - 0.010)
            and (trial["is"]["calmar"] >= base["is"]["calmar"] - 0.005)
        )
        kept = oos_ok and is_ok
        combo_trace.append({
            "added": cand["name"],
            "family": cand["family"],
            "kept": kept,
            "full": trial["full"],
            "is": trial["is"],
            "oos": trial["oos"],
        })
        print(
            f"[v27] COMBO +{cand['name']:18s} -> {'KEEP' if kept else 'SKIP'} "
            f"| FULL {trial['full']['cagr_pct']:+6.2f}%/{trial['full']['max_drawdown_pct']:5.2f}%/{trial['full']['calmar']:5.3f} "
            f"| IS {trial['is']['calmar']:5.3f} | OOS {trial['oos']['calmar']:5.3f} (MDD {trial['oos']['max_drawdown_pct']:5.2f}%)",
            flush=True,
        )
        if kept:
            cur_oc = trial_oc
            cur_pf = trial_pf
            cur_res = trial
            promoted_names.append(cand["name"])
            promoted_families.append(cand["family"])

    for fam in list(family_status.keys()):
        if fam in promoted_families:
            family_status[fam]["status"] = "PROMOTED"
        elif family_status[fam]["status"] == "CANDIDATE_PASS":
            family_status[fam]["status"] = "REPORT_ONLY"
            family_status[fam]["reason"] = "dropped_in_greedy_combo"

    # Build Markdown Report
    now_kst = datetime.now(SEOUL).isoformat()
    lines = [
        "# KRX 10년(`2018–2026`) v2.7 MNF 관리 규칙 절제 검증 보고서 (`M1..M8`)",
        "",
        f"- 생성 시각 (KST): `{now_kst}`",
        "- 대상 전략: v2.6 승격 4전략 고정 (진입 규칙 변경 **0**건)",
        "- 평가 방식: 실제 청산일 기준·정확한 ISO 주간 CB(`-6R`) G06 1R 시뮬레이터 (왕복비용 `0.23%`)",
        "- 이중 게이트 (CIO `2A` 균형형): **IS(`2018–2022`) AND OOS(`2023–2026`) 동시 개선** 시에만 통과",
        "- **`order_authorized: False`**",
        "",
        "## 1. 최종 요약 (기준선 vs v2.7 채택 조합)",
        "",
        "| 구분 | 채택 규칙 | 9y 최종자산 (KRW) | 9y CAGR | 9y MDD | 9y Calmar | IS Calmar/MDD | OOS Calmar/MDD | 거래수 | 일/주 CB |",
        "| --- | --- | ---: | ---: | ---: | ---: | --- | --- | ---: | :---: |",
        f"| v2.6 기준(근사 청산일) | 없음 | 258,953,145 | +11.57% | 39.84% | 0.290 | — | — | 982 | 1 / 28 |",
        f"| v2.7 기준선(실제 청산일) | 없음 | {base['full']['final_equity_krw']:,} | {base['full']['cagr_pct']:+.2f}% | {base['full']['max_drawdown_pct']:.2f}% | {base['full']['calmar']:.3f} | {base['is']['calmar']:.3f} / {base['is']['max_drawdown_pct']:.2f}% | {base['oos']['calmar']:.3f} / {base['oos']['max_drawdown_pct']:.2f}% | {base['full']['trades']} | {base['full']['cb_daily_hits']} / {base['full']['cb_weekly_hits']} |",
        f"| **v2.7 최종 조합** | `{', '.join(promoted_names) if promoted_names else '없음'}` | **{cur_res['full']['final_equity_krw']:,}** | **{cur_res['full']['cagr_pct']:+.2f}%** | **{cur_res['full']['max_drawdown_pct']:.2f}%** | **{cur_res['full']['calmar']:.3f}** | **{cur_res['is']['calmar']:.3f} / {cur_res['is']['max_drawdown_pct']:.2f}%** | **{cur_res['oos']['calmar']:.3f} / {cur_res['oos']['max_drawdown_pct']:.2f}%** | {cur_res['full']['trades']} | {cur_res['full']['cb_daily_hits']} / {cur_res['full']['cb_weekly_hits']} |",
        "",
        "## 2. 단일 규칙 절제 비교 (`M1..M8`)",
        "",
        "| 규칙 | 계열 | 9y CAGR | 9y MDD | 9y Calmar | IS CAGR/MDD/Cal | OOS CAGR/MDD/Cal | IS통과 | OOS통과 | 최종 |",
        "| --- | :---: | ---: | ---: | ---: | --- | --- | :---: | :---: | :---: |",
    ]
    for r in all_single:
        fam = r["family"]
        st = "PROMOTED" if r["name"] in promoted_names else ("pass_solo" if r["passes_both"] else "drop")
        lines.append(
            f"| `{r['name']}` | `{fam}` | {r['full']['cagr_pct']:+.2f}% | {r['full']['max_drawdown_pct']:.2f}% | {r['full']['calmar']:.3f} | "
            f"{r['is']['cagr_pct']:+.2f}%/{r['is']['max_drawdown_pct']:.2f}%/{r['is']['calmar']:.3f} | "
            f"{r['oos']['cagr_pct']:+.2f}%/{r['oos']['max_drawdown_pct']:.2f}%/{r['oos']['calmar']:.3f} | "
            f"{'✅' if r['is_pass'] else '❌'} | {'✅' if r['oos_pass'] else '❌'} | `{st}` |"
        )
    if combo_trace:
        lines.extend([
            "",
            "## 3. 누적 결합 검증 (Greedy Combination)",
            "",
            "| 추가 후보 | 유지 | 9y CAGR | 9y MDD | 9y Calmar | IS Calmar/MDD | OOS Calmar/MDD |",
            "| --- | :---: | ---: | ---: | ---: | --- | --- |",
        ])
        for ct in combo_trace:
            lines.append(
                f"| `{ct['added']}` | {'✅' if ct['kept'] else '❌'} | {ct['full']['cagr_pct']:+.2f}% | {ct['full']['max_drawdown_pct']:.2f}% | {ct['full']['calmar']:.3f} | "
                f"{ct['is']['calmar']:.3f} / {ct['is']['max_drawdown_pct']:.2f}% | {ct['oos']['calmar']:.3f} / {ct['oos']['max_drawdown_pct']:.2f}% |"
            )

    lines.extend([
        "",
        "## 4. 계열별 최종 상태",
        "",
        "| 계열 | 상태 | 대표 선택 | 비고 |",
        "| :---: | :---: | --- | --- |",
    ])
    for fam in ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"):
        fs = family_status[fam]
        lines.append(f"| `{fam}` | `{fs['status']}` | `{fs.get('selected', '')}` | `{fs.get('reason', 'IS+OOS+combo PASS')}` |")

    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    payload = {
        "generated_at_kst": now_kst,
        "version": "v2.7-10y-pit-2026-12-29",
        "baseline": base,
        "promoted_names": promoted_names,
        "promoted_families": promoted_families,
        "final_oc_cfg": cur_oc,
        "final_pf_cfg": cur_pf,
        "final_combined": cur_res,
        "family_status": family_status,
        "single_results": [
            {k: v for k, v in r.items() if k != "oc_cfg" or True}
            for r in all_single
        ],
        "combo_trace": combo_trace,
        "order_authorized": False,
    }
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def verify_v27_scalar_vector_parity(
    db_path: Path = DEFAULT_DB,
    registry_path: Path = DEFAULT_REGISTRY,
    *,
    n_samples: int = 30,
) -> dict[str, Any]:
    """Verify 30 deterministic scalar-vs-vector parity checks on v2.7 management helpers."""
    import numpy as np  # noqa: PLC0415
    from runtime.analysis.params import (  # noqa: PLC0415
        evaluate_entry_gap_guard,
        evaluate_loss_streak_multiplier,
        evaluate_market_exposure_gear,
    )

    test_mgmt = {
        "entry_gap_filter": {"enabled": True, "status": "PROMOTED", "max_gap_up_pct": 2.5, "min_gap_down_pct": None},
        "loss_streak_decay": {"enabled": True, "status": "PROMOTED", "threshold_k": 2, "multiplier": 0.5, "cooldown_at_k": None, "cooldown_days": 0},
        "market_exposure_gear": {"enabled": True, "status": "PROMOTED", "caution_mult": 0.5},
        "active_rules": ["M1_entry_gap_filter", "M4_loss_streak_decay", "M5_market_exposure_gear"],
    }

    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        data = ab._build_matrices(conn)
        days, T, N = data["days"], data["T"], data["N"]
        ks = _compute_ks11_arrays(conn, days)
        vec = v26._compute_all_v26_signals(conn, data)
        ctx = _compute_breadth_and_gear(data, ks, vec["liquid"])
    finally:
        conn.close()

    O, C = data["O"], data["C"]
    mismatches: list[dict[str, Any]] = []
    checked = 0

    # 1. 15 samples: M1 entry gap filter (scalar evaluate_entry_gap_guard vs vectorized gap_pct > 0.025)
    sample_ts = np.linspace(500, T - 20, 15, dtype=int)
    for ti in sample_ts:
        t = int(ti)
        valid_si = np.where(np.isfinite(C[t]) & (C[t] > 0) & np.isfinite(O[t + 1]) & (O[t + 1] > 0))[0]
        if len(valid_si) == 0:
            continue
        si = int(valid_si[t % len(valid_si)])
        vec_skip = bool((O[t + 1, si] / C[t, si] - 1.0) > 0.025)
        sc = evaluate_entry_gap_guard(float(C[t, si]), float(O[t + 1, si]), management_policy=test_mgmt)
        sc_skip = not bool(sc["allowed"])
        checked += 1
        if vec_skip != sc_skip:
            mismatches.append({"check": "M1_gap", "day": days[t], "si": si, "vec": vec_skip, "scalar": sc_skip})

    # 2. 10 samples: M5 3-gear market exposure state (scalar vs vectorized gear array)
    gear_names = {0: "BEAR_DEFENSIVE", 1: "CAUTION_HALF", 2: "STRONG_BULL"}
    for ti in np.linspace(250, T - 20, 10, dtype=int):
        t = int(ti)
        vec_g = gear_names[int(ctx["gear"][t])]
        sc_g = evaluate_market_exposure_gear(
            ks11_close=float(ks["close"][t]) if np.isfinite(ks["close"][t]) else None,
            ks11_sma20=float(ks["sma20"][t]) if np.isfinite(ks["sma20"][t]) else None,
            ks11_sma60=float(ks["sma60"][t]) if np.isfinite(ks["sma60"][t]) else None,
            ks11_ret1d_pct=float(ks["ret1d"][t]) if np.isfinite(ks["ret1d"][t]) else None,
            breadth_ratio=float(ctx["adv_ratio"][t]) if np.isfinite(ctx["adv_ratio"][t]) else None,
            management_policy=test_mgmt,
        )["gear"]
        checked += 1
        if vec_g != sc_g:
            mismatches.append({"check": "M5_gear", "day": days[t], "vec": vec_g, "scalar": sc_g})

    # 3. 5 samples: M4 loss-streak multiplier
    for k in range(5):
        vec_m = 0.5 if k >= 2 else 1.0
        sc_m = float(evaluate_loss_streak_multiplier(k, management_policy=test_mgmt)["multiplier"])
        checked += 1
        if vec_m != sc_m:
            mismatches.append({"check": "M4_streak", "k": k, "vec": vec_m, "scalar": sc_m})

    return {
        "checked_samples": checked,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "passed": checked >= n_samples and len(mismatches) == 0,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--json-out", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--parity-only", action="store_true")
    args = parser.parse_args(argv)
    if args.parity_only:
        p = verify_v27_scalar_vector_parity(args.db, args.registry)
        print(json.dumps(p, ensure_ascii=False, indent=2))
        return 0 if p["passed"] else 1
    res = run_ablation(args.db, args.registry, args.report, args.json_out)
    print(json.dumps({
        "promoted_names": res["promoted_names"],
        "baseline_full": res["baseline"]["full"],
        "final_full": res["final_combined"]["full"],
        "baseline_oos": res["baseline"]["oos"],
        "final_oos": res["final_combined"]["oos"],
        "report": str(args.report),
        "order_authorized": False,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
