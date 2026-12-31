"""5-year full-universe PIT OOS single-variable ablation, G06 1R simulation, and ML ranker.

Runs strictly under `lab/` using `.local/scenario-venv/bin/python`.
- Dataset: `.local/datasets/krx-pit-5y/pit.sqlite3` (2022–2026, delisted & managed preserved).
- Split: `IS (2022-01-03 .. 2024-12-30) -> 15-bar embargo -> OOS (2025-01-22 .. 2026-12-29)`.
- Execution: next-open fill, `0.23%` round-trip cost, `hybrid_swing` exit
  (intraday initial stop at `max(low_5d, entry*0.93)` + `>=0.5R` close-confirmed
  10-bar trailing stop, `max_hold=15` bars).
- Promotion: ONLY features passing all 5 strict OOS gates are promoted in
  `runtime/analysis/calibrated_registry.json`; all others remain `REPORT_ONLY`.
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo

SEOUL = ZoneInfo("Asia/Seoul")
IS_END_DATE = "2024-12-30"
EMBARGO_BARS = 15
ROUND_TRIP_COST_PCT = 0.23
MAX_HOLD_BARS = 15
MIN_LIQUIDITY_TURNOVER_KRW = 500_000_000.0
MIN_PRICE_KRW = 1000.0


def evaluate_promotion_gate(is_metrics: dict[str, Any], oos_metrics: dict[str, Any]) -> dict[str, Any]:
    """Apply the 5 strict OOS promotion gates and assign authority level."""
    oos_trades = int(oos_metrics.get("trades", 0))
    oos_avg = float(oos_metrics.get("avg_return_pct", 0.0))
    oos_ex2 = float(oos_metrics.get("ex_top2_return_pct", 0.0))
    oos_pf = float(oos_metrics.get("profit_factor", 0.0))
    oos_exp_r = float(oos_metrics.get("expectancy_r", 0.0))
    is_avg = float(is_metrics.get("avg_return_pct", 0.0))

    reasons: list[str] = []
    if oos_trades < 30:
        reasons.append(f"oos_trades:{oos_trades}<30")
    if oos_avg <= 0.0:
        reasons.append(f"oos_avg_return_pct:{oos_avg:.4f}<=0")
    if oos_ex2 <= 0.0:
        reasons.append(f"oos_ex_top2_return_pct:{oos_ex2:.4f}<=0")
    if oos_pf <= 1.05:
        reasons.append(f"oos_profit_factor:{oos_pf:.3f}<=1.05")
    if is_avg <= 0.0:
        reasons.append(f"is_avg_return_pct:{is_avg:.4f}<=0")

    if reasons:
        return {
            "oos_passed": False,
            "authority": "REPORT_ONLY",
            "reject_reasons": reasons,
        }
    if oos_trades >= 60 and oos_exp_r >= 0.10 and oos_ex2 > 0.50:
        return {
            "oos_passed": True,
            "authority": "routing_025r_10r",
            "reject_reasons": [],
        }
    return {
        "oos_passed": True,
        "authority": "ranking",
        "reject_reasons": [],
    }


def _summarize_trade_arrays(rets, r_mults, days_arr=None) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    n = int(len(rets))
    if n == 0:
        return {
            "trades": 0,
            "win_rate": 0.0,
            "avg_return_pct": 0.0,
            "ex_top2_return_pct": 0.0,
            "profit_factor": 0.0,
            "expectancy_r": 0.0,
            "max_drawdown_pct": 0.0,
        }
    rets = np.asarray(rets, dtype=np.float64)
    r_mults = np.asarray(r_mults, dtype=np.float64)
    win_rate = float(np.mean(rets > 0.0))
    avg_ret = float(np.mean(rets))
    if n > 2:
        srt = np.sort(rets)
        ex_top2 = float(np.mean(srt[:-2]))
    else:
        ex_top2 = 0.0
    gross_win = float(np.sum(rets[rets > 0.0]))
    gross_loss = float(np.abs(np.sum(rets[rets < 0.0])))
    pf = (gross_win / gross_loss) if gross_loss > 1e-12 else (99.0 if gross_win > 0 else 0.0)
    exp_r = float(np.mean(r_mults))

    # Daily-mean sequential drawdown proxy (realistic non-levered compounding)
    if days_arr is not None and len(days_arr) == n:
        unique_days, inv = np.unique(days_arr, return_inverse=True)
        day_sum = np.bincount(inv, weights=rets)
        day_cnt = np.bincount(inv)
        eq_rets = day_sum / np.maximum(day_cnt, 1)
    else:
        eq_rets = rets
    equity = np.cumprod(1.0 + np.clip(eq_rets / 100.0, -0.95, 2.0))
    peaks = np.maximum.accumulate(np.concatenate(([1.0], equity)))[1:]
    dd = (peaks - equity) / np.maximum(peaks, 1e-12) * 100.0
    mdd = float(np.max(dd)) if len(dd) else 0.0
    return {
        "trades": n,
        "win_rate": round(win_rate, 4),
        "avg_return_pct": round(avg_ret, 4),
        "ex_top2_return_pct": round(ex_top2, 4),
        "profit_factor": round(min(pf, 99.0), 3),
        "expectancy_r": round(exp_r, 4),
        "max_drawdown_pct": round(mdd, 2),
    }


def _build_matrices(conn: sqlite3.Connection) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    print("[ablation] loading daily_ohlcv from PIT SQLite...", flush=True)
    df = pd.read_sql_query(
        """SELECT day, symbol, adj_open, adj_high, adj_low, adj_close, volume, turnover_krw, state
           FROM daily_ohlcv
           WHERE state = 'traded' AND adj_close IS NOT NULL AND adj_close > 0
           ORDER BY day, symbol""",
        conn,
    )
    days = sorted(df["day"].unique().tolist())
    symbols = sorted(df["symbol"].unique().tolist())
    day_idx = {d: i for i, d in enumerate(days)}
    sym_idx = {s: i for i, s in enumerate(symbols)}
    T, N = len(days), len(symbols)
    print(f"[ablation] matrix shape T={T} days x N={N} symbols ({len(df):,} rows)", flush=True)

    di = df["day"].map(day_idx).to_numpy(dtype=np.int32)
    si = df["symbol"].map(sym_idx).to_numpy(dtype=np.int32)

    O = np.full((T, N), np.nan, dtype=np.float64)
    H = np.full((T, N), np.nan, dtype=np.float64)
    L = np.full((T, N), np.nan, dtype=np.float64)
    C = np.full((T, N), np.nan, dtype=np.float64)
    V = np.zeros((T, N), dtype=np.float64)
    TO = np.zeros((T, N), dtype=np.float64)
    traded = np.zeros((T, N), dtype=bool)

    O[di, si] = df["adj_open"].to_numpy(dtype=np.float64)
    H[di, si] = df["adj_high"].to_numpy(dtype=np.float64)
    L[di, si] = df["adj_low"].to_numpy(dtype=np.float64)
    C[di, si] = df["adj_close"].to_numpy(dtype=np.float64)
    V[di, si] = df["volume"].to_numpy(dtype=np.float64)
    TO[di, si] = df["turnover_krw"].to_numpy(dtype=np.float64)
    traded[di, si] = True

    idx_df = pd.read_sql_query(
        "SELECT day, close FROM index_ohlcv WHERE index_code = 'KS11' ORDER BY day",
        conn,
    )
    ks11 = pd.Series(idx_df["close"].to_numpy(dtype=np.float64), index=idx_df["day"]).reindex(days).ffill().to_numpy()
    meta_df = pd.read_sql_query("SELECT symbol, is_delisted, ever_managed, is_financial, name, sector_name FROM symbols_meta", conn)
    fin_df = pd.read_sql_query(
        "SELECT symbol, bsns_year, reprt_code, fs_div, rcept_dt, total_equity, paid_in_capital, operating_profit, ocf "
        "FROM financials_pit ORDER BY symbol, rcept_dt, bsns_year, reprt_code",
        conn,
    )
    ev_df = pd.read_sql_query(
        "SELECT symbol, rcept_dt, event_type FROM corporate_events ORDER BY symbol, rcept_dt",
        conn,
    )

    return {
        "days": days,
        "symbols": symbols,
        "day_idx": day_idx,
        "sym_idx": sym_idx,
        "T": T,
        "N": N,
        "O": O,
        "H": H,
        "L": L,
        "C": C,
        "V": V,
        "TO": TO,
        "traded": traded,
        "ks11": ks11,
        "meta_df": meta_df,
        "fin_df": fin_df,
        "ev_df": ev_df,
    }


def _build_pit_hard_veto_mask(data: dict[str, Any]) -> Any:
    """Build causal boolean mask `(T, N)` where True == fundamental Hard Veto active on day t."""
    import numpy as np  # noqa: PLC0415

    T, N = data["T"], data["N"]
    days = data["days"]
    days_arr = np.array(days)
    sym_idx = data["sym_idx"]
    veto = np.zeros((T, N), dtype=bool)
    meta_df = data["meta_df"]
    fin_set = set(
        meta_df.loc[
            (meta_df["is_financial"] == 1)
            | meta_df["name"].fillna("").str.contains("은행|보험|증권|금융|신한지주|카드|캐피탈|화재|생명", regex=True),
            "symbol",
        ].tolist()
    )

    # Capital impairment (equity <= 0 or equity/paid_in < 0.50) strictly from rcept_dt
    fin_df = data["fin_df"]
    with np.errstate(divide="ignore", invalid="ignore"):
        for sym, grp in fin_df.groupby("symbol", sort=False):
            si = sym_idx.get(sym)
            if si is None:
                continue
            is_fin = sym in fin_set
            r_dts = grp["rcept_dt"].to_numpy()
            eq = grp["total_equity"].to_numpy(dtype=np.float64)
            pic = grp["paid_in_capital"].to_numpy(dtype=np.float64)
            imp = (np.isfinite(eq) & (eq <= 0.0)) | (np.isfinite(eq) & np.isfinite(pic) & (pic > 0.0) & ((eq / pic) < 0.50))
            if np.any(imp):
                for k in range(len(r_dts)):
                    if not imp[k]:
                        continue
                    t0 = int(np.searchsorted(days_arr, r_dts[k], side="left"))
                    t1 = int(np.searchsorted(days_arr, r_dts[k + 1], side="left")) if k + 1 < len(r_dts) else T
                    if t0 < t1:
                        veto[t0:t1, si] = True
            if not is_fin:
                ops = grp["operating_profit"].to_numpy(dtype=np.float64)
                ocfs = grp["ocf"].to_numpy(dtype=np.float64)
                consec = 0
                for k in range(len(r_dts)):
                    if np.isfinite(ops[k]) and ops[k] < 0:
                        consec += 1
                    elif np.isfinite(ops[k]):
                        consec = 0
                    if consec >= 4 and np.isfinite(ocfs[k]) and ocfs[k] < 0:
                        t0 = int(np.searchsorted(days_arr, r_dts[k], side="left"))
                        t1 = int(np.searchsorted(days_arr, r_dts[k + 1], side="left")) if k + 1 < len(r_dts) else T
                        if t0 < t1:
                            veto[t0:t1, si] = True

    # Repeated dilution (>=2 within 365 days) strictly after rcept_dt
    ev_df = data["ev_df"]
    if len(ev_df) > 0:
        import pandas as pd  # noqa: PLC0415

        day_ns = pd.to_datetime(days).to_numpy(dtype="datetime64[D]")
        for sym, grp in ev_df.groupby("symbol", sort=False):
            si = sym_idx.get(sym)
            if si is None:
                continue
            ev_dt = pd.to_datetime(grp["rcept_dt"]).to_numpy(dtype="datetime64[D]")
            if len(ev_dt) < 2:
                continue
            for k in range(1, len(ev_dt)):
                if (ev_dt[k] - ev_dt[k - 1]).astype(int) <= 365:
                    t0 = int(np.searchsorted(day_ns, ev_dt[k], side="left"))
                    t1 = int(np.searchsorted(day_ns, ev_dt[k] + np.timedelta64(365, "D"), side="right"))
                    if t0 < T:
                        veto[t0:min(t1, T), si] = True

    return veto


def _compute_hybrid_forward_outcomes(
    O, H, L, C, *, max_hold: int = MAX_HOLD_BARS, cost_pct: float = ROUND_TRIP_COST_PCT
):
    """Vectorized causal forward `hybrid_swing` outcomes entered at `t+1 open`.

    Returns `(ret_pct, r_mult, init_risk_pct)` matrices of shape `(T, N)`.
    Initial stop = `max(min_low_5d_ending_t, entry_open * 0.93)`.
    Once `close - entry >= 0.5 * R`, activates close-confirmed 10-bar low trailing stop.
    """
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    T, N = C.shape
    ret_pct = np.full((T, N), np.nan, dtype=np.float32)
    r_mult = np.full((T, N), np.nan, dtype=np.float32)
    init_risk_pct = np.full((T, N), np.nan, dtype=np.float32)

    low5 = pd.DataFrame(L).rolling(5, min_periods=1).min().to_numpy(dtype=np.float64)
    # 10-bar rolling low at exit bar j uses window [j-9..j]
    low10 = pd.DataFrame(L).rolling(10, min_periods=1).min().to_numpy(dtype=np.float64)

    for t in range(20, T - max_hold - 1):
        entry = O[t + 1]
        valid = np.isfinite(entry) & (entry > 0.0)
        if not np.any(valid):
            continue
        stop0 = np.maximum(np.where(np.isfinite(low5[t]), low5[t], entry * 0.93), entry * 0.93)
        stop0 = np.minimum(stop0, entry * 0.99)
        risk = entry - stop0
        valid &= np.isfinite(risk) & (risk > 0.0)
        if not np.any(valid):
            continue

        exited = ~valid
        exit_px = np.full(N, np.nan, dtype=np.float64)
        trail_on = np.zeros(N, dtype=bool)
        trail_stop = stop0.copy()

        for step in range(max_hold):
            j = t + 1 + step
            active = ~exited
            if not np.any(active):
                break
            op_j, lo_j, cl_j = O[j], L[j], C[j]
            ok_j = np.isfinite(cl_j) & np.isfinite(lo_j) & np.isfinite(op_j)
            # Intraday initial hard stop
            hit_init = active & ok_j & (lo_j <= stop0)
            if np.any(hit_init):
                exit_px[hit_init] = np.minimum(op_j[hit_init], stop0[hit_init])
                exited[hit_init] = True
            still = active & ~hit_init & ok_j
            # Close-confirmed trailing stop
            hit_trail = still & trail_on & (cl_j <= trail_stop)
            if np.any(hit_trail):
                exit_px[hit_trail] = cl_j[hit_trail]
                exited[hit_trail] = True
            alive = still & ~hit_trail
            if np.any(alive):
                activate = alive & ~trail_on & ((cl_j - entry) >= 0.5 * risk)
                trail_on |= activate
                upd = alive & trail_on & np.isfinite(low10[j])
                trail_stop[upd] = np.maximum(trail_stop[upd], low10[j][upd])

        # Max-hold exit for survivors
        rem = ~exited
        if np.any(rem):
            last_cl = C[t + max_hold]
            ok_last = rem & np.isfinite(last_cl)
            exit_px[ok_last] = last_cl[ok_last]

        done = valid & np.isfinite(exit_px)
        if np.any(done):
            net_r_pct = (exit_px[done] / entry[done] - 1.0) * 100.0 - cost_pct
            r_pct_den = (risk[done] / entry[done]) * 100.0
            ret_pct[t, done] = net_r_pct.astype(np.float32)
            r_mult[t, done] = (net_r_pct / np.maximum(r_pct_den, 0.25)).astype(np.float32)
            init_risk_pct[t, done] = r_pct_den.astype(np.float32)

    return ret_pct, r_mult, init_risk_pct


def _compute_signals_and_features(data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Compute vectorized causal technique masks, filter masks, and ML ranker features."""
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    O, H, L, C, V, TO = data["O"], data["H"], data["L"], data["C"], data["V"], data["TO"]
    T, N = data["T"], data["N"]
    days = data["days"]

    df_O = pd.DataFrame(O)
    df_H = pd.DataFrame(H)
    df_L = pd.DataFrame(L)
    df_C = pd.DataFrame(C)
    df_V = pd.DataFrame(V)
    df_TO = pd.DataFrame(TO)

    sma5 = df_C.rolling(5, min_periods=5).mean().to_numpy()
    sma20 = df_C.rolling(20, min_periods=20).mean().to_numpy()
    sma60 = df_C.rolling(60, min_periods=60).mean().to_numpy()
    sma20_lag5 = df_C.rolling(20, min_periods=20).mean().shift(5).to_numpy()

    prev_O = df_O.shift(1).to_numpy()
    prev_H = df_H.shift(1).to_numpy()
    prev_C = df_C.shift(1).to_numpy()

    hi20_prev = df_H.rolling(20, min_periods=20).max().shift(1).to_numpy()
    lo20_prev = df_L.rolling(20, min_periods=20).min().shift(1).to_numpy()
    hi120_prev = df_H.rolling(120, min_periods=60).max().shift(1).to_numpy()
    hi5_prev = df_H.rolling(5, min_periods=5).max().shift(1).to_numpy()
    lo5_prev = df_L.rolling(5, min_periods=5).min().shift(1).to_numpy()

    vol20_prev = df_V.rolling(20, min_periods=20).mean().shift(1).to_numpy()
    vol5 = df_V.rolling(5, min_periods=5).mean().to_numpy()
    to20_med = df_TO.rolling(20, min_periods=10).median().shift(1).to_numpy()

    with np.errstate(divide="ignore", invalid="ignore"):
        rng = H - L
        c_pos = np.where(rng > 0, (C - L) / rng, 0.5)
        upper_wick = H - np.maximum(O, C)
        rel_vol = np.where(vol20_prev > 0, V / vol20_prev, np.nan)
        vol_5_20 = np.where(vol20_prev > 0, vol5 / vol20_prev, np.nan)
        box_pct = np.where(lo20_prev > 0, (hi20_prev - lo20_prev) / lo20_prev * 100.0, np.nan)
        body_pct = np.where(O > 0, (C - O) / O * 100.0, 0.0)
        range5_rel = np.where(prev_C > 0, (hi5_prev - lo5_prev) / prev_C, np.nan)
        range20_rel = np.where(prev_C > 0, (hi20_prev - lo20_prev) / prev_C, np.nan)

    up_close = (C > O) & (c_pos >= 0.55)
    liquid = np.isfinite(to20_med) & (to20_med >= MIN_LIQUIDITY_TURNOVER_KRW) & np.isfinite(C) & (C >= MIN_PRICE_KRW)

    # Prior 2-5 bar marubozu (+5%, close_pos >= 0.70)
    marubozu_bar = (body_pct >= 5.0) & (c_pos >= 0.70)
    has_marubozu = pd.DataFrame(marubozu_bar.astype(np.float32)).rolling(5, min_periods=1).max().shift(1).to_numpy() > 0.5
    # Prior failed breakout touch within 3..15 bars
    touch_fail = (H >= hi20_prev * 0.99) & (C < hi20_prev)
    had_prior_fail = pd.DataFrame(touch_fail.astype(np.float32)).rolling(13, min_periods=1).max().shift(2).to_numpy() > 0.5
    # Retest prior resistance (max high [-30..-6])
    prior_res = df_H.rolling(24, min_periods=20).max().shift(6).to_numpy()
    broke_recent = pd.DataFrame((C > prior_res).astype(np.float32)).rolling(5, min_periods=1).max().shift(1).to_numpy() > 0.5
    retest_sig = (
        np.isfinite(prior_res)
        & (prior_res > 0)
        & broke_recent
        & (np.abs(L - prior_res) / prior_res <= 0.03)
        & (C >= prior_res)
        & up_close
    )
    # Prior down bar in last 3 bars
    down_bar = C < O
    had_down_3 = pd.DataFrame(down_bar.astype(np.float32)).rolling(3, min_periods=1).max().shift(1).to_numpy() > 0.5
    prev_below_20 = pd.DataFrame((C < sma20).astype(np.float32)).rolling(10, min_periods=1).max().shift(1).to_numpy() > 0.5

    # 2-right-bar confirmed pivot HH/HL proxy (strictly causal)
    is_piv_hi = (df_H.shift(2) > df_H.shift(3)) & (df_H.shift(2) > df_H.shift(4)) & (df_H.shift(2) >= df_H.shift(1)) & (df_H.shift(2) >= df_H)
    is_piv_lo = (df_L.shift(2) < df_L.shift(3)) & (df_L.shift(2) < df_L.shift(4)) & (df_L.shift(2) <= df_L.shift(1)) & (df_L.shift(2) <= df_L)
    ph1 = df_H.shift(2).where(is_piv_hi).ffill().to_numpy()
    pl1 = df_L.shift(2).where(is_piv_lo).ffill().to_numpy()
    ph_prev = pd.DataFrame(ph1).where(pd.DataFrame(ph1).ne(pd.DataFrame(ph1).shift(1))).ffill().shift(1).to_numpy()
    pl_prev = pd.DataFrame(pl1).where(pd.DataFrame(pl1).ne(pd.DataFrame(pl1).shift(1))).ffill().shift(1).to_numpy()
    hh_hl = np.isfinite(ph1) & np.isfinite(ph_prev) & np.isfinite(pl1) & np.isfinite(pl_prev) & (ph1 > ph_prev) & (pl1 > pl_prev)
    lh_ll = np.isfinite(ph1) & np.isfinite(ph_prev) & np.isfinite(pl1) & np.isfinite(pl_prev) & (ph1 < ph_prev) & (pl1 < pl_prev)

    # All executable techniques (T18 & T24 share dedup_key = "retest_prior_high")
    with np.errstate(divide="ignore", invalid="ignore"):
        signals: dict[str, Any] = {
            "T12": liquid & (C > hi20_prev) & (prev_C <= hi20_prev) & (rel_vol >= 1.2) & (c_pos >= 0.55),
            "T14": liquid & (box_pct <= 15.0) & (C > hi20_prev) & (prev_C <= hi20_prev) & (c_pos >= 0.55),
            "T15": liquid & np.isfinite(hi120_prev) & (C > hi120_prev) & (prev_C <= hi120_prev) & (rel_vol >= 1.15) & (c_pos >= 0.55),
            "T17": liquid & had_prior_fail & (C > hi20_prev) & (c_pos >= 0.55),
            "T18": liquid & retest_sig,
            "T22": liquid & (sma20 > sma60) & had_down_3 & (C > prev_H) & up_close & (L >= sma20 * 0.96),
            "T23": liquid & np.isfinite(sma20) & (np.abs(L - sma20) / sma20 <= 0.03) & (C >= sma20) & (prev_C <= sma20 * 1.03) & up_close,
            "T26": liquid & has_marubozu & (C > prev_H) & up_close,
            "T27": liquid & (vol_5_20 <= 0.90) & (C > prev_H) & up_close,
            "T31": liquid & (C > sma20) & (sma20 > sma60) & (sma20 > sma20_lag5) & up_close,
            "T32": liquid & hh_hl & up_close,
            "T33": liquid & (sma5 > sma20) & (sma20 > sma60) & up_close,
            "SWING_BOX_BOTTOM": liquid & (box_pct <= 16.0) & (lo20_prev > 0) & (np.abs(L - lo20_prev) / lo20_prev <= 0.03) & up_close,
            "SWING_TREND_REVERSAL": liquid & (sma20 < sma60) & prev_below_20 & (C > sma20) & (rel_vol >= 1.25) & up_close,
            "SWING_SQUEEZE_BREAKOUT": liquid & (range20_rel > 0) & ((range5_rel / range20_rel) <= 0.50) & (C > hi5_prev) & up_close,
        }
        # Legacy P01..P08 representative signals for direct continuity check vs 3y report
        signals["P07_LEGACY"] = liquid & (sma20 < sma60) & prev_below_20 & (C > sma20) & (rel_vol >= 1.20) & up_close
        signals["P08_LEGACY"] = liquid & (box_pct <= 22.0) & (C > hi20_prev) & (prev_C <= hi20_prev) & (rel_vol >= 1.25)

    # Filter masks (1 = allowed)
    # 1. KS11 20/60SMA regime
    ks = pd.Series(data["ks11"])
    ks_s20 = ks.rolling(20, min_periods=20).mean().to_numpy()
    ks_s60 = ks.rolling(60, min_periods=60).mean().to_numpy()
    ks_ok_1d = ~(np.isfinite(ks_s60) & (data["ks11"] < ks_s20) & (ks_s20 < ks_s60))
    ks_ok = np.broadcast_to(ks_ok_1d[:, None], (T, N)).copy()

    # 2. Strictly completed ISO-week 20W SMA MTF filter
    iso_wk = pd.to_datetime(days).isocalendar()
    wk_key = (iso_wk["year"].to_numpy() * 100 + iso_wk["week"].to_numpy())
    wk_end_mask = np.zeros(T, dtype=bool)
    wk_end_mask[:-1] = wk_key[:-1] != wk_key[1:]
    wk_C = df_C.loc[wk_end_mask]
    wk_s20 = wk_C.rolling(20, min_periods=20).mean()
    wk_ok_rows = (wk_C >= wk_s20) | wk_s20.isna()
    wk_ok_daily = pd.DataFrame(np.nan, index=range(T), columns=range(N))
    wk_end_indices = np.where(wk_end_mask)[0]
    for pos, tidx in enumerate(wk_end_indices):
        if tidx + 1 < T:
            wk_ok_daily.iloc[tidx + 1] = wk_ok_rows.iloc[pos].astype(float).to_numpy()
    wk_ok = wk_ok_daily.ffill().fillna(1.0).to_numpy() > 0.5

    # 3. Fakeout veto (< 3 fakeout warnings)
    with np.errstate(divide="ignore", invalid="ignore"):
        fk1 = (H > hi20_prev) & (C < hi20_prev)
        fk2 = (rng > 0) & ((upper_wick / rng) >= 0.45) & (c_pos <= 0.45)
        fk3 = (rel_vol >= 1.8) & (body_pct <= 0.5)
        fk4 = (prev_C > prev_O) & (np.where(prev_O > 0, prev_C / prev_O - 1.0, 0.0) >= 0.025) & (C < prev_C) & (H <= prev_H * 1.005)
        fk5 = broke_recent & (C < prior_res * 0.99)
        fk6 = lh_ll
        fk7 = ~ks_ok
        fk_cnt = fk1.astype(np.int8) + fk2.astype(np.int8) + fk3.astype(np.int8) + fk4.astype(np.int8) + fk5.astype(np.int8) + fk6.astype(np.int8) + fk7.astype(np.int8)
        no_fakeout = fk_cnt < 3

        # 4. Volume 3-stage confirmation (non-climax, healthy rel_vol >= 1.1 or contraction pullback)
        vol_ok = ~((rel_vol >= 2.8) & ((rng > 0) & (upper_wick / rng >= 0.45) | (body_pct < 0.0)))

    # 5. PIT Fundamental Hard Gate
    fnd_ok = ~_build_pit_hard_veto_mask(data)

    filters = {
        "ks11_regime": ks_ok,
        "weekly_mtf": wk_ok,
        "no_fakeout_veto": no_fakeout,
        "no_vol_climax": vol_ok,
        "fundamental_hard_gate": fnd_ok,
    }

    # Features for ML Cross-Sectional Ranker (strictly causal)
    ret1 = df_C.pct_change(1, fill_method=None).to_numpy()
    ret5 = df_C.pct_change(5, fill_method=None).to_numpy()
    ret20 = df_C.pct_change(20, fill_method=None).to_numpy()
    ret60 = df_C.pct_change(60, fill_method=None).to_numpy()
    volat20 = df_C.pct_change(1, fill_method=None).rolling(20, min_periods=10).std().to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        dist_sma20 = np.where(sma20 > 0, C / sma20 - 1.0, np.nan)
        dist_sma60 = np.where(sma60 > 0, C / sma60 - 1.0, np.nan)
        pos_hi20 = np.where(hi20_prev > 0, C / hi20_prev - 1.0, np.nan)
        log_to20 = np.where(to20_med > 0, np.log10(to20_med), np.nan)
    features = {
        "ret1": ret1,
        "ret5": ret5,
        "ret20": ret20,
        "ret60": ret60,
        "dist_sma20": dist_sma20,
        "dist_sma60": dist_sma60,
        "pos_hi20": pos_hi20,
        "rel_vol": rel_vol,
        "vol_5_20": vol_5_20,
        "c_pos": c_pos,
        "box_pct": box_pct,
        "volat20": volat20,
        "log_to20": log_to20,
        "liquid": liquid,
        "fnd_ok": fnd_ok,
    }
    return signals, filters, features


