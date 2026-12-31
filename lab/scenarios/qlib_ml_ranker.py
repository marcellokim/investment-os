"""Qlib-style PIT Cross-Sectional `LightGBM 4.7.0` Ranker (`LGBMRanker`).

Runs strictly under `lab/` using `.local/scenario-venv/bin/python` with
`LD_LIBRARY_PATH=.local/scenario-venv/lib` so bundled `libgomp.so.1` loads
without `sudo`.

Features (all strictly causal `<= t`, zero lookahead):
- 20 Qlib Alpha-style OHLCV/momentum/short-term-reversal/volatility/liquidity factors
- 4 OpenDART PIT fundamental factors (`rcept_dt <= t`): rev YoY, op margin, debt ratio, PBR
- 4 KRX investor-flow factors (`day <= t`): 5d/20d foreign & institution net buy / 20d avg turnover

Outputs:
- Trained model: `.local/models/lgbm_ranker_v24.txt`
- Metadata + OOS RankIC/RankICIR/L-S spread: `.local/models/lgbm_ranker_v24_meta.json`
- DB table `ml_rank_scores` inside `pit.sqlite3` (OOS + latest day cross-sectional scores)
- Daily JSON snapshot: `.local/daily/ml_scores/<day>.json`

Never authorizes orders (`order_authorized: False`).
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo

SEOUL = ZoneInfo("Asia/Seoul")
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = REPO_ROOT / ".local" / "datasets" / "krx-pit-5y" / "pit.sqlite3"
DEFAULT_MODEL_PATH = REPO_ROOT / ".local" / "models" / "lgbm_ranker_v24.txt"
DEFAULT_META_PATH = REPO_ROOT / ".local" / "models" / "lgbm_ranker_v24_meta.json"
DEFAULT_DAILY_ML_DIR = REPO_ROOT / ".local" / "daily" / "ml_scores"
MODEL_VERSION = "lgbm_ranker_v24"
IS_END_DATE = "2024-12-30"
EMBARGO_BARS = 15
ROUND_TRIP_COST_PCT = 0.23
MIN_LIQUIDITY_TO = 500_000_000.0
MIN_PRICE_KRW = 1000.0

FEATURE_NAMES: tuple[str, ...] = (
    "roc_1", "roc_3", "roc_5", "roc_10", "roc_20", "roc_60",
    "close_sma5_r", "close_sma20_r", "close_sma60_r", "sma5_20_r",
    "vol_std5", "vol_std20", "rsv_20", "close_hi250_r",
    "gap_open_prevc", "intraday_body", "close_pos",
    "rel_vol_20", "vol_5_20", "log_to20",
    "amihud_illiq", "corr_cv10",
    "rev_yoy_pct", "op_margin_pct", "debt_ratio_pct", "pbr_log",
    "foreign_5d_to", "foreign_20d_to", "inst_5d_to", "inst_20d_to",
)


def _now_kst() -> str:
    return datetime.now(SEOUL).isoformat()


def _ensure_scores_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS ml_rank_scores (
            day TEXT NOT NULL,
            symbol TEXT NOT NULL,
            score REAL NOT NULL,
            percentile REAL NOT NULL,
            decile INTEGER NOT NULL,
            overheated_warn INTEGER NOT NULL DEFAULT 0,
            model_version TEXT NOT NULL,
            PRIMARY KEY (day, symbol, model_version)
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ml_sym_day ON ml_rank_scores (symbol, day)")


def _load_matrices_and_features(
    db_path: Path,
    *,
    start_day: str = "2022-01-01",
    end_day: str | None = None,
) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    try:
        where_extra = " AND day >= ?"
        params: list[Any] = [start_day]
        if end_day:
            where_extra += " AND day <= ?"
            params.append(end_day)
        df = pd.read_sql_query(
            f"""SELECT day, symbol, adj_open, adj_high, adj_low, adj_close, volume, turnover_krw, mktcap_krw
                FROM daily_ohlcv
                WHERE state = 'traded' AND adj_close IS NOT NULL AND adj_close > 0{where_extra}
                ORDER BY day, symbol""",
            conn,
            params=params,
        )
        # Investor flow PIT (may be empty if not backfilled yet)
        try:
            inv_df = pd.read_sql_query(
                f"""SELECT day, symbol, foreign_net_krw, inst_net_krw
                    FROM investor_flow_pit
                    WHERE day >= ?{(' AND day <= ?' if end_day else '')}""",
                conn,
                params=params,
            )
        except Exception:
            inv_df = pd.DataFrame(columns=["day", "symbol", "foreign_net_krw", "inst_net_krw"])

        # OpenDART PIT financials (strictly keyed by rcept_dt)
        fin_start_day = f"{max(2015, int(start_day[:4]) - 1)}-01-01"
        fin_df = pd.read_sql_query(
            """SELECT symbol, rcept_dt AS day, bsns_year, reprt_code, fs_div,
                      revenue, operating_profit, total_liabilities, total_equity
               FROM financials_pit
               WHERE rcept_dt IS NOT NULL AND rcept_dt >= ?
               ORDER BY symbol, rcept_dt, fs_div DESC""",
            conn,
            params=[fin_start_day],
        )
    finally:
        conn.close()

    days = sorted(df["day"].unique().tolist())
    symbols = sorted(df["symbol"].unique().tolist())
    day_idx = {d: i for i, d in enumerate(days)}
    sym_idx = {s: i for i, s in enumerate(symbols)}
    T, N = len(days), len(symbols)

    di = df["day"].map(day_idx).to_numpy(dtype=np.int32)
    si = df["symbol"].map(sym_idx).to_numpy(dtype=np.int32)

    O = np.full((T, N), np.nan, dtype=np.float64)
    H = np.full((T, N), np.nan, dtype=np.float64)
    L = np.full((T, N), np.nan, dtype=np.float64)
    C = np.full((T, N), np.nan, dtype=np.float64)
    V = np.zeros((T, N), dtype=np.float64)
    TO = np.zeros((T, N), dtype=np.float64)
    MC = np.full((T, N), np.nan, dtype=np.float64)

    O[di, si] = df["adj_open"].to_numpy(dtype=np.float64)
    H[di, si] = df["adj_high"].to_numpy(dtype=np.float64)
    L[di, si] = df["adj_low"].to_numpy(dtype=np.float64)
    C[di, si] = df["adj_close"].to_numpy(dtype=np.float64)
    V[di, si] = df["volume"].to_numpy(dtype=np.float64)
    TO[di, si] = df["turnover_krw"].to_numpy(dtype=np.float64)
    MC[di, si] = df["mktcap_krw"].to_numpy(dtype=np.float64)

    df_C = pd.DataFrame(C)
    df_H = pd.DataFrame(H)
    df_L = pd.DataFrame(L)
    df_V = pd.DataFrame(V)
    df_TO = pd.DataFrame(TO)
    ret1 = df_C.pct_change(1, fill_method=None)

    sma5 = df_C.rolling(5, min_periods=5).mean().to_numpy()
    sma20 = df_C.rolling(20, min_periods=20).mean().to_numpy()
    sma60 = df_C.rolling(60, min_periods=60).mean().to_numpy()
    hi20 = df_H.rolling(20, min_periods=10).max().to_numpy()
    lo20 = df_L.rolling(20, min_periods=10).min().to_numpy()
    hi250 = df_H.rolling(250, min_periods=60).max().to_numpy()
    vol20_prev = df_V.rolling(20, min_periods=10).mean().shift(1).to_numpy()
    vol5 = df_V.rolling(5, min_periods=3).mean().to_numpy()
    to20_med = df_TO.rolling(20, min_periods=10).median().shift(1).to_numpy()
    to20_avg = df_TO.rolling(20, min_periods=5).mean().to_numpy()
    prev_C = df_C.shift(1).to_numpy()

    with np.errstate(divide="ignore", invalid="ignore"):
        roc_1 = df_C.pct_change(1, fill_method=None).to_numpy()
        roc_3 = df_C.pct_change(3, fill_method=None).to_numpy()
        roc_5 = df_C.pct_change(5, fill_method=None).to_numpy()
        roc_10 = df_C.pct_change(10, fill_method=None).to_numpy()
        roc_20 = df_C.pct_change(20, fill_method=None).to_numpy()
        roc_60 = df_C.pct_change(60, fill_method=None).to_numpy()
        close_sma5_r = C / sma5 - 1.0
        close_sma20_r = C / sma20 - 1.0
        close_sma60_r = C / sma60 - 1.0
        sma5_20_r = sma5 / sma20 - 1.0
        vol_std5 = ret1.rolling(5, min_periods=4).std().to_numpy()
        vol_std20 = ret1.rolling(20, min_periods=12).std().to_numpy()
        rsv_20 = np.where((hi20 - lo20) > 0, (C - lo20) / (hi20 - lo20), 0.5)
        close_hi250_r = C / hi250 - 1.0
        gap_open_prevc = O / prev_C - 1.0
        intraday_body = (C - O) / O
        rng = H - L
        close_pos = np.where(rng > 0, (C - L) / rng, 0.5)
        rel_vol_20 = np.where(vol20_prev > 0, V / vol20_prev, np.nan)
        vol_5_20 = np.where(vol20_prev > 0, vol5 / vol20_prev, np.nan)
        log_to20 = np.log1p(np.maximum(to20_med, 0.0))
        amihud = np.where(TO > 0, np.abs(roc_1) / (TO / 1e8), np.nan)
        amihud_illiq = pd.DataFrame(amihud).rolling(10, min_periods=5).mean().to_numpy()
        corr_cv10 = df_C.rolling(10, min_periods=6).corr(df_V).to_numpy()

    # Investor flow PIT matrix (NaN for non-covered symbols; LightGBM handles NaN natively)
    f_mat = np.full((T, N), np.nan, dtype=np.float64)
    i_mat = np.full((T, N), np.nan, dtype=np.float64)
    if not inv_df.empty:
        sub_inv = inv_df[inv_df["day"].isin(day_idx) & inv_df["symbol"].isin(sym_idx)]
        if not sub_inv.empty:
            f_di = sub_inv["day"].map(day_idx).to_numpy(dtype=np.int32)
            f_si = sub_inv["symbol"].map(sym_idx).to_numpy(dtype=np.int32)
            f_mat[f_di, f_si] = sub_inv["foreign_net_krw"].to_numpy(dtype=np.float64)
            i_mat[f_di, f_si] = sub_inv["inst_net_krw"].to_numpy(dtype=np.float64)
    f_5 = pd.DataFrame(f_mat).rolling(5, min_periods=1).sum().to_numpy()
    f_20 = pd.DataFrame(f_mat).rolling(20, min_periods=3).sum().to_numpy()
    i_5 = pd.DataFrame(i_mat).rolling(5, min_periods=1).sum().to_numpy()
    i_20 = pd.DataFrame(i_mat).rolling(20, min_periods=3).sum().to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        foreign_5d_to = np.where(to20_avg > 0, f_5 / to20_avg, np.nan)
        foreign_20d_to = np.where(to20_avg > 0, f_20 / to20_avg, np.nan)
        inst_5d_to = np.where(to20_avg > 0, i_5 / to20_avg, np.nan)
        inst_20d_to = np.where(to20_avg > 0, i_20 / to20_avg, np.nan)

    # OpenDART PIT fundamental matrices (forward-filled strictly from rcept_dt onward)
    rev_yoy_m = np.full((T, N), np.nan, dtype=np.float64)
    opm_m = np.full((T, N), np.nan, dtype=np.float64)
    debt_m = np.full((T, N), np.nan, dtype=np.float64)
    eq_m = np.full((T, N), np.nan, dtype=np.float64)
    if not fin_df.empty:
        # Prefer CFS over OFS per (symbol, bsns_year, reprt_code)
        fin_df = fin_df[fin_df["symbol"].isin(sym_idx)].copy()
        fin_df["is_cfs"] = (fin_df["fs_div"] == "CFS").astype(np.int8)
        fin_df = fin_df.sort_values(["symbol", "bsns_year", "reprt_code", "is_cfs", "day"])
        fin_df = fin_df.drop_duplicates(["symbol", "bsns_year", "reprt_code"], keep="last")
        # Compute simple YoY revenue map
        rev_lookup = {
            (r.symbol, int(r.bsns_year), r.reprt_code): float(r.revenue)
            for r in fin_df.itertuples()
            if r.revenue is not None and r.revenue > 0
        }
        day_arr = np.asarray(days)
        for r in fin_df.itertuples():
            pos = int(np.searchsorted(day_arr, str(r.day), side="left"))
            if pos >= T:
                continue
            s_i = sym_idx[r.symbol]
            if r.revenue is not None and r.revenue > 0:
                prior = rev_lookup.get((r.symbol, int(r.bsns_year) - 1, r.reprt_code))
                if prior and prior > 0:
                    rev_yoy_m[pos, s_i] = (float(r.revenue) / prior - 1.0) * 100.0
                if r.operating_profit is not None:
                    opm_m[pos, s_i] = (float(r.operating_profit) / float(r.revenue)) * 100.0
            if r.total_equity is not None and r.total_equity > 0:
                eq_m[pos, s_i] = float(r.total_equity)
                if r.total_liabilities is not None:
                    debt_m[pos, s_i] = (float(r.total_liabilities) / float(r.total_equity)) * 100.0

    rev_yoy_pct = pd.DataFrame(rev_yoy_m).ffill().to_numpy()
    op_margin_pct = pd.DataFrame(opm_m).ffill().to_numpy()
    debt_ratio_pct = pd.DataFrame(debt_m).ffill().to_numpy()
    eq_ffill = pd.DataFrame(eq_m).ffill().to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        pbr_raw = np.where((eq_ffill > 0) & (MC > 0), MC / eq_ffill, np.nan)
        pbr_log = np.where(pbr_raw > 0, np.log(np.clip(pbr_raw, 0.05, 100.0)), np.nan)

    liquid = np.isfinite(to20_med) & (to20_med >= MIN_LIQUIDITY_TO) & np.isfinite(C) & (C >= MIN_PRICE_KRW)

    feat_stack = np.stack([
        roc_1, roc_3, roc_5, roc_10, roc_20, roc_60,
        close_sma5_r, close_sma20_r, close_sma60_r, sma5_20_r,
        vol_std5, vol_std20, rsv_20, close_hi250_r,
        gap_open_prevc, intraday_body, close_pos,
        rel_vol_20, vol_5_20, log_to20,
        amihud_illiq, corr_cv10,
        rev_yoy_pct, op_margin_pct, debt_ratio_pct, pbr_log,
        foreign_5d_to, foreign_20d_to, inst_5d_to, inst_20d_to,
    ], axis=-1).astype(np.float32)

    # 5-day forward net return (next-open t+1 -> close t+6 minus 0.23% cost)
    fwd_5d = np.full((T, N), np.nan, dtype=np.float32)
    for t in range(T - 7):
        with np.errstate(divide="ignore", invalid="ignore"):
            r5 = (C[t + 6] / O[t + 1] - 1.0) * 100.0 - ROUND_TRIP_COST_PCT
        fwd_5d[t] = r5.astype(np.float32)

    return {
        "days": days,
        "symbols": symbols,
        "T": T,
        "N": N,
        "X": feat_stack,
        "liquid": liquid,
        "fwd_5d": fwd_5d,
        "inv_flow_nonzero": int(np.sum(np.isfinite(f_mat))),
    }


def _cross_sectional_rank_records(
    day_str: str,
    symbols: list[str],
    sym_indices,
    preds,
    *,
    model_version: str = MODEL_VERSION,
) -> list[dict[str, Any]]:
    import numpy as np  # noqa: PLC0415

    n = len(preds)
    if n == 0:
        return []
    order = np.argsort(preds)  # ascending; highest score gets rank n-1
    ranks = np.empty(n, dtype=np.float64)
    ranks[order] = np.arange(n, dtype=np.float64)
    pcts = (ranks / max(1, n - 1)) * 100.0 if n > 1 else np.array([50.0])
    out: list[dict[str, Any]] = []
    for k in range(n):
        si = int(sym_indices[k])
        pct = round(float(pcts[k]), 2)
        decile = max(1, min(10, int(pct // 10.0) + 1))
        out.append({
            "day": day_str,
            "symbol": symbols[si],
            "score": round(float(preds[k]), 6),
            "percentile": pct,
            "decile": decile,
            "overheated_warn": 1 if pct <= 20.0 else 0,
            "model_version": model_version,
        })
    return out


def _write_daily_json(day_str: str, records: list[dict[str, Any]], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = out_dir / f"{day_str}.json"
    by_sym = {r["symbol"]: r for r in records}
    payload = {
        "day": day_str,
        "model_version": MODEL_VERSION,
        "count": len(records),
        "scores": by_sym,
        "generated_at_kst": _now_kst(),
        "order_authorized": False,
    }
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)
    return target


def train_and_score(
    db_path: Path = DEFAULT_DB_PATH,
    model_path: Path = DEFAULT_MODEL_PATH,
    meta_path: Path = DEFAULT_META_PATH,
    daily_dir: Path = DEFAULT_DAILY_ML_DIR,
) -> dict[str, Any]:
    import lightgbm as lgb  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    # Verify Qlib package availability for feature-spec parity metadata
    qlib_ver = "missing"
    try:
        import qlib  # noqa: PLC0415
        qlib_ver = str(getattr(qlib, "__version__", "installed"))
    except Exception:
        pass

    print(f"[ml] loading matrices (LightGBM {lgb.__version__}, Qlib {qlib_ver})...", flush=True)
    data = _load_matrices_and_features(db_path)
    days, symbols, X, liquid, fwd = data["days"], data["symbols"], data["X"], data["liquid"], data["fwd_5d"]
    T = data["T"]
    is_end_idx = max(i for i, d in enumerate(days) if d <= IS_END_DATE)
    oos_start_idx = min(T - 1, is_end_idx + EMBARGO_BARS + 1)

    # Build day-grouped training dataset for LGBMRanker (5 relevance bins 0..4 per day)
    # Sample every 3rd trading day in IS for speed and de-correlated 5d labels
    X_list, y_list, g_list = [], [], []
    for t in range(65, is_end_idx + 1, 3):
        m = liquid[t] & np.isfinite(fwd[t])
        cnt = int(np.sum(m))
        if cnt < 40:
            continue
        Xt = X[t, m]
        yt_raw = fwd[t, m]
        order = np.argsort(yt_raw)
        ranks = np.empty(cnt, dtype=np.int32)
        ranks[order] = np.arange(cnt, dtype=np.int32)
        bins = np.clip((ranks * 5) // cnt, 0, 4).astype(np.int32)
        X_list.append(Xt)
        y_list.append(bins)
        g_list.append(cnt)

    X_train = np.concatenate(X_list, axis=0)
    y_train = np.concatenate(y_list, axis=0)
    print(f"[ml] training LGBMRanker on {len(X_train):,} samples ({len(g_list)} IS days, flow_pts={data['inv_flow_nonzero']:,})...", flush=True)

    ranker = lgb.LGBMRanker(
        objective="lambdarank",
        n_estimators=220,
        learning_rate=0.04,
        num_leaves=31,
        min_child_samples=80,
        subsample=0.8,
        subsample_freq=1,
        colsample_bytree=0.8,
        random_state=42,
        n_jobs=4,
        verbose=-1,
    )
    ranker.fit(X_train, y_train, group=g_list)

    model_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    ranker.booster_.save_model(str(model_path))

    # Score every OOS day AND the latest day (even where fwd_5d is NaN!)
    rank_ics: list[float] = []
    top_rets: list[float] = []
    bot_rets: list[float] = []
    db_rows: list[tuple] = []
    latest_records: list[dict[str, Any]] = []

    for t in range(oos_start_idx, T):
        m = liquid[t]
        idx_s = np.where(m)[0]
        if len(idx_s) < 20:
            continue
        preds = ranker.predict(X[t, idx_s])
        recs = _cross_sectional_rank_records(days[t], symbols, idx_s, preds)
        for r in recs:
            db_rows.append((
                r["day"], r["symbol"], r["score"], r["percentile"],
                r["decile"], r["overheated_warn"], r["model_version"],
            ))
        if t == T - 1:
            latest_records = recs
            _write_daily_json(days[t], recs, daily_dir)
        # Evaluate OOS RankIC where forward 5d outcome exists
        f_ok = np.isfinite(fwd[t, idx_s])
        if int(np.sum(f_ok)) >= 30:
            p_v = preds[f_ok]
            y_v = fwd[t, idx_s][f_ok]
            # Spearman RankIC via numpy argsort ranks
            pr = np.argsort(np.argsort(p_v)).astype(np.float64)
            yr = np.argsort(np.argsort(y_v)).astype(np.float64)
            if np.std(pr) > 0 and np.std(yr) > 0:
                rank_ics.append(float(np.corrcoef(pr, yr)[0, 1]))
            k = max(1, len(p_v) // 10)
            ord_p = np.argsort(p_v)
            bot_rets.append(float(np.mean(y_v[ord_p[:k]])))
            top_rets.append(float(np.mean(y_v[ord_p[-k:]])))

    ic_mean = float(np.mean(rank_ics)) if rank_ics else 0.0
    ic_std = float(np.std(rank_ics)) if rank_ics else 1.0
    icir = (ic_mean / ic_std) if ic_std > 1e-12 else 0.0
    top_mean = float(np.mean(top_rets)) if top_rets else 0.0
    bot_mean = float(np.mean(bot_rets)) if bot_rets else 0.0

    # Top feature importances
    imps = ranker.booster_.feature_importance(importance_type="gain")
    top_feats = sorted(
        [{"feature": FEATURE_NAMES[i], "gain": round(float(imps[i]), 2)} for i in range(len(FEATURE_NAMES))],
        key=lambda x: -x["gain"],
    )[:10]

    # Persist scores in pit.sqlite3
    wconn = sqlite3.connect(str(db_path.resolve()), timeout=30.0)
    try:
        _ensure_scores_table(wconn)
        wconn.execute("DELETE FROM ml_rank_scores WHERE model_version = ?", (MODEL_VERSION,))
        wconn.executemany(
            """INSERT OR REPLACE INTO ml_rank_scores
               (day, symbol, score, percentile, decile, overheated_warn, model_version)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            db_rows,
        )
        wconn.commit()
    finally:
        wconn.close()

    meta = {
        "model_version": MODEL_VERSION,
        "backend": f"lightgbm.LGBMRanker {lgb.__version__} (zero-sudo bundled libgomp)",
        "qlib_version": qlib_ver,
        "feature_count": len(FEATURE_NAMES),
        "investor_flow_points_used": data["inv_flow_nonzero"],
        "train_samples": int(len(X_train)),
        "train_days": int(len(g_list)),
        "oos_days_evaluated": int(len(rank_ics)),
        "oos_rows_stored": int(len(db_rows)),
        "latest_scored_day": days[T - 1],
        "latest_scored_symbols": len(latest_records),
        "oos_rank_ic_mean": round(ic_mean, 4),
        "oos_rank_icir": round(icir, 4),
        "top_decile_5d_net_pct": round(top_mean, 3),
        "bottom_decile_5d_net_pct": round(bot_mean, 3),
        "long_short_spread_pct": round(top_mean - bot_mean, 3),
        "top_features": top_feats,
        "generated_at_kst": _now_kst(),
        "order_authorized": False,
    }
    meta_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[ml] DONE IC={ic_mean:+.4f} ICIR={icir:+.4f} L/S={top_mean-bot_mean:+.3f}% stored={len(db_rows):,}", flush=True)
    return meta


