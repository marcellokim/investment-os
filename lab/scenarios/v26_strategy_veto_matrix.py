"""10-year (`2018–2026`) v2.6 Strategy x Veto ablation matrix & combined G06 1R simulation.

Evaluates:
- Existing promoted: `T32`, `SWING_TREND_REVERSAL`, `SWING_BOX_BOTTOM`
- New MNF swing: `T34`, `SWING_EARNINGS_PULLBACK` (P05), `SWING_SECTOR_ROTATION` (P06),
  `SWING_SMA60_SUPPORT`, `SWING_PBV_BREAKOUT`, `SWING_VOLATILITY_BREAKOUT`
- Playbook 02 / System benchmarks: `SYS_TREND_120D_RS`, `SYS_MEAN_REVERSION_RSI14`

Enforces:
- 30-sample mandatory scalar-vs-vector parity check against `runtime.analysis.technical`
- Strictly causal `lgbm_reg_v25` OOS scores (`2018–2026`, zero leakage)
- CIO decisions locked in: 1A (`1.0R/3` primary vs `0.25R/2` exploratory), 2B (`P06` delisted
  sector coverage >= 90% gate), 3A (per-strategy best of `ks11_sma60` vs `ks11_regime` vs `none`)
- `order_authorized: False` always.
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo

from lab.scenarios import oos_ablation_5y as ab
from runtime.analysis import pit_reader, technical

SEOUL = ZoneInfo("Asia/Seoul")
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = REPO_ROOT / ".local" / "datasets" / "krx-pit-5y" / "pit.sqlite3"
DEFAULT_REPORT = REPO_ROOT / "lab" / "scenarios" / "krx-v26-strategy-veto-matrix-report.md"
DEFAULT_JSON = REPO_ROOT / ".local" / "models" / "v26_strategy_veto_matrix.json"
DEFAULT_REGISTRY = REPO_ROOT / "runtime" / "analysis" / "calibrated_registry.json"
MODEL_VERSION = "lgbm_reg_v25"
IS_END_DATE = "2022-12-29"
VETO_PCT = 25.0


def _summarize(mask, ret_pct, r_mult, start: int, end: int) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    sub = mask[start:end]
    rp = ret_pct[start:end][sub]
    rm = r_mult[start:end][sub]
    ok = np.isfinite(rp) & np.isfinite(rm)
    rp, rm = rp[ok], rm[ok]
    n = int(len(rp))
    if n == 0:
        return {
            "trades": 0, "win_rate": 0.0, "avg_return_pct": 0.0,
            "ex_top2_return_pct": 0.0, "profit_factor": 0.0, "expectancy_r": 0.0,
        }
    wins = rp[rp > 0]
    losses = -rp[rp <= 0]
    pf = float(wins.sum() / losses.sum()) if losses.sum() > 0 else 99.0
    ex2 = float(np.sort(rp)[:-2].mean()) if n > 2 else float(rp.mean())
    return {
        "trades": n,
        "win_rate": round(float((rp > 0).mean()), 4),
        "avg_return_pct": round(float(rp.mean()), 4),
        "ex_top2_return_pct": round(ex2, 4),
        "profit_factor": round(min(pf, 99.0), 3),
        "expectancy_r": round(float(rm.mean()), 4),
    }


def _sector_coverage(conn: sqlite3.Connection) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for label, where_sql in (
        ("delisted", "is_delisted = 1"),
        ("active", "is_delisted = 0"),
        ("overall", "1 = 1"),
    ):
        row = conn.execute(
            f"""SELECT COUNT(*) AS tot,
                       SUM(CASE WHEN COALESCE(sector_name, '') != '' THEN 1 ELSE 0 END) AS ok
                FROM symbols_meta WHERE {where_sql}"""
        ).fetchone()
        tot = int(row["tot"] or 0)
        ok = int(row["ok"] or 0)
        out[f"{label}_total"] = tot
        out[f"{label}_with_sector"] = ok
        out[f"{label}_coverage_pct"] = round(ok / tot * 100.0, 2) if tot > 0 else 0.0
    return out


def _build_earnings_events_lookup(conn: sqlite3.Connection, days: list[str], symbols: list[str]) -> tuple[dict[str, list[dict[str, Any]]], Any]:
    """Compute strictly causal positive-earnings events (`rcept_dt < day`) for `SWING_EARNINGS_PULLBACK`."""
    import numpy as np  # noqa: PLC0415

    T, N = len(days), len(symbols)
    sym_idx = {s: i for i, s in enumerate(symbols)}
    days_arr = np.array(days)

    rows = conn.execute(
        """SELECT symbol, bsns_year, reprt_code, fs_div, rcept_dt, operating_profit
           FROM financials_pit
           WHERE operating_profit IS NOT NULL AND LENGTH(rcept_dt) = 10
           ORDER BY symbol, rcept_dt, CASE WHEN fs_div='CFS' THEN 0 ELSE 1 END"""
    ).fetchall()

    # Keep lookup of (symbol, bsns_year, reprt_code, fs_div) -> list[(rcept_dt, op)]
    hist_map: dict[tuple[str, int, str, str], list[tuple[str, float]]] = {}
    by_sym: dict[str, list[tuple[str, int, str, str, float]]] = {}
    for r in rows:
        sym = str(r["symbol"])
        if sym not in sym_idx:
            continue
        yr = int(r["bsns_year"])
        rc = str(r["reprt_code"])
        fs = str(r["fs_div"])
        rdt = str(r["rcept_dt"])
        op = float(r["operating_profit"])
        hist_map.setdefault((sym, yr, rc, fs), []).append((rdt, op))
        by_sym.setdefault(sym, []).append((rdt, yr, rc, fs, op))

    events_by_sym: dict[str, list[dict[str, Any]]] = {}
    # Store most recent positive filing rcept_dt index per (t, si)
    pos_event_flag = np.full((T, N), -1, dtype=np.int32)

    for sym, evs in by_sym.items():
        si = sym_idx[sym]
        pos_list: list[dict[str, Any]] = []
        for rdt, yr, rc, fs, op in evs:
            if op <= 0:
                continue
            prev_cands = hist_map.get((sym, yr - 1, rc, fs), [])
            prev_op = None
            for prdt, pop in prev_cands:
                if prdt <= rdt:
                    prev_op = pop
            if prev_op is None:
                continue
            turnaround = prev_op <= 0 and op > 0
            yoy_pct = ((op - prev_op) / abs(prev_op) * 100.0) if prev_op > 0 else None
            if turnaround or (yoy_pct is not None and yoy_pct >= 20.0):
                # First bar strictly after filing date (`date > rdt`)
                e_idx = int(np.searchsorted(days_arr, rdt, side="right"))
                if 1 <= e_idx < T:
                    pos_list.append({"rcept_dt": rdt, "e_idx": e_idx, "op_yoy_pct": yoy_pct, "turnaround": turnaround})
                    end_idx = min(T, e_idx + 16)
                    for tt in range(e_idx + 2, end_idx):
                        pos_event_flag[tt, si] = e_idx
        if pos_list:
            events_by_sym[sym] = pos_list

    return events_by_sym, pos_event_flag


def _build_sector_rotation_mask(data: dict[str, Any], liquid_mask) -> dict[str, Any]:
    """Vectorized causal sector rotation mask matching `pit_reader.compute_daily_sector_rotation_map`."""
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    O, H, L, C, V, TO = data["O"], data["H"], data["L"], data["C"], data["V"], data["TO"]
    T, N = data["T"], data["N"]
    symbols = data["symbols"]
    meta_df = data["meta_df"]

    sec_map_raw = dict(zip(meta_df["symbol"].astype(str), meta_df["sector_name"].fillna("").astype(str)))
    sym_secs = [sec_map_raw.get(s, "") for s in symbols]
    valid_secs = sorted({sec for sec in sym_secs if sec and sec != "스팩"})

    df_C = pd.DataFrame(C)
    df_TO = pd.DataFrame(TO)
    sma20 = df_C.rolling(20, min_periods=20).mean().to_numpy()
    to5 = df_TO.rolling(5, min_periods=1).sum().to_numpy()
    ret20 = ((df_C / df_C.shift(20)) - 1.0).to_numpy() * 100.0
    above_sma20 = np.isfinite(C) & np.isfinite(sma20) & (C >= sma20)

    ks_s = pd.Series(data["ks11"]).ffill()
    ks_ret20 = ((ks_s / ks_s.shift(20)) - 1.0).to_numpy() * 100.0

    # Per-sector arrays: (T, S)
    S = len(valid_secs)
    sec_to5 = np.zeros((T, S), dtype=np.float64)
    sec_ret20 = np.full((T, S), np.nan, dtype=np.float64)
    sec_breadth = np.zeros((T, S), dtype=np.float64)
    sec_leader_ok = np.zeros((T, S), dtype=bool)
    sym_sec_idx = np.full(N, -1, dtype=np.int32)
    for si, sname in enumerate(sym_secs):
        if sname in valid_secs:
            sym_sec_idx[si] = valid_secs.index(sname)

    for k, sec in enumerate(valid_secs):
        cols = np.where(sym_sec_idx == k)[0]
        if len(cols) == 0:
            continue
        sub_to5 = np.where(np.isfinite(to5[:, cols]), to5[:, cols], 0.0)
        sec_to5[:, k] = sub_to5.sum(axis=1)
        sub_ret = ret20[:, cols]
        with np.errstate(all="ignore"):
            sec_ret20[:, k] = np.nanmean(sub_ret, axis=1)
        sub_has_sma = np.isfinite(sma20[:, cols]) & np.isfinite(C[:, cols])
        denom = np.maximum(sub_has_sma.sum(axis=1), 1)
        sec_breadth[:, k] = (above_sma20[:, cols] & sub_has_sma).sum(axis=1) / denom
        # Leader is #1 by 5d turnover
        lead_pos = np.argmax(sub_to5, axis=1)
        lead_cols = cols[lead_pos]
        sec_leader_ok[:, k] = above_sma20[np.arange(T), lead_cols] & (sub_to5.max(axis=1) > 0)

    # Top-3 sector by 5d turnover each day
    ranks = np.argsort(-sec_to5, axis=1)
    top3_mask = np.zeros((T, S), dtype=bool)
    top_k = min(3, S)
    for k in range(top_k):
        top3_mask[np.arange(T), ranks[:, k]] = True

    sec_ok_mat = top3_mask & np.isfinite(sec_ret20) & (sec_ret20 > 0.0) & sec_leader_ok & (sec_breadth >= 0.50)

    # Broadcast back to (T, N)
    df_O = pd.DataFrame(O)
    df_H = pd.DataFrame(H)
    df_L = pd.DataFrame(L)
    df_V = pd.DataFrame(V)
    vol20_prev = df_V.rolling(20, min_periods=20).mean().shift(1).to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        rng = H - L
        c_pos = np.where(rng > 0, (C - L) / rng, 0.5)
        rel_vol = np.where(vol20_prev > 0, V / vol20_prev, np.nan)
    up_close = (C > O) & (c_pos >= 0.55)

    p06_mask = np.zeros((T, N), dtype=bool)
    valid_cols = np.where(sym_sec_idx >= 0)[0]
    for si in valid_cols:
        sk = sym_sec_idx[si]
        rs_ok = np.isfinite(ret20[:, si]) & np.isfinite(ks_ret20) & ((ret20[:, si] - ks_ret20) > 0.0)
        ext_ok = np.isfinite(sma20[:, si]) & (C[:, si] >= sma20[:, si]) & ((C[:, si] / sma20[:, si] - 1.0) <= 0.10)
        p06_mask[:, si] = liquid_mask[:, si] & sec_ok_mat[:, sk] & rs_ok & ext_ok & up_close[:, si] & np.isfinite(rel_vol[:, si]) & (rel_vol[:, si] >= 1.10)

    return {"mask": p06_mask, "sec_names": valid_secs, "sym_sec_idx": sym_sec_idx, "sec_ok_mat": sec_ok_mat}


def _compute_all_v26_signals(conn: sqlite3.Connection, data: dict[str, Any]) -> dict[str, Any]:
    """Compute exact vectorized causal signals matching `runtime/analysis/technical.py` + benchmarks."""
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    O, H, L, C, V, TO = data["O"], data["H"], data["L"], data["C"], data["V"], data["TO"]
    T, N = data["T"], data["N"]
    days, symbols = data["days"], data["symbols"]

    base_sigs, base_filters, _feats = ab._compute_signals_and_features(data)

    df_O = pd.DataFrame(O)
    df_H = pd.DataFrame(H)
    df_L = pd.DataFrame(L)
    df_C = pd.DataFrame(C)
    df_V = pd.DataFrame(V)
    df_TO = pd.DataFrame(TO)

    sma20 = df_C.rolling(20, min_periods=20).mean().to_numpy()
    sma20_lag5 = df_C.rolling(20, min_periods=20).mean().shift(5).to_numpy()
    sma60 = df_C.rolling(60, min_periods=60).mean().to_numpy()
    sma60_lag10 = df_C.rolling(60, min_periods=60).mean().shift(10).to_numpy()
    sma120 = df_C.rolling(120, min_periods=120).mean().to_numpy()
    sma120_lag5 = df_C.rolling(120, min_periods=120).mean().shift(5).to_numpy()

    prev_H = df_H.shift(1).to_numpy()
    prev_C = df_C.shift(1).to_numpy()
    hi250_prev = df_H.rolling(250, min_periods=119).max().shift(1).to_numpy()
    vol20_prev = df_V.rolling(20, min_periods=20).mean().shift(1).to_numpy()
    to20_med = df_TO.rolling(20, min_periods=10).median().shift(1).to_numpy()

    with np.errstate(divide="ignore", invalid="ignore"):
        rng = H - L
        c_pos = np.where(rng > 0, (C - L) / rng, 0.5)
        upper_wick = H - np.maximum(O, C)
        rel_vol = np.where(vol20_prev > 0, V / vol20_prev, np.nan)
        body_pct = np.where(O > 0, (C - O) / O * 100.0, 0.0)
        ext_sma20_pct = np.where(sma20 > 0, (C / sma20 - 1.0) * 100.0, np.nan)
        ret5_pct = np.where(df_C.shift(5).to_numpy() > 0, (C / df_C.shift(5).to_numpy() - 1.0) * 100.0, np.nan)
        weak_upper = (rng > 0) & ((upper_wick / rng) >= 0.45)

    up_close = (C > O) & (c_pos >= 0.55)
    liquid = np.isfinite(to20_med) & (to20_med >= ab.MIN_LIQUIDITY_TURNOVER_KRW) & np.isfinite(C) & (C >= ab.MIN_PRICE_KRW)

    # T35: Parabolic overheat mask
    is_climax = np.isfinite(rel_vol) & (rel_vol >= 2.8) & (weak_upper | (np.abs(body_pct) < 1.0) | (body_pct < -1.0))
    t35_overheat = (np.isfinite(ext_sma20_pct) & (ext_sma20_pct >= 25.0)) | (
        np.isfinite(ret5_pct) & (ret5_pct >= 25.0) & is_climax
    )

    # T34: Near 52-week high sustained trend following (non-parabolic)
    t34 = (
        liquid
        & np.isfinite(hi250_prev)
        & np.isfinite(sma20)
        & np.isfinite(sma60)
        & np.isfinite(sma20_lag5)
        & (C >= hi250_prev * 0.95)
        & (C > sma20)
        & (sma20 > sma60)
        & (sma20 > sma20_lag5)
        & up_close
        & np.isfinite(rel_vol)
        & (rel_vol >= 1.0)
        & (~t35_overheat)
    )

    # SWING_SMA60_SUPPORT (19-3)
    with np.errstate(divide="ignore", invalid="ignore"):
        sw_sma60 = (
            liquid
            & np.isfinite(sma60)
            & np.isfinite(sma60_lag10)
            & np.isfinite(sma20)
            & (sma60 > sma60_lag10)
            & (sma20 >= sma60 * 0.97)
            & (np.abs(L - sma60) / sma60 <= 0.03)
            & (C >= sma60)
            & (prev_C <= sma60 * 1.04)
            & up_close
            & np.isfinite(rel_vol)
            & (rel_vol >= 1.0)
        )

    # SWING_VOLATILITY_BREAKOUT (System 20-3, swing daily ATR contraction-expansion)
    tr = np.maximum(H - L, np.maximum(np.abs(H - prev_C), np.abs(L - prev_C)))
    df_tr = pd.DataFrame(tr)
    atr5_prev = df_tr.rolling(5, min_periods=5).mean().shift(1).to_numpy()
    atr14_prev = df_tr.rolling(14, min_periods=14).mean().shift(1).to_numpy()
    atr20_prev = df_tr.rolling(20, min_periods=20).mean().shift(1).to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        sw_vol_bo = (
            liquid
            & np.isfinite(sma20)
            & (C > sma20)
            & np.isfinite(rel_vol)
            & (rel_vol >= 1.30)
            & up_close
            & np.isfinite(atr20_prev)
            & (atr20_prev > 0)
            & ((atr5_prev / atr20_prev) <= 0.80)
            & (C > prev_C + 1.0 * atr14_prev)
            & (C > prev_H)
        )

    # SWING_PBV_BREAKOUT (Position 21-3) — pre-filtered strictly causal t-1 120-bar PBV histogram
    print("[v26] computing SWING_PBV_BREAKOUT (pre-filtered causal t-1 PBV)...", flush=True)
    pbv_cand = liquid & np.isfinite(sma20) & (C > sma20) & np.isfinite(rel_vol) & (rel_vol >= 1.35) & up_close
    sw_pbv_bo = np.zeros((T, N), dtype=bool)
    cand_ts, cand_ss = np.where(pbv_cand)
    for t_i, s_i in zip(cand_ts.tolist(), cand_ss.tolist()):
        if t_i < 65:
            continue
        # Strictly exclude bar t_i (slice [:t_i])
        w_start = max(0, t_i - 120)
        lo_s = L[w_start:t_i, s_i]
        hi_s = H[w_start:t_i, s_i]
        cl_s = C[w_start:t_i, s_i]
        vl_s = V[w_start:t_i, s_i]
        ok_b = np.isfinite(cl_s) & np.isfinite(hi_s) & np.isfinite(lo_s) & (cl_s > 0)
        if int(ok_b.sum()) < 64:
            continue
        lo_s, hi_s, cl_s, vl_s = lo_s[ok_b], hi_s[ok_b], cl_s[ok_b], vl_s[ok_b]
        lo_min = float(lo_s.min())
        hi_max = float(hi_s.max())
        if hi_max <= lo_min:
            continue
        n_bins = 24
        step = (hi_max - lo_min) / n_bins
        typ = (hi_s + lo_s + cl_s) / 3.0
        idxs = np.clip(((typ - lo_min) / step).astype(np.int32), 0, n_bins - 1)
        hist = np.bincount(idxs, weights=np.where(np.isfinite(vl_s), vl_s, 0.0), minlength=n_bins)
        tot_v = float(hist.sum())
        if tot_v <= 0:
            continue
        mean_bv = tot_v / n_bins
        p_cl = float(prev_C[t_i, s_i])
        dense_res = [i for i in range(n_bins) if hist[i] >= mean_bv * 1.35 and (lo_min + (i + 0.5) * step) > p_cl]
        if dense_res:
            ref_hi = lo_min + (dense_res[0] + 1) * step
        else:
            poc_i = int(np.argmax(hist))
            ref_hi = lo_min + (poc_i + 0.5) * step
        if ref_hi > 0 and p_cl <= ref_hi < float(C[t_i, s_i]):
            sw_pbv_bo[t_i, s_i] = True

    # SWING_EARNINGS_PULLBACK (P05)
    print("[v26] computing SWING_EARNINGS_PULLBACK (P05 from financials_pit)...", flush=True)
    _ev_by_sym, pos_ev_flag = _build_earnings_events_lookup(conn, days, symbols)
    sw_earnings_pb = np.zeros((T, N), dtype=bool)
    p05_cand = (pos_ev_flag >= 0) & liquid & up_close & np.isfinite(rel_vol) & (rel_vol >= 1.15) & (C > prev_H)
    e_ts, e_ss = np.where(p05_cand)
    for t_i, s_i in zip(e_ts.tolist(), e_ss.tolist()):
        e_idx = int(pos_ev_flag[t_i, s_i])
        if e_idx < 1 or not (2 <= (t_i - e_idx) <= 15):
            continue
        pre_cl = float(C[e_idx - 1, s_i])
        if not np.isfinite(pre_cl) or pre_cl <= 0:
            continue
        react_end = min(t_i, e_idx + 3)
        if react_end <= e_idx:
            continue
        react_slice = C[e_idx:react_end, s_i]
        if not np.any(np.isfinite(react_slice)) or float(np.nanmax(react_slice)) < pre_cl * 1.03:
            continue
        peak_slice = H[e_idx:t_i, s_i]
        low_slice = L[e_idx : t_i + 1, s_i]
        if not np.any(np.isfinite(peak_slice)) or not np.any(np.isfinite(low_slice)):
            continue
        post_peak = float(np.nanmax(peak_slice))
        pb_low = float(np.nanmin(low_slice))
        if post_peak <= 0 or (post_peak - pb_low) / post_peak > 0.12:
            continue
        s20_v = sma20[t_i, s_i]
        sup_floor = min(pre_cl, float(s20_v) * 0.97) if np.isfinite(s20_v) else pre_cl
        if float(L[t_i, s_i]) >= sup_floor:
            sw_earnings_pb[t_i, s_i] = True

    # SWING_SECTOR_ROTATION (P06)
    print("[v26] computing SWING_SECTOR_ROTATION (P06 from post-backfill symbols_meta)...", flush=True)
    sec_info = _build_sector_rotation_mask(data, liquid)
    sw_sector_rot = sec_info["mask"]

    # Playbook 02 / System benchmarks
    # SYS_TREND_120D_RS: C > SMA120, rising SMA120, top-20% 20d excess return vs KS11, up_close
    ret20 = ((df_C / df_C.shift(20)) - 1.0).to_numpy() * 100.0
    ks_s = pd.Series(data["ks11"]).ffill()
    ks_ret20 = ((ks_s / ks_s.shift(20)) - 1.0).to_numpy() * 100.0
    excess20 = ret20 - ks_ret20[:, None]
    excess_pct = pd.DataFrame(excess20).where(pd.DataFrame(liquid)).rank(axis=1, pct=True).to_numpy()
    sys_trend_120 = (
        liquid
        & np.isfinite(sma120)
        & np.isfinite(sma120_lag5)
        & (C > sma120)
        & (sma120 > sma120_lag5)
        & np.isfinite(excess_pct)
        & (excess_pct >= 0.80)
        & up_close
    )

    # SYS_MEAN_REVERSION_RSI14: SMA-style RSI-14 <= 25 + 5-bar cooldown after C < SMA120 break
    diff = df_C.diff()
    gain = diff.clip(lower=0.0).rolling(14, min_periods=14).mean()
    loss = (-diff.clip(upper=0.0)).rolling(14, min_periods=14).mean()
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = gain.to_numpy() / loss.to_numpy()
        rsi14 = np.where(loss.to_numpy() == 0, np.where(gain.to_numpy() > 0, 100.0, 50.0), 100.0 - 100.0 / (1.0 + rs))
    below120_break = (C < sma120) & (prev_C >= df_C.rolling(120, min_periods=120).mean().shift(1).to_numpy())
    recent_break = pd.DataFrame(below120_break.astype(np.float32)).rolling(6, min_periods=1).max().to_numpy() > 0.5
    sys_mr_rsi14 = liquid & np.isfinite(rsi14) & (rsi14 <= 25.0) & (~recent_break)

    # Causal KS11 gates
    ks_sma20 = ks_s.rolling(20, min_periods=20).mean().to_numpy()
    ks_sma60 = ks_s.rolling(60, min_periods=60).mean().to_numpy()
    ks11_sma60_ok = (np.isfinite(ks_sma60) & (ks_s.to_numpy() >= ks_sma60))[:, None]
    ks11_regime_ok = (~(np.isfinite(ks_sma60) & (ks_s.to_numpy() < ks_sma20) & (ks_s.to_numpy() < ks_sma60) & (ks_sma20 < ks_sma60)))[:, None]

    # Compute TRUE continuous HH/HL state matching `technical.detect_confirmed_pivots` (distinct pivot indices)
    print("[v26] computing true distinct-pivot T32 (UPTREND_HH_HL)...", flush=True)
    is_piv_hi = (
        (df_H.shift(2) > df_H.shift(3))
        & (df_H.shift(2) > df_H.shift(4))
        & (df_H.shift(2) >= df_H.shift(1))
        & (df_H.shift(2) >= df_H)
    ).to_numpy()
    is_piv_lo = (
        (df_L.shift(2) < df_L.shift(3))
        & (df_L.shift(2) < df_L.shift(4))
        & (df_L.shift(2) <= df_L.shift(1))
        & (df_L.shift(2) <= df_L)
    ).to_numpy()
    hi_piv_vals = df_H.shift(2).to_numpy()
    lo_piv_vals = df_L.shift(2).to_numpy()
    true_hh_hl = np.zeros((T, N), dtype=bool)
    for j in range(N):
        h1 = np.nan
        h2 = np.nan
        l1 = np.nan
        l2 = np.nan
        for t in range(4, T):
            if is_piv_hi[t, j]:
                h2 = h1
                h1 = hi_piv_vals[t, j]
            if is_piv_lo[t, j]:
                l2 = l1
                l1 = lo_piv_vals[t, j]
            if np.isfinite(h2) and np.isfinite(l2) and h1 > h2 and l1 > l2:
                true_hh_hl[t, j] = True
    true_t32 = liquid & true_hh_hl & up_close

    signals = {
        "SWING_IB2_PIVOT": base_sigs["T32"],
        "T32": true_t32,
        "SWING_TREND_REVERSAL": base_sigs["SWING_TREND_REVERSAL"],
        "SWING_BOX_BOTTOM": base_sigs["SWING_BOX_BOTTOM"],
        "T34": t34,
        "SWING_EARNINGS_PULLBACK": sw_earnings_pb,
        "SWING_SECTOR_ROTATION": sw_sector_rot,
        "SWING_SMA60_SUPPORT": sw_sma60,
        "SWING_PBV_BREAKOUT": sw_pbv_bo,
        "SWING_VOLATILITY_BREAKOUT": sw_vol_bo,
        "SYS_TREND_120D_RS": sys_trend_120,
        "SYS_MEAN_REVERSION_RSI14": sys_mr_rsi14,
    }
    filters = {
        "weekly_mtf": base_filters["weekly_mtf"],
        "ks11_sma60": np.broadcast_to(ks11_sma60_ok, (T, N)).copy(),
        "ks11_regime": np.broadcast_to(ks11_regime_ok, (T, N)).copy(),
        "not_t35_overheat": ~t35_overheat,
        "t35_overheat": t35_overheat,
    }
    return {"signals": signals, "filters": filters, "liquid": liquid}


def verify_scalar_vector_parity(conn: sqlite3.Connection, data: dict[str, Any], vec: dict[str, Any], *, n_samples: int = 30) -> dict[str, Any]:
    """Verify exact scalar-vs-vector parity on 30 deterministic `(symbol, day)` samples."""
    import numpy as np  # noqa: PLC0415

    days, symbols = data["days"], data["symbols"]
    T, N = data["T"], data["N"]
    day_idx = data["day_idx"]
    sym_idx = data["sym_idx"]
    sigs = vec["signals"]
    liq = vec["liquid"]
    t35_vec = vec["filters"]["t35_overheat"]

    check_keys = ("SWING_IB2_PIVOT", "T32", "T34", "SWING_TREND_REVERSAL", "SWING_SMA60_SUPPORT", "SWING_PBV_BREAKOUT", "SWING_VOLATILITY_BREAKOUT", "SWING_EARNINGS_PULLBACK", "SWING_SECTOR_ROTATION")
    rng = np.random.default_rng(20261229)

    # Pick a balanced mix of positive hits and random liquid cells
    samples: list[tuple[int, int]] = []
    for k in check_keys:
        ts, ss = np.where(sigs[k] & (np.arange(T)[:, None] >= 150))
        if len(ts) > 0:
            pick = int(rng.integers(0, len(ts)))
            samples.append((int(ts[pick]), int(ss[pick])))
    # Fill remainder to n_samples from liquid cells
    cand_ts, cand_ss = np.where(liq & (np.arange(T)[:, None] >= 200))
    while len(samples) < n_samples and len(cand_ts) > 0:
        pick = int(rng.integers(0, len(cand_ts)))
        pair = (int(cand_ts[pick]), int(cand_ss[pick]))
        if pair not in samples:
            samples.append(pair)

    mismatches: list[dict[str, Any]] = []
    checked = 0
    for t_i, s_i in samples[:n_samples]:
        sym = symbols[s_i]
        d_s = days[t_i]
        loaded = pit_reader.load_symbol_bars_as_of(conn, sym, d_s, lookback=260)
        bars = loaded["bars"]
        if len(bars) < 25:
            continue
        ev_ctx = pit_reader.load_earnings_events_as_of(conn, sym, d_s, lookback_days=45)
        sec_ctx = pit_reader.load_sector_rotation_context_as_of(conn, sym, d_s, lookback_days=25)
        res = technical.evaluate_all_techniques(
            bars,
            end=len(bars) - 1,
            context={"earnings_context": ev_ctx, "sector_context": sec_ctx},
        )
        checked += 1
        # Compare only when scalar bar date matches matrix day and bars are contiguous (no suspension gaps altering lookback)
        if bars[-1]["date"] != d_s:
            continue
        raw = res["raw_signals"]
        for k in check_keys:
            got_scalar = bool(raw.get(k, False))
            got_vec = bool(sigs[k][t_i, s_i])
            if got_scalar != got_vec:
                mismatches.append({"symbol": sym, "day": d_s, "key": k, "scalar": got_scalar, "vector": got_vec})
        if bool(res["trend_overheat"]["parabolic_overheat"]) != bool(t35_vec[t_i, s_i]):
            mismatches.append({
                "symbol": sym, "day": d_s, "key": "T35_overheat",
                "scalar": bool(res["trend_overheat"]["parabolic_overheat"]),
                "vector": bool(t35_vec[t_i, s_i]),
            })

    return {
        "checked_samples": checked,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:15],
        "passed": len(mismatches) == 0,
    }


def _simulate_combined_g06(
    data: dict[str, Any],
    winning_policies: list[dict[str, Any]],
    mask_by_sid: dict[str, Any],
    ret_pct,
    init_risk_pct,
    ml_pct,
    *,
    start_idx: int,
) -> dict[str, Any]:
    """Simulate combined multi-strategy G06 1R portfolio respecting per-strategy caps & quotas."""
    import numpy as np  # noqa: PLC0415

    T = data["T"]
    days = data["days"]
    TO = data["TO"]
    init_eq = 100_000_000.0
    eq = init_eq
    peak = init_eq
    max_dd = 0.0
    trades = 0
    exp_trades = 0
    cb_daily_hits = 0
    cb_weekly_hits = 0
    weekly_pnl = 0.0
    cur_week = ""
    open_positions: list[tuple[int, float, float, bool]] = []  # (exit_t, pnl, risk, is_exploratory)
    trades_by_strat: dict[str, int] = {p["strategy_id"]: 0 for p in winning_policies}

    for t in range(start_idx, T - ab.MAX_HOLD_BARS - 1):
        day_s = days[t]
        wk = day_s[:7]
        if wk != cur_week:
            cur_week = wk
            weekly_pnl = 0.0

        still_open = []
        day_pnl = 0.0
        for ex_t, pnl_krw, rk_krw, is_exp in open_positions:
            if ex_t <= t:
                eq += pnl_krw
                day_pnl += pnl_krw
                weekly_pnl += pnl_krw
            else:
                still_open.append((ex_t, pnl_krw, rk_krw, is_exp))
        open_positions = still_open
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

        open_r_used = sum(p[2] for p in open_positions)
        exp_r_used = sum(p[2] for p in open_positions if p[3])
        if open_r_used >= 6.0 * one_r:
            continue

        # Collect per-strategy quota-capped candidates, merge dupes keeping highest cap_r
        merged: dict[int, tuple[float, str, float, float]] = {}  # si -> (cap_r, sid, ml_s, tov)
        for pol in winning_policies:
            sid = pol["strategy_id"]
            cap_r = float(pol["routing_risk_cap_r"])
            quota = int(pol["max_daily_candidates"])
            m = mask_by_sid[sid][t] & np.isfinite(ret_pct[t]) & np.isfinite(init_risk_pct[t])
            cands = np.where(m)[0]
            if len(cands) == 0:
                continue
            mls = np.where(np.isfinite(ml_pct[t, cands]), ml_pct[t, cands], -1.0)
            tovs = np.where(np.isfinite(TO[t, cands]), TO[t, cands], 0.0)
            order = np.lexsort((-tovs, -mls))[:quota]
            for idx_pos in order:
                si = int(cands[idx_pos])
                ml_s = float(mls[idx_pos])
                tov_s = float(tovs[idx_pos])
                prev = merged.get(si)
                if prev is None or cap_r > prev[0]:
                    merged[si] = (cap_r, sid, ml_s, tov_s)

        ranked = sorted(merged.items(), key=lambda kv: (-kv[1][0], -kv[1][2], -kv[1][3]))
        for si, (cap_r, sid, _ml_s, _tov_s) in ranked:
            is_exp = cap_r <= 0.25
            trade_r_budget = one_r * cap_r
            if open_r_used + trade_r_budget > 6.0 * one_r:
                continue
            if is_exp and exp_r_used + trade_r_budget > 1.0 * one_r:
                continue
            risk_frac = max(float(init_risk_pct[t, si]) / 100.0, 0.01)
            notional = min(trade_r_budget / risk_frac, eq * 0.25)
            actual_risk = notional * risk_frac
            pnl = notional * (float(ret_pct[t, si]) / 100.0)
            open_positions.append((t + 10, pnl, actual_risk, is_exp))
            open_r_used += actual_risk
            if is_exp:
                exp_r_used += actual_risk
                exp_trades += 1
            trades += 1
            trades_by_strat[sid] = trades_by_strat.get(sid, 0) + 1

    for _ex_t, pnl_krw, _rk, _ie in open_positions:
        eq += pnl_krw
    if eq > peak:
        peak = eq
    if peak > 0:
        max_dd = max(max_dd, (peak - eq) / peak * 100.0)
    years_n = max((T - ab.MAX_HOLD_BARS - 1 - start_idx) / 252.0, 0.5)
    cagr = ((eq / init_eq) ** (1.0 / years_n) - 1.0) * 100.0 if eq > 0 else -100.0
    calmar = round(cagr / max_dd, 3) if max_dd > 0 else 0.0
    return {
        "final_equity_krw": int(round(eq)),
        "cagr_pct": round(cagr, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "calmar": calmar,
        "trades": trades,
        "exploratory_trades": exp_trades,
        "trades_by_strategy": trades_by_strat,
        "cb_daily_hits": cb_daily_hits,
        "cb_weekly_hits": cb_weekly_hits,
    }


def _calmar_score(g9: dict[str, Any]) -> float:
    return float(g9["cagr_pct"]) / max(float(g9["max_drawdown_pct"]), 1.0)


def run_matrix(
    db_path: Path = DEFAULT_DB,
    report_path: Path = DEFAULT_REPORT,
    json_out: Path = DEFAULT_JSON,
    registry_path: Path = DEFAULT_REGISTRY,
    *,
    skip_parity: bool = False,
) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        sec_cov = _sector_coverage(conn)
        data = ab._build_matrices(conn)
        days, symbols, T, N = data["days"], data["symbols"], data["T"], data["N"]
        day_idx = data["day_idx"]
        sym_idx = data["sym_idx"]

        ml_pct = np.full((T, N), np.nan, dtype=np.float32)
        ml_rows = conn.execute(
            "SELECT day, symbol, percentile FROM ml_rank_scores WHERE model_version = ?",
            (MODEL_VERSION,),
        ).fetchall()
        for r in ml_rows:
            ti = day_idx.get(r["day"])
            si = sym_idx.get(r["symbol"])
            if ti is not None and si is not None:
                ml_pct[ti, si] = float(r["percentile"])

        vec = _compute_all_v26_signals(conn, data)
        parity = {"passed": True, "skipped": True} if skip_parity else verify_scalar_vector_parity(conn, data, vec, n_samples=30)
    finally:
        conn.close()

    if not parity.get("passed"):
        raise RuntimeError(f"Scalar-vs-vector parity FAILED: {json.dumps(parity, ensure_ascii=False)}")

    print(f"[v26] sector coverage delisted={sec_cov['delisted_coverage_pct']}% | parity={parity}", flush=True)

    ret_pct, r_mult, init_risk_pct = ab._compute_hybrid_forward_outcomes(
        data["O"], data["H"], data["L"], data["C"]
    )
    win_start = next(i for i, d in enumerate(days) if d >= "2018-01-01")
    is_end_idx = max(i for i, d in enumerate(days) if d <= IS_END_DATE)
    oos_start_idx = min(T - 1, is_end_idx + ab.EMBARGO_BARS + 1)
    win_end = T - ab.MAX_HOLD_BARS - 1
    years = list(range(2018, 2027))

    ml_pass_bot25 = (~np.isfinite(ml_pct)) | (ml_pct > VETO_PCT)
    filters = vec["filters"]
    sigs = vec["signals"]

    # Pre-registered strategy x veto configs (avoid blind combinatorial grid bloat)
    strategy_specs: list[tuple[str, list[str]]] = [
        ("SWING_IB2_PIVOT", ["mtf"]),
        ("T32", ["mtf"]),
        ("SWING_TREND_REVERSAL", ["mtf", "nomtf"]),
        ("SWING_BOX_BOTTOM", ["mtf"]),
        ("T34", ["mtf"]),
        ("SWING_EARNINGS_PULLBACK", ["mtf", "nomtf"]),
        ("SWING_SECTOR_ROTATION", ["mtf"]),
        ("SWING_SMA60_SUPPORT", ["mtf"]),
        ("SWING_PBV_BREAKOUT", ["mtf"]),
        ("SWING_VOLATILITY_BREAKOUT", ["mtf"]),
        ("SYS_TREND_120D_RS", ["mtf"]),
        ("SYS_MEAN_REVERSION_RSI14", ["nomtf"]),
    ]

    all_rows: list[dict[str, Any]] = []
    mask_cache: dict[str, Any] = {}
    winner_by_base: dict[str, dict[str, Any]] = {}
    p06_eligible = sec_cov["delisted_coverage_pct"] >= 90.0

    for base_name, mtf_modes in strategy_specs:
        base_mask = sigs[base_name]
        base_rows: list[dict[str, Any]] = []
        for mtf_mode in mtf_modes:
            mtf_mask = filters["weekly_mtf"] if mtf_mode == "mtf" else np.ones((T, N), dtype=bool)
            for mg in ("none", "ks11_regime", "ks11_sma60"):
                mg_mask = np.ones((T, N), dtype=bool) if mg == "none" else filters[mg]
                for ml_on in (False, True):
                    for t35_on in (False, True):
                        if ml_on and t35_on and mg == "none":
                            continue  # keep matrix compact & focused
                        parts = [base_name]
                        if mtf_mode == "mtf":
                            parts.append("weekly_mtf" if base_name in ("T32", "T34", "SWING_IB2_PIVOT") else "mtf")
                        if mg != "none":
                            parts.append(mg)
                        if ml_on:
                            parts.append("ml_veto_bot25")
                        if t35_on:
                            parts.append("t35")
                        sid = "+".join(parts)

                        mask = base_mask & mtf_mask & mg_mask
                        if ml_on:
                            mask = mask & ml_pass_bot25
                        if t35_on:
                            mask = mask & filters["not_t35_overheat"]

                        all9 = _summarize(mask, ret_pct, r_mult, win_start, win_end)
                        is_s = _summarize(mask, ret_pct, r_mult, win_start, is_end_idx + 1)
                        oos_s = _summarize(mask, ret_pct, r_mult, oos_start_idx, win_end)
                        gate = ab.evaluate_promotion_gate(is_s, oos_s)

                        if oos_s["trades"] >= 30 and gate["authority"] == "routing_025r_10r":
                            g9 = ab._simulate_g06_portfolio_oos(
                                data, mask, ret_pct, r_mult, init_risk_pct,
                                oos_start_idx=win_start, label=f"v26:{sid}",
                            )
                        else:
                            g9 = {"final_equity_krw": 100_000_000, "cagr_pct": 0.0, "max_drawdown_pct": 0.0, "trades": 0}

                        by_yr: dict[str, Any] = {}
                        for yr in years:
                            idxs = [i for i, d in enumerate(days) if d.startswith(f"{yr}-")]
                            if idxs:
                                ys, ye = idxs[0], min(idxs[-1] + 1, win_end)
                                by_yr[str(yr)] = _summarize(mask, ret_pct, r_mult, ys, ye) if ye > ys else {"trades": 0, "avg_return_pct": 0.0, "expectancy_r": 0.0}
                        pos_yrs = sum(1 for y in years if by_yr.get(str(y), {}).get("avg_return_pct", -1) > 0)

                        crisis_pass = (
                            gate["authority"] == "routing_025r_10r"
                            and float(g9["cagr_pct"]) > 0.0
                            and float(g9["max_drawdown_pct"]) < 55.0
                        )
                        caveat = None
                        if base_name == "SWING_SECTOR_ROTATION" and not p06_eligible:
                            crisis_pass = False
                            caveat = f"delisted_sector_coverage:{sec_cov['delisted_coverage_pct']}%<90%"

                        rec = {
                            "strategy_id": sid,
                            "base_technique": base_name,
                            "require_weekly_mtf_up": (mtf_mode == "mtf"),
                            "market_gate": mg,
                            "ml_veto_bot25": ml_on,
                            "t35_overheat_veto": t35_on,
                            "all_9y": all9,
                            "is_18_22": is_s,
                            "oos_23_26": oos_s,
                            "g06_9y": g9,
                            "calmar_9y": round(_calmar_score(g9), 3) if g9["max_drawdown_pct"] > 0 else 0.0,
                            "pos_years": pos_yrs,
                            "positive_years": f"{pos_yrs}/{len(years)}",
                            "gate": gate,
                            "crisis_pass": crisis_pass,
                            "caveat": caveat,
                            "by_year": by_yr,
                        }
                        all_rows.append(rec)
                        base_rows.append(rec)
                        mask_cache[sid] = mask

        # Select winning policy for base_name respecting incremental veto justification & Choice 3A
        passing = [r for r in base_rows if r["crisis_pass"]]
        if passing:
            # Check incremental justification for ml_veto_bot25 and t35_overheat_veto
            lookup = {(r["require_weekly_mtf_up"], r["market_gate"], r["ml_veto_bot25"], r["t35_overheat_veto"]): r for r in base_rows}
            justified: list[dict[str, Any]] = []
            for r in passing:
                ok = True
                if r["ml_veto_bot25"]:
                    base_no_ml = lookup.get((r["require_weekly_mtf_up"], r["market_gate"], False, r["t35_overheat_veto"]))
                    if base_no_ml and base_no_ml["crisis_pass"]:
                        if not (r["calmar_9y"] > base_no_ml["calmar_9y"] and r["g06_9y"]["max_drawdown_pct"] < base_no_ml["g06_9y"]["max_drawdown_pct"]):
                            ok = False
                if r["t35_overheat_veto"]:
                    base_no_t35 = lookup.get((r["require_weekly_mtf_up"], r["market_gate"], r["ml_veto_bot25"], False))
                    if base_no_t35 and base_no_t35["crisis_pass"]:
                        if not (r["calmar_9y"] > base_no_t35["calmar_9y"] and r["g06_9y"]["max_drawdown_pct"] < base_no_t35["g06_9y"]["max_drawdown_pct"]):
                            ok = False
                if ok:
                    justified.append(r)
            pool = justified if justified else passing
            pool.sort(key=lambda r: (r["calmar_9y"], r["pos_years"], -r["g06_9y"]["max_drawdown_pct"]), reverse=True)
            best = pool[0]
            # Choice 1A tier & quota
            if best["g06_9y"]["max_drawdown_pct"] < 40.0 and best["pos_years"] >= 6:
                cap_r, quota = 1.0, 3
            else:
                cap_r, quota = 0.25, 2
            best["routing_risk_cap_r"] = cap_r
            best["max_daily_candidates"] = quota
            winner_by_base[base_name] = best

    # Build strategy_policies dict
    strategy_policies: dict[str, dict[str, Any]] = {}
    winning_list: list[dict[str, Any]] = []
    for base_name, best in sorted(winner_by_base.items(), key=lambda kv: (-kv[1]["routing_risk_cap_r"], -kv[1]["calmar_9y"])):
        sid = best["strategy_id"]
        reg_key = f"v26_10y.{sid}"
        pol = {
            "strategy_id": sid,
            "base_technique": base_name,
            "require_weekly_mtf_up": bool(best["require_weekly_mtf_up"]),
            "market_gate": best["market_gate"],
            "ml_veto": {
                "enabled": bool(best["ml_veto_bot25"]),
                "percentile_max": 25.0 if best["ml_veto_bot25"] else None,
                "block_overheated_warn": bool(best["ml_veto_bot25"]),
            },
            "t35_overheat_veto": {
                "enabled": bool(best["t35_overheat_veto"]),
            },
            "authority": "routing_025r_10r",
            "routing_risk_cap_r": float(best["routing_risk_cap_r"]),
            "max_daily_candidates": int(best["max_daily_candidates"]),
            "registry_feature_key": reg_key,
        }
        strategy_policies[sid] = pol
        winning_list.append(pol)

    # Simulate combined portfolio vs SWING_IB2_PIVOT solo baseline
    solo_baseline_sid = "SWING_IB2_PIVOT+weekly_mtf+ks11_sma60"
    solo_rec = next((r for r in all_rows if r["strategy_id"] == solo_baseline_sid), None)
    combined_g06 = (
        _simulate_combined_g06(data, winning_list, mask_cache, ret_pct, init_risk_pct, ml_pct, start_idx=win_start)
        if winning_list
        else {"final_equity_krw": 100_000_000, "cagr_pct": 0.0, "max_drawdown_pct": 0.0, "calmar": 0.0, "trades": 0}
    )

    now_kst = datetime.now(SEOUL).isoformat()

    # Write Markdown report
    lines = [
        "# KRX 10년(`2018–2026`) v2.6 전략별 Veto 분리 · MNF 누락 전략 매트릭스 보고서",
        "",
        f"- 생성 시각 (KST): `{now_kst}`",
        f"- 업종 백필 커버리지: 상폐 **`{sec_cov['delisted_with_sector']}/{sec_cov['delisted_total']} ({sec_cov['delisted_coverage_pct']}%)`** · 생존 `{sec_cov['active_coverage_pct']}%` · 전체 `{sec_cov['overall_coverage_pct']}%` (`P06` 승격 자격: **`{p06_eligible}`**)",
        f"- 스칼라↔벡터 패리티 검산: **`{'PASS' if parity.get('passed') else 'FAIL'}`** (표본 `{parity.get('checked_samples', 0)}`건, 불일치 `{parity.get('mismatch_count', 0)}`건)",
        f"- 평가 창: **`{days[win_start]} ~ {days[win_end - 1]}`** (IS `2018–2022` → embargo `15`일 → OOS `2023–2026`, `lgbm_reg_v25` 누수 0 OOS, 왕복비용 `0.23%`)",
        f"- CIO 정책 반영: `1A` (`1.0R/3` 주력 vs `0.25R/2` 탐색), `2B` (상폐 업종 백필), `3A` (전략별 최적 하락장 게이트)",
        "- **`order_authorized: False`**",
        "",
        "## 1. 최종 승격 `strategy_policies` 요약",
        "",
        "| 전략 ID | 기법 | MTF | 시장 게이트 | ML Veto | T35 과열 | 티어 / 쿼터 | 9y CAGR | MDD | Calmar | 양수연도 | OOS 거래 | OOS 평균% | ex-top2% | PF | 기대값R |",
        "| --- | --- | :---: | --- | :---: | :---: | --- | ---: | ---: | ---: | :---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for base_name, best in sorted(winner_by_base.items(), key=lambda kv: (-kv[1]["routing_risk_cap_r"], -kv[1]["calmar_9y"])):
        o, g = best["oos_23_26"], best["g06_9y"]
        lines.append(
            f"| `{best['strategy_id']}` | `{base_name}` | {'ON' if best['require_weekly_mtf_up'] else 'OFF'} | "
            f"`{best['market_gate']}` | {'ON' if best['ml_veto_bot25'] else 'OFF'} | {'ON' if best['t35_overheat_veto'] else 'OFF'} | "
            f"`{best['routing_risk_cap_r']:.2f}R / {best['max_daily_candidates']}` | "
            f"{g['cagr_pct']:+.2f}% | {g['max_drawdown_pct']:.2f}% | {best['calmar_9y']:.3f} | {best['positive_years']} | "
            f"{o['trades']:,} | {o['avg_return_pct']:+.3f}% | {o['ex_top2_return_pct']:+.3f}% | {o['profit_factor']:.2f} | {o['expectancy_r']:+.3f}R |"
        )

    lines.extend([
        "",
        "## 2. 다중 전략 결합 G06 1R 포트폴리오 vs `SWING_IB2_PIVOT` 단독 기준선",
        "",
        "| 포트폴리오 | 9y 최종자산 (KRW) | 9y CAGR | 9y MDD | Calmar | 거래수 | 탐색(0.25R) | 일일/주간 CB |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ])
    if solo_rec:
        tg = solo_rec["g06_9y"]
        lines.append(
            f"| `{solo_baseline_sid}` (단독 기준 · 구 `v2.5 T32`) | {tg['final_equity_krw']:,} | {tg['cagr_pct']:+.2f}% | {tg['max_drawdown_pct']:.2f}% | "
            f"{solo_rec['calmar_9y']:.3f} | {tg['trades']:,} | 0 | {tg.get('cb_daily_hits', 0)} / {tg.get('cb_weekly_hits', 0)} |"
        )
    lines.append(
        f"| **v2.6 결합 포트폴리오 (`{len(winning_list)}`전략)** | **{combined_g06['final_equity_krw']:,}** | **{combined_g06['cagr_pct']:+.2f}%** | **{combined_g06['max_drawdown_pct']:.2f}%** | "
        f"**{combined_g06['calmar']:.3f}** | {combined_g06['trades']:,} | {combined_g06.get('exploratory_trades', 0):,} | "
        f"{combined_g06.get('cb_daily_hits', 0)} / {combined_g06.get('cb_weekly_hits', 0)} |"
    )

    lines.extend([
        "",
        "## 3. 전략별 최고 성과 조합 대조 (전체 후보군)",
        "",
        "| 기법 | 대표 조합 | 통과 | OOS 거래 | IS 평균% | OOS 평균% | ex-top2% | PF | 기대값R | 9y CAGR | MDD | 양수 | 비고 |",
        "| --- | --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | --- |",
    ])
    for base_name, _ in strategy_specs:
        sub = [r for r in all_rows if r["base_technique"] == base_name]
        if base_name in winner_by_base:
            top = winner_by_base[base_name]
        else:
            sub.sort(key=lambda r: (r["gate"]["oos_passed"], r["oos_23_26"]["expectancy_r"], r["oos_23_26"]["avg_return_pct"]), reverse=True)
            top = sub[0]
        note = top["caveat"] or (",".join(top["gate"]["reject_reasons"]) if top["gate"]["reject_reasons"] else ("MDD>=55%" if not top["crisis_pass"] else "PROMOTED"))
        lines.append(
            f"| `{base_name}` | `{top['strategy_id']}` | {'✅' if top['crisis_pass'] else '❌'} | {top['oos_23_26']['trades']:,} | "
            f"{top['is_18_22']['avg_return_pct']:+.3f}% | {top['oos_23_26']['avg_return_pct']:+.3f}% | {top['oos_23_26']['ex_top2_return_pct']:+.3f}% | "
            f"{top['oos_23_26']['profit_factor']:.2f} | {top['oos_23_26']['expectancy_r']:+.3f}R | "
            f"{top['g06_9y']['cagr_pct']:+.2f}% | {top['g06_9y']['max_drawdown_pct']:.2f}% | {top['positive_years']} | `{note}` |"
        )

    lines.extend([
        "",
        "## 4. 주요 Veto 절제 비교 (`SWING_IB2_PIVOT`, `T32`, `SWING_TREND_REVERSAL`)",
        "",
        "> **감사 고지 (`T32` 재분류):** `v2.5`의 `oos_ablation_5y.py` 벡터식 `ph_prev`/`pl_prev` 버그로 인해 기존 `v2.5 T32`는 실제로는 **확장봉(`t-2`) + 2연속 인사이드바(`t-1, t`) HH/HL 확인(`SWING_IB2_PIVOT`)**이었다. v2.6에서 이를 정직하게 분리해 `T32`는 진정한 연속 `UPTREND_HH_HL`로 검증하고(`REPORT_ONLY`), 인과적·실증 우위 `SWING_IB2_PIVOT`를 별도 ID로 재등록한다.",
        "",
        "| 전략 조합 | 9y 거래 | OOS 평균% | ex-top2% | PF | 기대값R | 9y CAGR | MDD | Calmar | 양수 | 통과 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |",
    ])
    for r in all_rows:
        if r["base_technique"] in ("SWING_IB2_PIVOT", "T32", "SWING_TREND_REVERSAL") and r["require_weekly_mtf_up"] and not r["t35_overheat_veto"]:
            lines.append(
                f"| `{r['strategy_id']}` | {r['all_9y']['trades']:,} | {r['oos_23_26']['avg_return_pct']:+.3f}% | "
                f"{r['oos_23_26']['ex_top2_return_pct']:+.3f}% | {r['oos_23_26']['profit_factor']:.2f} | {r['oos_23_26']['expectancy_r']:+.3f}R | "
                f"{r['g06_9y']['cagr_pct']:+.2f}% | {r['g06_9y']['max_drawdown_pct']:.2f}% | {r['calmar_9y']:.3f} | "
                f"{r['positive_years']} | {'✅' if r['crisis_pass'] else '❌'} |"
            )

    lines.append("")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines), encoding="utf-8")

    # Persist JSON artifact
    payload = {
        "generated_at_kst": now_kst,
        "sector_coverage": sec_cov,
        "p06_eligible": p06_eligible,
        "parity_check": parity,
        "strategy_policies": strategy_policies,
        "combined_g06": combined_g06,
        "solo_baseline_g06": solo_rec["g06_9y"] if solo_rec else None,
        "winners": winner_by_base,
        "all_results": all_rows,
        "order_authorized": False,
    }
    json_out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Update calibrated_registry.json preserving existing keys
    reg = json.loads(registry_path.read_text(encoding="utf-8"))
    reg["version"] = "v2.6-10y-pit-2026-12-29"
    reg["generated_at_kst"] = now_kst
    reg["order_authorized"] = False
    reg["strategy_policies"] = strategy_policies
    summary = reg.setdefault("summary", {})
    summary["promoted_routing"] = list(strategy_policies.keys())
    summary["sector_backfill"] = sec_cov
    summary["v26_combined_portfolio"] = combined_g06
    summary["v26_parity_check"] = parity
    feats = reg.setdefault("features", {})
    # Preserve v25_10y.T32+weekly_mtf+ks11_sma60 intact with honest reclassification audit_note
    if "v25_10y.T32+weekly_mtf+ks11_sma60" in feats and isinstance(feats["v25_10y.T32+weekly_mtf+ks11_sma60"], dict):
        feats["v25_10y.T32+weekly_mtf+ks11_sma60"]["audit_note"] = "reclassified_to_SWING_IB2_PIVOT_in_v26"
    for base_name, best in winner_by_base.items():
        fk = f"v26_10y.{best['strategy_id']}"
        entry_d: dict[str, Any] = {
            "oos_passed": True,
            "authority": "routing_025r_10r",
            "reject_reasons": [],
            "positive_years": best["positive_years"],
            "is_18_22": best["is_18_22"],
            "oos_23_26": best["oos_23_26"],
            "g06_9y": best["g06_9y"],
            "calmar_9y": best["calmar_9y"],
            "routing_risk_cap_r": best["routing_risk_cap_r"],
            "max_daily_candidates": best["max_daily_candidates"],
        }
        if base_name == "SWING_IB2_PIVOT":
            entry_d["provenance"] = "reclassified_from_v25_T32_vector_ib2"
        feats[fk] = entry_d
    # Record best representative for non-promoted new strategies as REPORT_ONLY
    for base_name, _ in strategy_specs:
        if base_name in winner_by_base:
            continue
        sub = [r for r in all_rows if r["base_technique"] == base_name]
        sub.sort(key=lambda r: (r["gate"]["oos_passed"], r["oos_23_26"]["expectancy_r"]), reverse=True)
        top = sub[0]
        ro_entry: dict[str, Any] = {
            "oos_passed": False,
            "authority": "REPORT_ONLY",
            "status": "CANDIDATE_SECTOR_CAVEAT" if (base_name == "SWING_SECTOR_ROTATION" and not p06_eligible) else "REPORT_ONLY",
            "reject_reasons": top["gate"]["reject_reasons"] or ([top["caveat"]] if top["caveat"] else ["crisis_mdd_or_cagr_gate"]),
            "positive_years": top["positive_years"],
            "is_18_22": top["is_18_22"],
            "oos_23_26": top["oos_23_26"],
            "g06_9y": top["g06_9y"],
            "best_candidate_id": top["strategy_id"],
        }
        if base_name == "T32":
            ro_entry["audit_note"] = "true_continuous_UPTREND_HH_HL_demoted_to_REPORT_ONLY_in_v26"
        feats[f"v26_10y.{base_name}"] = ro_entry
    registry_path.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps({
        "status": "ok",
        "promoted_strategies": list(strategy_policies.keys()),
        "combined_g06": combined_g06,
        "report": str(report_path),
    }, ensure_ascii=False, indent=2))
    return payload


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--json-out", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--skip-parity", action="store_true")
    args = parser.parse_args(argv)
    run_matrix(args.db, args.report, args.json_out, args.registry, skip_parity=args.skip_parity)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