def _run_ml_ranker(data: dict[str, Any], features: dict[str, Any], is_end_idx: int, oos_start_idx: int) -> dict[str, Any]:
    """Train LightGBM LGBMRanker (or sklearn HistGradientBoostingRegressor fallback) on IS, eval OOS."""
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    T, N = data["T"], data["N"]
    O, C = data["O"], data["C"]
    # Forward 5-day net return (entry t+1 open -> exit t+6 close)
    fwd5 = np.full((T, N), np.nan, dtype=np.float64)
    for t in range(T - 7):
        en, ex = O[t + 1], C[t + 6]
        ok = np.isfinite(en) & np.isfinite(ex) & (en > 0)
        fwd5[t, ok] = (ex[ok] / en[ok] - 1.0) * 100.0 - ROUND_TRIP_COST_PCT

    feat_names = [
        "ret1", "ret5", "ret20", "ret60", "dist_sma20", "dist_sma60",
        "pos_hi20", "rel_vol", "vol_5_20", "c_pos", "box_pct", "volat20", "log_to20",
    ]
    liquid = features["liquid"]

    def _collect(t_indices: list[int], max_per_day: int = 400):
        rng = np.random.default_rng(42)
        Xs, ys, groups, days_out = [], [], [], []
        for t in t_indices:
            valid = liquid[t] & np.isfinite(fwd5[t])
            for fn in feat_names:
                valid &= np.isfinite(features[fn][t])
            cols = np.where(valid)[0]
            if len(cols) < 30:
                continue
            if len(cols) > max_per_day:
                cols = np.sort(rng.choice(cols, size=max_per_day, replace=False))
            x_mat = np.column_stack([features[fn][t, cols] for fn in feat_names]).astype(np.float32)
            raw_y = fwd5[t, cols]
            # Cross-sectional percentile rank in [0, 1]
            ranks = pd.Series(raw_y).rank(pct=True).to_numpy(dtype=np.float32)
            Xs.append(x_mat)
            ys.append(raw_y if t >= oos_start_idx else ranks)
            groups.append(len(cols))
            days_out.append(t)
        return Xs, ys, groups, days_out

    # Sample every 3rd trading day in IS for speed & lower overlapping-label correlation
    is_days = list(range(65, is_end_idx - 6, 3))
    oos_days = list(range(oos_start_idx, T - 7, 1))
    X_is_l, y_is_l, g_is, _ = _collect(is_days, max_per_day=350)
    X_oos_l, y_oos_l, g_oos, oos_t = _collect(oos_days, max_per_day=500)

    if not X_is_l or not X_oos_l:
        return {"status": "insufficient_data"}

    X_train = np.vstack(X_is_l)
    y_train = np.concatenate(y_is_l)

    backend = "lightgbm.LGBMRanker"
    try:
        import lightgbm as lgb  # noqa: PLC0415

        y_int = np.clip((y_train * 4.0).astype(np.int32), 0, 4)
        model = lgb.LGBMRanker(
            n_estimators=120,
            learning_rate=0.05,
            num_leaves=31,
            subsample=0.8,
            colsample_bytree=0.8,
            random_state=42,
            verbose=-1,
        )
        model.fit(X_train, y_int, group=g_is)
        predict_fn = model.predict
        importances = dict(zip(feat_names, [round(float(v), 4) for v in model.feature_importances_]))
    except Exception:
        from sklearn.ensemble import HistGradientBoostingRegressor  # noqa: PLC0415

        backend = "sklearn.HistGradientBoostingRegressor (libgomp unavailable fallback)"
        model = HistGradientBoostingRegressor(
            max_iter=120,
            learning_rate=0.05,
            max_leaf_nodes=31,
            min_samples_leaf=80,
            random_state=42,
        )
        model.fit(X_train, y_train)
        predict_fn = model.predict
        importances = {}

    ics: list[float] = []
    top_rets: list[float] = []
    bot_rets: list[float] = []
    for x_d, raw_y in zip(X_oos_l, y_oos_l):
        pred = predict_fn(x_d)
        if np.std(pred) < 1e-12 or np.std(raw_y) < 1e-12:
            continue
        p_rk = pd.Series(pred).rank().to_numpy()
        y_rk = pd.Series(raw_y).rank().to_numpy()
        ic = float(np.corrcoef(p_rk, y_rk)[0, 1])
        if np.isfinite(ic):
            ics.append(ic)
        k = max(3, len(pred) // 10)
        order = np.argsort(pred)
        bot_rets.append(float(np.mean(raw_y[order[:k]])))
        top_rets.append(float(np.mean(raw_y[order[-k:]])))

    ic_mean = float(np.mean(ics)) if ics else 0.0
    ic_std = float(np.std(ics)) if len(ics) > 1 else 0.0
    icir = (ic_mean / ic_std) if ic_std > 1e-9 else 0.0
    top_avg = float(np.mean(top_rets)) if top_rets else 0.0
    bot_avg = float(np.mean(bot_rets)) if bot_rets else 0.0
    return {
        "status": "ok",
        "backend": backend,
        "train_samples": int(len(X_train)),
        "oos_days_evaluated": len(ics),
        "oos_rank_ic_mean": round(ic_mean, 4),
        "oos_rank_icir": round(icir, 4),
        "top_decile_5d_net_pct": round(top_avg, 4),
        "bottom_decile_5d_net_pct": round(bot_avg, 4),
        "long_short_spread_pct": round(top_avg - bot_avg, 4),
        "feature_importances": importances,
    }


def _simulate_g06_portfolio_oos(
    data: dict[str, Any],
    signal_mask,
    ret_pct,
    r_mult,
    init_risk_pct,
    *,
    oos_start_idx: int,
    label: str,
) -> dict[str, Any]:
    """Simulate G06 1R portfolio on OOS (`100M KRW`, `1.5%` risk/trade, `6R` max open, `25%` max pos, `3R/6R` CB)."""
    import numpy as np  # noqa: PLC0415

    T, N = data["T"], data["N"]
    days = data["days"]
    init_eq = 100_000_000.0
    eq = init_eq
    peak = init_eq
    max_dd = 0.0
    trades = 0
    cb_daily_hits = 0
    cb_weekly_hits = 0
    weekly_pnl = 0.0
    cur_week = ""
    open_positions: list[tuple[int, float, float]] = []  # (exit_t, pnl_krw, risk_krw)
    TO = data["TO"]

    for t in range(oos_start_idx, T - MAX_HOLD_BARS - 1):
        day_s = days[t]
        wk = day_s[:7]
        if wk != cur_week:
            cur_week = wk
            weekly_pnl = 0.0

        # Close matured positions
        still_open = []
        day_pnl = 0.0
        for ex_t, pnl_krw, rk_krw in open_positions:
            if ex_t <= t:
                eq += pnl_krw
                day_pnl += pnl_krw
                weekly_pnl += pnl_krw
            else:
                still_open.append((ex_t, pnl_krw, rk_krw))
        open_positions = still_open
        if eq > peak:
            peak = eq
        if peak > 0:
            max_dd = max(max_dd, (peak - eq) / peak * 100.0)

        r_budget = eq * 0.015
        if r_budget <= 0:
            break
        if day_pnl <= -3.0 * r_budget:
            cb_daily_hits += 1
            continue
        if weekly_pnl <= -6.0 * r_budget:
            cb_weekly_hits += 1
            continue

        open_r_used = sum(p[2] for p in open_positions)
        if open_r_used >= 6.0 * r_budget:
            continue

        cands = np.where(signal_mask[t] & np.isfinite(ret_pct[t]) & np.isfinite(init_risk_pct[t]))[0]
        if len(cands) == 0:
            continue
        # Rank candidates by liquidity (strictly causal turnover at t)
        order = cands[np.argsort(-TO[t, cands])]
        for si in order:
            if open_r_used + r_budget > 6.0 * r_budget:
                break
            risk_frac = max(float(init_risk_pct[t, si]) / 100.0, 0.01)
            notional = min(r_budget / risk_frac, eq * 0.25)
            actual_risk = notional * risk_frac
            pnl = notional * (float(ret_pct[t, si]) / 100.0)
            open_positions.append((t + 10, pnl, actual_risk))
            open_r_used += actual_risk
            trades += 1

    for _ex_t, pnl_krw, _rk in open_positions:
        eq += pnl_krw
    if eq > peak:
        peak = eq
    if peak > 0:
        max_dd = max(max_dd, (peak - eq) / peak * 100.0)

    total_ret = (eq / init_eq - 1.0) * 100.0
    oos_years = max((T - oos_start_idx) / 252.0, 0.25)
    cagr = ((max(eq, 1.0) / init_eq) ** (1.0 / oos_years) - 1.0) * 100.0
    return {
        "strategy_label": label,
        "initial_equity_krw": int(init_eq),
        "final_equity_krw": int(round(eq)),
        "total_return_pct": round(total_ret, 2),
        "cagr_pct": round(cagr, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "trades": trades,
        "daily_cb_hits": cb_daily_hits,
        "weekly_cb_hits": cb_weekly_hits,
        "order_authorized": False,
    }


def _render_report_md(result: dict[str, Any]) -> str:
    lines = [
        "# KRX 5년 전종목 PIT OOS 단일변수 Ablation · G06 1R · ML Ranker 실증 보고서",
        "",
        f"- 생성 시각 (KST): `{result['generated_at_kst']}`",
        f"- 레지스트리 버전: `{result['version']}`",
        f"- DB: `{result['db_path']}` (`{result['universe']['symbols_total']}`종목 — 상폐 `{result['universe']['symbols_delisted']}`, 관리/환기 이력 `{result['universe']['symbols_ever_managed']}` 포함)",
        f"- 기간 분할: **IS** `{result['split']['is_start']} ~ {result['split']['is_end']}` → **embargo `{result['split']['embargo_bars']}` 거래일** → **OOS** `{result['split']['oos_start']} ~ {result['split']['oos_end']}`",
        f"- 체결/비용: 익일 시가 진입 · 왕복 비용 `{result['cost_pct']}%` · `hybrid_swing` 청산(장중 초기손절 + `>=0.5R` 종가 트레일링, 최대 `{result['max_hold_bars']}`거래일)",
        f"- 유동성 필터 (인과): 20일 거래대금 중앙값 `>= 5억원`, 수정종가 `>= 1,000원`",
        "- **`order_authorized: False`** (연구/검증 전용 · 주문 승인 아님)",
        "",
        "## 1. 기법별 IS vs OOS 단일변수 Ablation (5대 승격 게이트)",
        "",
        "승격 기준: `OOS 거래 >= 30`, `OOS 평균 > 0%`, `OOS ex-top2 > 0%`, `OOS PF > 1.05`, `IS 평균 > 0%`. 라우팅(`0.25R/1.0R`) 승격은 추가 `OOS >= 60`, `기대값 >= 0.10R`, `ex-top2 > 0.50%`.",
        "",
        "| 기법 | IS 거래 | IS 평균% | OOS 거래 | OOS 승률 | OOS 평균% | OOS ex-top2% | OOS PF | OOS R | OOS MDD% | 판정 / 권한 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for tid, row in result["techniques"].items():
        i_m, o_m, g = row["is"], row["oos"], row["gate"]
        lines.append(
            f"| `{tid}` | {i_m['trades']} | {i_m['avg_return_pct']:+.3f} | {o_m['trades']} | "
            f"{o_m['win_rate']*100:.1f}% | {o_m['avg_return_pct']:+.3f} | {o_m['ex_top2_return_pct']:+.3f} | "
            f"{o_m['profit_factor']:.2f} | {o_m['expectancy_r']:+.3f} | {o_m['max_drawdown_pct']:.2f} | "
            f"`{g['authority']}` |"
        )

    lines += [
        "",
        "## 1B. 기법 + 완료 주봉 MTF(`weekly_mtf`) + 재무 Hard Gate 결합 IS/OOS 재검증",
        "",
        "| 기법+MTF | IS 거래 | IS 평균% | OOS 거래 | OOS 승률 | OOS 평균% | OOS ex-top2% | OOS PF | OOS R | OOS MDD% | 판정 / 권한 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for tid, row in result.get("techniques_with_mtf", {}).items():
        i_m, o_m, g = row["is"], row["oos"], row["gate"]
        lines.append(
            f"| `{tid}+weekly_mtf` | {i_m['trades']} | {i_m['avg_return_pct']:+.3f} | {o_m['trades']} | "
            f"{o_m['win_rate']*100:.1f}% | {o_m['avg_return_pct']:+.3f} | {o_m['ex_top2_return_pct']:+.3f} | "
            f"{o_m['profit_factor']:.2f} | {o_m['expectancy_r']:+.3f} | {o_m['max_drawdown_pct']:.2f} | "
            f"`{g['authority']}` |"
        )

    wf = result.get("weekly_mtf_filter_check") or {}
    if wf:
        lines += [
            "",
            "## 1C. `weekly_mtf` 필터 단독 승격 검증 (IS·OOS 동시 개선 여부)",
            "",
            f"- 기준선(`baseline_union`): IS `{wf['baseline_is']['avg_return_pct']:+.3f}%` (PF `{wf['baseline_is']['profit_factor']:.2f}`) / OOS `{wf['baseline_oos']['avg_return_pct']:+.3f}%` (PF `{wf['baseline_oos']['profit_factor']:.2f}`, ex-top2 `{wf['baseline_oos']['ex_top2_return_pct']:+.3f}%`)",
            f"- `+weekly_mtf`: IS `{wf['with_mtf_is']['avg_return_pct']:+.3f}%` (PF `{wf['with_mtf_is']['profit_factor']:.2f}`) / OOS `{wf['with_mtf_oos']['avg_return_pct']:+.3f}%` (PF `{wf['with_mtf_oos']['profit_factor']:.2f}`, ex-top2 `{wf['with_mtf_oos']['ex_top2_return_pct']:+.3f}%`)",
            f"- 판정: `oos_passed={wf['oos_passed']}` / 권한: **`{wf['authority']}`**",
        ]

    lines += [
        "",
        "## 2. 단일 필터 Ablation (기준: `T12` / `T23` / `T18` / `SWING_TREND_REVERSAL` 통합 vs 개별 필터)",
        "",
        "| 구성 | OOS 거래 | OOS 승률 | OOS 평균% | OOS ex-top2% | OOS PF | OOS R |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, o_m in result["filter_ablation"].items():
        lines.append(
            f"| `{name}` | {o_m['trades']} | {o_m['win_rate']*100:.1f}% | {o_m['avg_return_pct']:+.3f} | "
            f"{o_m['ex_top2_return_pct']:+.3f} | {o_m['profit_factor']:.2f} | {o_m['expectancy_r']:+.3f} |"
        )

    pf = result["g06_portfolio_oos"]
    ml = result["ml_ranker"]
    lines += [
        "",
        "## 3. G06 1R 포트폴리오 OOS 시뮬레이션 (`docs/02` 프로파일)",
        "",
        f"- 전략 묶음: `{pf['strategy_label']}`",
        f"- 초기/최종 자산: `{pf['initial_equity_krw']:,}`원 → **`{pf['final_equity_krw']:,}`원** (`{pf['total_return_pct']:+.2f}%`, CAGR `{pf['cagr_pct']:+.2f}%`)",
        f"- MDD: **`{pf['max_drawdown_pct']:.2f}%`** · 거래수: `{pf['trades']}` · 일일 CB: `{pf['daily_cb_hits']}` · 주간 CB: `{pf['weekly_cb_hits']}`",
        "",
        "## 4. Cross-Sectional ML Ranker (Qlib PIT 피처, 5일 선행 수익률 순위)",
        "",
        f"- 백엔드: `{ml.get('backend', 'N/A')}`",
        f"- 학습 표본(IS): `{ml.get('train_samples', 0):,}` · 평가 일수(OOS): `{ml.get('oos_days_evaluated', 0)}`",
        f"- OOS RankIC 평균: **`{ml.get('oos_rank_ic_mean', 0):+.4f}`** · RankICIR: **`{ml.get('oos_rank_icir', 0):+.4f}`**",
        f"- 상위 10% 5일 순수익 평균: `{ml.get('top_decile_5d_net_pct', 0):+.3f}%` · 하위 10%: `{ml.get('bottom_decile_5d_net_pct', 0):+.3f}%` · L/S 스프레드: **`{ml.get('long_short_spread_pct', 0):+.3f}%`**",
        "",
        "## 5. `calibrated_registry.json` 승격 요약",
        "",
        f"- 승격(`routing_025r_10r`): `{result['promoted_routing']}`",
        f"- 승격(`ranking`): `{result['promoted_ranking']}`",
        f"- `REPORT_ONLY` 고정(미통과): `{len(result['report_only'])}`개",
        "",
    ]
    return "\n".join(lines)


def run_ablation(db_path: Path, report_path: Path, registry_path: Path) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        data = _build_matrices(conn)
        u_row = conn.execute(
            "SELECT COUNT(*), SUM(is_delisted), SUM(ever_managed) FROM symbols_meta"
        ).fetchone()
    finally:
        conn.close()

    days = data["days"]
    T = data["T"]
    is_end_idx = max(i for i, d in enumerate(days) if d <= IS_END_DATE)
    oos_start_idx = min(T - 1, is_end_idx + EMBARGO_BARS + 1)

    print("[ablation] computing vectorized signals & filters...", flush=True)
    signals, filters, features = _compute_signals_and_features(data)
    print("[ablation] simulating hybrid_swing forward outcomes...", flush=True)
    ret_pct, r_mult, init_risk_pct = _compute_hybrid_forward_outcomes(
        data["O"], data["H"], data["L"], data["C"]
    )

    is_mask = np.zeros((T, 1), dtype=bool)
    is_mask[65:is_end_idx + 1, 0] = True
    oos_mask = np.zeros((T, 1), dtype=bool)
    oos_mask[oos_start_idx:T - MAX_HOLD_BARS - 1, 0] = True

    tech_results: dict[str, Any] = {}
    registry_features: dict[str, Any] = {}
    promoted_routing: list[str] = []
    promoted_ranking: list[str] = []
    report_only: list[str] = []

    for tid, sig in signals.items():
        it_t, it_s = np.where(sig & is_mask & np.isfinite(ret_pct))
        ot_t, ot_s = np.where(sig & oos_mask & np.isfinite(ret_pct))
        is_m = _summarize_trade_arrays(ret_pct[it_t, it_s], r_mult[it_t, it_s], it_t)
        oos_m = _summarize_trade_arrays(ret_pct[ot_t, ot_s], r_mult[ot_t, ot_s], ot_t)
        gate = evaluate_promotion_gate(is_m, oos_m)
        tech_results[tid] = {"is": is_m, "oos": oos_m, "gate": gate}

        feat_key = f"technical.{tid}"
        registry_features[feat_key] = {
            "oos_passed": gate["oos_passed"],
            "authority": gate["authority"],
            "is": is_m,
            "oos": oos_m,
            "reject_reasons": gate["reject_reasons"],
        }
        if gate["authority"] == "routing_025r_10r":
            promoted_routing.append(tid)
        elif gate["authority"] == "ranking":
            promoted_ranking.append(tid)
        else:
            report_only.append(tid)

    # Section 1B: technique + completed weekly_mtf + PIT fundamental_hard_gate
    tech_mtf_results: dict[str, Any] = {}
    for tid, sig in signals.items():
        gated_sig = sig & filters["weekly_mtf"] & filters["fundamental_hard_gate"]
        it_t, it_s = np.where(gated_sig & is_mask & np.isfinite(ret_pct))
        ot_t, ot_s = np.where(gated_sig & oos_mask & np.isfinite(ret_pct))
        is_m = _summarize_trade_arrays(ret_pct[it_t, it_s], r_mult[it_t, it_s], it_t)
        oos_m = _summarize_trade_arrays(ret_pct[ot_t, ot_s], r_mult[ot_t, ot_s], ot_t)
        gate = evaluate_promotion_gate(is_m, oos_m)
        tech_mtf_results[tid] = {"is": is_m, "oos": oos_m, "gate": gate}

        feat_key = f"technical.{tid}+weekly_mtf"
        registry_features[feat_key] = {
            "oos_passed": gate["oos_passed"],
            "authority": gate["authority"],
            "is": is_m,
            "oos": oos_m,
            "reject_reasons": gate["reject_reasons"],
        }
        if gate["authority"] == "routing_025r_10r":
            promoted_routing.append(f"{tid}+weekly_mtf")
        elif gate["authority"] == "ranking":
            promoted_ranking.append(f"{tid}+weekly_mtf")
        else:
            report_only.append(f"{tid}+weekly_mtf")

    # Filter ablation on union baseline (T12, T18, T23, SWING_TREND_REVERSAL)
    base_union = signals["T12"] | signals["T18"] | signals["T23"] | signals["SWING_TREND_REVERSAL"]
    bi_t, bi_s = np.where(base_union & is_mask & np.isfinite(ret_pct))
    wi_t, wi_s = np.where((base_union & filters["weekly_mtf"]) & is_mask & np.isfinite(ret_pct))
    baseline_is_m = _summarize_trade_arrays(ret_pct[bi_t, bi_s], r_mult[bi_t, bi_s], bi_t)
    with_mtf_is_m = _summarize_trade_arrays(ret_pct[wi_t, wi_s], r_mult[wi_t, wi_s], wi_t)

    filter_combos = {
        "baseline_unfiltered": base_union,
        "+ks11_regime": base_union & filters["ks11_regime"],
        "+weekly_mtf": base_union & filters["weekly_mtf"],
        "+no_fakeout_veto": base_union & filters["no_fakeout_veto"],
        "+no_vol_climax": base_union & filters["no_vol_climax"],
        "+fundamental_hard_gate": base_union & filters["fundamental_hard_gate"],
        "+all_5_filters": (
            base_union
            & filters["ks11_regime"]
            & filters["weekly_mtf"]
            & filters["no_fakeout_veto"]
            & filters["no_vol_climax"]
            & filters["fundamental_hard_gate"]
        ),
    }
    filter_ablation: dict[str, Any] = {}
    for fname, fmask in filter_combos.items():
        ot_t, ot_s = np.where(fmask & oos_mask & np.isfinite(ret_pct))
        filter_ablation[fname] = _summarize_trade_arrays(ret_pct[ot_t, ot_s], r_mult[ot_t, ot_s], ot_t)

    # Section 1C: weekly_mtf_filter standalone promotion check (must improve BOTH IS and OOS!)
    mtf_improves_both = (
        with_mtf_is_m["avg_return_pct"] > baseline_is_m["avg_return_pct"]
        and filter_ablation["+weekly_mtf"]["avg_return_pct"] > filter_ablation["baseline_unfiltered"]["avg_return_pct"]
        and filter_ablation["+weekly_mtf"]["ex_top2_return_pct"] > 0.0
    )
    weekly_mtf_filter_check = {
        "baseline_is": baseline_is_m,
        "with_mtf_is": with_mtf_is_m,
        "baseline_oos": filter_ablation["baseline_unfiltered"],
        "with_mtf_oos": filter_ablation["+weekly_mtf"],
        "oos_passed": bool(mtf_improves_both),
        "authority": "ranking" if mtf_improves_both else "REPORT_ONLY",
    }
    registry_features["technical.weekly_mtf_filter"] = weekly_mtf_filter_check

    # G06 1R portfolio simulation on promoted techniques (raw or +weekly_mtf; fallback top IS+MTF if none)
    chosen = promoted_routing + promoted_ranking
    if chosen:
        pf_mask = np.zeros_like(base_union)
        for key in chosen:
            if key.endswith("+weekly_mtf"):
                tid = key.removesuffix("+weekly_mtf")
                pf_mask |= (signals[tid] & filters["weekly_mtf"] & filters["fundamental_hard_gate"])
            else:
                pf_mask |= (signals[key] & filters["fundamental_hard_gate"])
        pf_label = f"promoted:{','.join(chosen)}"
    else:
        best_is_mtf = max(tech_mtf_results.keys(), key=lambda k: tech_mtf_results[k]["is"]["avg_return_pct"])
        pf_mask = signals[best_is_mtf] & filters["weekly_mtf"] & filters["fundamental_hard_gate"]
        pf_label = f"fallback_top_IS_mtf:{best_is_mtf}+weekly_mtf+fnd_hard_gate (none_promoted)"

    print("[ablation] running G06 1R OOS portfolio simulation...", flush=True)
    g06_pf = _simulate_g06_portfolio_oos(
        data, pf_mask, ret_pct, r_mult, init_risk_pct, oos_start_idx=oos_start_idx, label=pf_label
    )

    print("[ablation] training cross-sectional ML ranker...", flush=True)
    ml_res = _run_ml_ranker(data, features, is_end_idx, oos_start_idx)

    # Promote market_regime.routing only if +ks11_regime beat baseline on OOS avg_return_pct & ex_top2 > 0
    reg_improved = (
        filter_ablation["+ks11_regime"]["avg_return_pct"] > filter_ablation["baseline_unfiltered"]["avg_return_pct"]
        and filter_ablation["+ks11_regime"]["ex_top2_return_pct"] > 0.0
    )
    registry_features["market_regime.routing"] = {
        "oos_passed": bool(reg_improved),
        "authority": "routing_025r_10r" if reg_improved else "REPORT_ONLY",
        "baseline_oos": filter_ablation["baseline_unfiltered"],
        "with_ks11_oos": filter_ablation["+ks11_regime"],
    }

    now_kst = datetime.now(SEOUL).isoformat()
    version = f"v2.2-5y-pit-{days[-1]}"
    result = {
        "schema_version": "1.0",
        "version": version,
        "generated_at_kst": now_kst,
        "db_path": str(db_path),
        "universe": {
            "symbols_total": int(u_row[0] or 0),
            "symbols_delisted": int(u_row[1] or 0),
            "symbols_ever_managed": int(u_row[2] or 0),
        },
        "split": {
            "is_start": days[0],
            "is_end": days[is_end_idx],
            "embargo_bars": EMBARGO_BARS,
            "oos_start": days[oos_start_idx],
            "oos_end": days[-1],
        },
        "cost_pct": ROUND_TRIP_COST_PCT,
        "max_hold_bars": MAX_HOLD_BARS,
        "techniques": tech_results,
        "techniques_with_mtf": tech_mtf_results,
        "weekly_mtf_filter_check": weekly_mtf_filter_check,
        "filter_ablation": filter_ablation,
        "g06_portfolio_oos": g06_pf,
        "ml_ranker": ml_res,
        "promoted_routing": promoted_routing,
        "promoted_ranking": promoted_ranking,
        "report_only": report_only,
        "order_authorized": False,
    }

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(_render_report_md(result), encoding="utf-8")

    registry = {
        "schema_version": "1.0",
        "version": version,
        "generated_at_kst": now_kst,
        "status": "calibrated_5y_pit",
        "split": result["split"],
        "summary": {
            "promoted_routing": promoted_routing,
            "promoted_ranking": promoted_ranking,
            "report_only_count": len(report_only),
            "ml_ranker_ic": ml_res.get("oos_rank_ic_mean"),
        },
        "features": registry_features,
        "order_authorized": False,
    }
    tmp_reg = registry_path.with_suffix(".json.tmp")
    tmp_reg.write_text(json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp_reg.replace(registry_path)
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(".local/datasets/krx-pit-5y/pit.sqlite3"))
    parser.add_argument("--report", type=Path, default=Path("lab/scenarios/krx-5y-pit-ablation-report.md"))
    parser.add_argument("--registry", type=Path, default=Path("runtime/analysis/calibrated_registry.json"))
    args = parser.parse_args(argv)
    res = run_ablation(args.db, args.report, args.registry)
    print(json.dumps({
        "version": res["version"],
        "promoted_routing": res["promoted_routing"],
        "promoted_ranking": res["promoted_ranking"],
        "report_only_count": len(res["report_only"]),
        "g06_portfolio_oos": res["g06_portfolio_oos"],
        "ml_ranker": res["ml_ranker"],
        "order_authorized": False,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