def score_day(
    target_day: str,
    *,
    db_path: Path = DEFAULT_DB_PATH,
    model_path: Path = DEFAULT_MODEL_PATH,
    daily_dir: Path = DEFAULT_DAILY_ML_DIR,
) -> dict[str, Any]:
    import lightgbm as lgb  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    if not model_path.is_file():
        return {"status": "model_missing", "day": target_day, "order_authorized": False}
    # Load last ~400 calendar days to compute 250-bar hi250 & fundamentals cleanly
    start_dt = f"{int(target_day[:4]) - 2}-01-01"
    data = _load_matrices_and_features(db_path, start_day=start_dt, end_day=target_day)
    if data["T"] == 0:
        return {"status": "no_bars", "day": target_day, "order_authorized": False}
    t = data["T"] - 1
    eff_day = data["days"][t]
    idx_s = np.where(data["liquid"][t])[0]
    if len(idx_s) == 0:
        return {"status": "no_liquid_symbols", "day": eff_day, "order_authorized": False}
    booster = lgb.Booster(model_file=str(model_path))
    preds = booster.predict(data["X"][t, idx_s])
    recs = _cross_sectional_rank_records(eff_day, data["symbols"], idx_s, preds)
    out_file = _write_daily_json(eff_day, recs, daily_dir)
    return {
        "status": "ok",
        "day": eff_day,
        "count": len(recs),
        "path": str(out_file),
        "order_authorized": False,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train-and-score", action="store_true")
    parser.add_argument("--score-day", default="")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument("--meta", type=Path, default=DEFAULT_META_PATH)
    parser.add_argument("--daily-dir", type=Path, default=DEFAULT_DAILY_ML_DIR)
    args = parser.parse_args(argv)
    if args.train_and_score:
        res = train_and_score(args.db, args.model, args.meta, args.daily_dir)
    elif args.score_day:
        res = score_day(args.score_day, db_path=args.db, model_path=args.model, daily_dir=args.daily_dir)
    else:
        parser.error("specify --train-and-score or --score-day YYYY-MM-DD")
        return 2
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
