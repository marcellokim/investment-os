"""Strict anti-overfitting Walk-Forward Purged/Embargoed ML Model Benchmark.

Compares 6 candidates head-to-head on 5-year KRX PIT data across 4 expanding
annual OOS folds (`2023`, `2024`, `2025`, `2026`) with explicit Purge (6 bars)
+ Embargo (15 bars) = 21-trading-day gap and ZERO hyperparameter tuning:
  - `Ridge` (per-day cross-sectional rank-scaled `[0, 1]`, `alpha=100.0`)
  - `LGBMRanker` (v2.4 baseline, `lambdarank`, 5 relevance bins)
  - `LGBMRegressor` (`huber`, cross-sectional rank target `[-1, 1]`)
  - `CatBoostRegressor` (`RMSE`, depth 5, `l2_leaf_reg=10.0`, native NaNs)
  - `Ens_Clean3` (fixed equal-weight 1/3 percentile average: Ridge + LGBMR + CatBoost)
  - `Ens_All4` (fixed equal-weight 1/4 percentile average: all 4 base models)

Two isolated tracks:
  - `clean_26_pit`: 22 OHLCV + 4 OpenDART PIT (ZERO investor flow, survivorship-free)
  - `with_flow_30`: +4 Top-300 investor flow (explicit survivorship caveat)

Pure research only: NEVER modifies `.local/models/lgbm_ranker_v24.txt`,
`pit.sqlite3` `ml_rank_scores`, `runtime/`, or `docs/02_INVESTMENT_PLAYBOOK.md`.
Never authorizes orders (`order_authorized: False`).
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo

from lab.scenarios import oos_ablation_5y as ab
from lab.scenarios import qlib_ml_ranker as qml

SEOUL = ZoneInfo("Asia/Seoul")
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = qml.DEFAULT_DB_PATH
DEFAULT_REPORT = REPO_ROOT / "lab" / "scenarios" / "ml-anti-overfit-benchmark.md"
DEFAULT_JSON = REPO_ROOT / ".local" / "models" / "ml_benchmark_v24.json"

PURGE_BARS = 6
EMBARGO_BARS = 15
TOTAL_GAP_BARS = PURGE_BARS + EMBARGO_BARS  # 21 trading days
TEST_YEARS: tuple[int, ...] = (2023, 2024, 2025, 2026)
MODEL_NAMES: tuple[str, ...] = (
    "Ridge",
    "LGBMRanker",
    "LGBMRegressor",
    "CatBoostRegressor",
    "Ens_Clean3",
    "Ens_All4",
)
BASE_MODELS: tuple[str, ...] = ("Ridge", "LGBMRanker", "LGBMRegressor", "CatBoostRegressor")


def _now_kst() -> str:
    return datetime.now(SEOUL).isoformat()


def build_expanding_folds(
    days: list[str],
    *,
    test_years: tuple[int, ...] = TEST_YEARS,
    min_train_idx: int = 65,
    total_gap: int = TOTAL_GAP_BARS,
    train_step: int = 3,
) -> list[dict[str, Any]]:
    """Build expanding walk-forward folds enforcing strict purge + embargo gap."""
    folds: list[dict[str, Any]] = []
    for yr in test_years:
        prefix = f"{yr}-"
        test_idxs = [i for i, d in enumerate(days) if d.startswith(prefix)]
        if not test_idxs:
            continue
        test_start = test_idxs[0]
        test_end = test_idxs[-1]
        train_end = test_start - total_gap
        if train_end < min_train_idx:
            continue
        train_idxs = list(range(min_train_idx, train_end + 1, train_step))
        if not train_idxs:
            continue
        gap = test_start - train_idxs[-1]
        assert gap >= total_gap, f"leakage detected in fold {yr}: gap={gap} < {total_gap}"
        folds.append({
            "year": yr,
            "train_idxs": train_idxs,
            "test_start": test_start,
            "test_end": test_end,
            "test_idxs": test_idxs,
            "gap_bars": gap,
            "train_start_day": days[train_idxs[0]],
            "train_end_day": days[train_idxs[-1]],
            "test_start_day": days[test_start],
            "test_end_day": days[test_end],
        })
    return folds


def newey_west_tstat(series: list[float] | Any, max_lag: int = 5) -> float:
    """Bartlett-kernel HAC (Newey-West) t-stat correcting overlapping-label autocorrelation."""
    vals = [float(x) for x in series if math.isfinite(float(x))]
    n = len(vals)
    if n < 5:
        return 0.0
    mean = sum(vals) / n
    centered = [x - mean for x in vals]
    gamma0 = sum(c * c for c in centered) / n
    if gamma0 <= 1e-18:
        return 0.0
    var_hat = gamma0
    lag_cap = min(max_lag, n - 1)
    for lag in range(1, lag_cap + 1):
        weight = 1.0 - lag / (lag_cap + 1.0)
        cov = sum(centered[t] * centered[t - lag] for t in range(lag, n)) / n
        var_hat += 2.0 * weight * cov
    if var_hat <= 1e-18:
        # Fallback to gamma0 only if finite-sample Bartlett sum went non-positive
        var_hat = gamma0
    se = math.sqrt(var_hat / n)
    return float(mean / se) if se > 1e-18 else 0.0


def bonferroni_pvalue(t_stat: float, n_trials: int = 6) -> float:
    """Two-sided normal p-value multiplied by n_trials (capped at 1.0)."""
    p_raw = math.erfc(abs(float(t_stat)) / math.sqrt(2.0))
    return min(1.0, max(0.0, p_raw * max(1, int(n_trials))))


def _rank_pct_01(vals):
    """Cross-sectional rank percentile in [0, 1] for a 1D array (ascending)."""
    import numpy as np  # noqa: PLC0415

    arr = np.asarray(vals, dtype=np.float64)
    n = len(arr)
    if n <= 1:
        return np.full(n, 0.5, dtype=np.float64)
    order = np.argsort(arr, kind="mergesort")
    ranks = np.empty(n, dtype=np.float64)
    ranks[order] = np.arange(n, dtype=np.float64) / float(n - 1)
    return ranks


def _cs_rank_scale_features_day(X_day):
    """Strictly per-day cross-sectional rank scaling [0, 1] with NaN -> 0.5 (zero lookahead)."""
    import numpy as np  # noqa: PLC0415

    out = np.full(X_day.shape, 0.5, dtype=np.float32)
    n_cols = X_day.shape[1]
    for j in range(n_cols):
        col = X_day[:, j]
        fin = np.isfinite(col)
        cnt = int(np.sum(fin))
        if cnt > 1:
            out[fin, j] = _rank_pct_01(col[fin]).astype(np.float32)
    return out


def _spearman_ic(preds, targets) -> float:
    import numpy as np  # noqa: PLC0415

    if len(preds) < 10:
        return float("nan")
    pr = _rank_pct_01(preds)
    yr = _rank_pct_01(targets)
    if np.std(pr) <= 1e-12 or np.std(yr) <= 1e-12:
        return float("nan")
    return float(np.corrcoef(pr, yr)[0, 1])


def _day_eval(preds, raw_fwd) -> tuple[float, float, float]:
    """Return (spearman_ic, top_decile_net_pct, bottom_decile_net_pct)."""
    import numpy as np  # noqa: PLC0415

    ic = _spearman_ic(preds, raw_fwd)
    k = max(1, len(preds) // 10)
    ord_p = np.argsort(preds, kind="mergesort")
    bot = float(np.mean(raw_fwd[ord_p[:k]]))
    top = float(np.mean(raw_fwd[ord_p[-k:]]))
    return ic, top, bot


def _summarize_stats(ics: list[float], tops: list[float], bots: list[float], n_trials: int = 6) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    clean_ics = [x for x in ics if math.isfinite(x)]
    n = len(clean_ics)
    if n == 0:
        return {
            "days": 0, "rank_ic": 0.0, "rank_icir": 0.0, "nw_tstat": 0.0,
            "bonf_p": 1.0, "top10_pct": 0.0, "bot10_pct": 0.0, "ls_pct": 0.0,
        }
    ic_mean = float(np.mean(clean_ics))
    ic_std = float(np.std(clean_ics))
    icir = (ic_mean / ic_std) if ic_std > 1e-12 else 0.0
    nw_t = newey_west_tstat(clean_ics, max_lag=5)
    bonf = bonferroni_pvalue(nw_t, n_trials=n_trials)
    top_m = float(np.mean(tops)) if tops else 0.0
    bot_m = float(np.mean(bots)) if bots else 0.0
    return {
        "days": n,
        "rank_ic": round(ic_mean, 4),
        "rank_icir": round(icir, 4),
        "nw_tstat": round(nw_t, 2),
        "bonf_p": round(bonf, 6),
        "top10_pct": round(top_m, 4),
        "bot10_pct": round(bot_m, 4),
        "ls_pct": round(top_m - bot_m, 4),
    }


def _run_track(
    track_name: str,
    n_feats: int,
    data: dict[str, Any],
    folds: list[dict[str, Any]],
) -> dict[str, Any]:
    import lightgbm as lgb  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    from catboost import CatBoostRegressor  # noqa: PLC0415
    from sklearn.linear_model import Ridge  # noqa: PLC0415

    days = data["days"]
    X_all = data["X"][:, :, :n_feats]
    liquid = data["liquid"]
    fwd = data["fwd_5d"]
    T, N = data["T"], data["N"]

    pooled_oos_ics: dict[str, list[float]] = {m: [] for m in MODEL_NAMES}
    pooled_oos_tops: dict[str, list[float]] = {m: [] for m in MODEL_NAMES}
    pooled_oos_bots: dict[str, list[float]] = {m: [] for m in MODEL_NAMES}
    pooled_is_ics: dict[str, list[float]] = {m: [] for m in MODEL_NAMES}
    per_year: dict[str, dict[str, Any]] = {}
    top10_masks: dict[str, Any] = {m: np.zeros((T, N), dtype=bool) for m in MODEL_NAMES}

    for fold in folds:
        yr = str(fold["year"])
        print(f"[bench:{track_name}] fold {yr} (train {fold['train_start_day']}..{fold['train_end_day']}, gap={fold['gap_bars']}d)...", flush=True)

        # Build training set (strictly causal per-day rank-scaled copy for Ridge)
        X_raw_l, X_scl_l, y_bin_l, y_reg_l, y_raw_l, g_l = [], [], [], [], [], []
        for t in fold["train_idxs"]:
            m = liquid[t] & np.isfinite(fwd[t])
            cnt = int(np.sum(m))
            if cnt < 40:
                continue
            Xt_raw = X_all[t, m]
            Xt_scl = _cs_rank_scale_features_day(Xt_raw)
            yt_raw = fwd[t, m].astype(np.float64)
            pct01 = _rank_pct_01(yt_raw)
            y_bin = np.clip((pct01 * 5.0).astype(np.int32), 0, 4)
            # Avoid exact 1.0 landing in bin 5
            order = np.argsort(yt_raw, kind="mergesort")
            rk = np.empty(cnt, dtype=np.int32)
            rk[order] = np.arange(cnt, dtype=np.int32)
            y_bin = np.clip((rk * 5) // cnt, 0, 4).astype(np.int32)
            y_reg = (pct01 * 2.0 - 1.0).astype(np.float32)

            X_raw_l.append(Xt_raw)
            X_scl_l.append(Xt_scl)
            y_bin_l.append(y_bin)
            y_reg_l.append(y_reg)
            y_raw_l.append(yt_raw)
            g_l.append(cnt)

        if not X_raw_l:
            continue
        X_tr_raw = np.concatenate(X_raw_l, axis=0)
        X_tr_scl = np.concatenate(X_scl_l, axis=0)
        y_tr_bin = np.concatenate(y_bin_l, axis=0)
        y_tr_reg = np.concatenate(y_reg_l, axis=0)

        # Fit 4 base models with fixed conservative hyperparameters (NO test-fold tuning)
        m_ridge = Ridge(alpha=100.0)
        m_ridge.fit(X_tr_scl, y_tr_reg)

        m_ranker = lgb.LGBMRanker(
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
        m_ranker.fit(X_tr_raw, y_tr_bin, group=g_l)

        m_lgbr = lgb.LGBMRegressor(
            objective="huber",
            n_estimators=200,
            learning_rate=0.03,
            num_leaves=15,
            min_child_samples=120,
            reg_lambda=10.0,
            subsample=0.8,
            subsample_freq=1,
            colsample_bytree=0.8,
            random_state=42,
            n_jobs=4,
            verbose=-1,
        )
        m_lgbr.fit(X_tr_raw, y_tr_reg)

        m_cat = CatBoostRegressor(
            loss_function="RMSE",
            iterations=300,
            learning_rate=0.04,
            depth=5,
            l2_leaf_reg=10.0,
            random_seed=42,
            thread_count=4,
            verbose=False,
        )
        m_cat.fit(X_tr_raw, y_tr_reg)

        # Evaluate IS RankIC (memorization / overfitting diagnostic)
        for Xt_raw, Xt_scl, yt_raw in zip(X_raw_l, X_scl_l, y_raw_l):
            p_base = {
                "Ridge": m_ridge.predict(Xt_scl),
                "LGBMRanker": m_ranker.predict(Xt_raw),
                "LGBMRegressor": m_lgbr.predict(Xt_raw),
                "CatBoostRegressor": m_cat.predict(Xt_raw),
            }
            pcts = {k: _rank_pct_01(v) for k, v in p_base.items()}
            p_base["Ens_Clean3"] = (pcts["Ridge"] + pcts["LGBMRegressor"] + pcts["CatBoostRegressor"]) / 3.0
            p_base["Ens_All4"] = (pcts["Ridge"] + pcts["LGBMRanker"] + pcts["LGBMRegressor"] + pcts["CatBoostRegressor"]) / 4.0
            for name in MODEL_NAMES:
                ic = _spearman_ic(p_base[name], yt_raw)
                if math.isfinite(ic):
                    pooled_is_ics[name].append(ic)

        # Evaluate OOS daily predictions across the entire test year
        yr_ics: dict[str, list[float]] = {m: [] for m in MODEL_NAMES}
        yr_tops: dict[str, list[float]] = {m: [] for m in MODEL_NAMES}
        yr_bots: dict[str, list[float]] = {m: [] for m in MODEL_NAMES}

        for t in fold["test_idxs"]:
            idx_s = np.where(liquid[t] & np.isfinite(fwd[t]))[0]
            if len(idx_s) < 30:
                continue
            Xt_raw = X_all[t, idx_s]
            Xt_scl = _cs_rank_scale_features_day(Xt_raw)
            yt_raw = fwd[t, idx_s].astype(np.float64)

            p_base = {
                "Ridge": m_ridge.predict(Xt_scl),
                "LGBMRanker": m_ranker.predict(Xt_raw),
                "LGBMRegressor": m_lgbr.predict(Xt_raw),
                "CatBoostRegressor": m_cat.predict(Xt_raw),
            }
            pcts = {k: _rank_pct_01(v) for k, v in p_base.items()}
            p_base["Ens_Clean3"] = (pcts["Ridge"] + pcts["LGBMRegressor"] + pcts["CatBoostRegressor"]) / 3.0
            p_base["Ens_All4"] = (pcts["Ridge"] + pcts["LGBMRanker"] + pcts["LGBMRegressor"] + pcts["CatBoostRegressor"]) / 4.0

            k_top = max(1, len(idx_s) // 10)
            for name in MODEL_NAMES:
                pred = p_base[name]
                ic, top, bot = _day_eval(pred, yt_raw)
                if math.isfinite(ic):
                    yr_ics[name].append(ic)
                    pooled_oos_ics[name].append(ic)
                yr_tops[name].append(top)
                yr_bots[name].append(bot)
                pooled_oos_tops[name].append(top)
                pooled_oos_bots[name].append(bot)
                ord_p = np.argsort(pred, kind="mergesort")
                top10_masks[name][t, idx_s[ord_p[-k_top:]]] = True

        per_year[yr] = {
            name: _summarize_stats(yr_ics[name], yr_tops[name], yr_bots[name], n_trials=len(MODEL_NAMES))
            for name in MODEL_NAMES
        }

    pooled: dict[str, dict[str, Any]] = {}
    for name in MODEL_NAMES:
        st = _summarize_stats(pooled_oos_ics[name], pooled_oos_tops[name], pooled_oos_bots[name], n_trials=len(MODEL_NAMES))
        is_ic = float(np.mean(pooled_is_ics[name])) if pooled_is_ics[name] else 0.0
        oos_ic = float(st["rank_ic"])
        decay = (oos_ic / is_ic) if is_ic > 1e-6 else 0.0
        pos_folds = sum(1 for yr in per_year if per_year[yr][name]["ls_pct"] > 0.0)
        worst_ls = min((per_year[yr][name]["ls_pct"] for yr in per_year), default=0.0)
        st["is_rank_ic"] = round(is_ic, 4)
        st["decay_oos_over_is"] = round(decay, 3)
        st["pos_folds"] = pos_folds
        st["total_folds"] = len(per_year)
        st["worst_fold_ls_pct"] = round(worst_ls, 4)
        pooled[name] = st

    return {"track": track_name, "n_feats": n_feats, "pooled": pooled, "per_year": per_year, "top10_masks": top10_masks}


def _regime_label(yr: int) -> str:
    tags = {
        2018: "무역전쟁",
        2020: "코로나",
        2022: "금리인상",
        2024: "하락장",
    }
    return tags.get(yr, "OOS")


def _render_report(
    res_clean: dict[str, Any],
    res_flow: dict[str, Any] | None,
    g06_clean: dict[str, dict[str, Any]],
    folds: list[dict[str, Any]],
    pkg_versions: dict[str, str],
    *,
    start_day: str = "2022-01-01",
    end_day: str = "2026-12-29",
) -> str:
    now_kst = _now_kst()
    span_yr = max(1, int(end_day[:4]) - int(start_day[:4]) + 1)
    # Check verdict on clean survivorship-free track
    base = res_clean["pooled"]["LGBMRanker"]
    better_clean = []
    for name in MODEL_NAMES:
        if name == "LGBMRanker":
            continue
        s = res_clean["pooled"][name]
        ls_2024 = res_clean["per_year"].get("2024", {}).get(name, {}).get("ls_pct", -999.0)
        base_2024 = res_clean["per_year"].get("2024", {}).get("LGBMRanker", {}).get("ls_pct", -999.0)
        need_pos = max(3, int(math.ceil(len(folds) * 0.75)))
        if (
            s["rank_ic"] > base["rank_ic"]
            and s["nw_tstat"] > base["nw_tstat"]
            and s["decay_oos_over_is"] >= base["decay_oos_over_is"]
            and s["pos_folds"] >= need_pos
            and ls_2024 >= base_2024
        ):
            better_clean.append(name)

    fold_hdr_list = ", ".join(
        f"`{f['year']}`{' ' + _regime_label(f['year']) if f['year'] in (2018, 2020, 2022, 2024) else ''}"
        for f in folds
    )
    lines = [
        f"# KRX {span_yr}년 PIT 과적합 방지 Walk-Forward ML 모델 벤치마크 보고서",
        "",
        f"- 생성 시각 (KST): `{now_kst}`",
        f"- 데이터 범위: **`{start_day} ~ {end_day}`** ({span_yr}년, 생존편향 제거 전종목 PIT)",
        f"- 패키지: `LightGBM {pkg_versions['lightgbm']}` · `CatBoost {pkg_versions['catboost']}` · `scikit-learn {pkg_versions['sklearn']}` · `Qlib {pkg_versions['qlib']}`",
        f"- 검증 설계: **Expanding Walk-Forward {len(folds)}개 연도 OOS 폴드** ({fold_hdr_list}), Purge `{PURGE_BARS}`봉 + Embargo `{EMBARGO_BARS}`봉 = **최소 `{TOTAL_GAP_BARS}`거래일 갭**, 테스트 폴드 하이퍼파라미터 튜닝 **0회**, 다중검정 Bonferroni(`N={len(MODEL_NAMES)}`) + Newey-West HAC(`lag=5`) 보정",
        "- **`order_authorized: False`** (순수 읽기 전용 연구 벤치마크 — 운영 모델 파일 미수정)",
        "",
        "## 0. 핵심 결론 (Executive Verdict)",
        "",
    ]
    if better_clean:
        lines.append(
            f"- 생존편향 없는 **Clean 26피처** 기준 `LGBMRanker`를 **RankIC · NW t-stat · IS→OOS 유지율 · 2024 하락장 · 다중 폴드** 모두에서 상회한 후보: **{', '.join(f'`{x}`' for x in better_clean)}**"
        )
    else:
        lines.append(
            "- 생존편향 없는 **Clean 26피처** 기준 모든 엄격 기준(RankIC, NW t-stat, IS→OOS 유지율, 2024 하락장 방어, 75% 이상 양수 폴드)을 동시에 상회한 단일 교체 후보 없음 → 보수적 유지 권장."
        )

    lines.extend([
        "",
        "## 1. Track A — `clean_26_pit` (생존편향 제거, 전종목 22 OHLCV + 4 OpenDART PIT)",
        "",
        "| 모델 | IS IC | OOS IC | 유지율(OOS/IS) | ICIR | NW t-stat | Bonf p | Top10% | Bot10% | L/S% | 양수 폴드 | 최악 폴드 L/S% | G06 최종자산 | G06 CAGR | G06 MDD |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for name in MODEL_NAMES:
        s = res_clean["pooled"][name]
        g = g06_clean[name]
        lines.append(
            f"| `{name}` | {s['is_rank_ic']:+.4f} | {s['rank_ic']:+.4f} | {s['decay_oos_over_is']:.3f} | "
            f"{s['rank_icir']:+.4f} | {s['nw_tstat']:+.2f} | {s['bonf_p']:.4g} | "
            f"{s['top10_pct']:+.3f}% | {s['bot10_pct']:+.3f}% | **{s['ls_pct']:+.3f}%** | "
            f"{s['pos_folds']}/{s['total_folds']} | {s['worst_fold_ls_pct']:+.3f}% | "
            f"{g['final_equity_krw']:,} | {g['cagr_pct']:+.2f}% | {g['max_drawdown_pct']:.2f}% |"
        )

    lines.extend(["", "### 연도별 Regime 안정성 (`clean_26_pit`, L/S 5일 순수익% / RankIC)", ""])
    yr_hdr = " | ".join(f"{f['year']} ({_regime_label(f['year'])})" for f in folds)
    lines.append(f"| 모델 | {yr_hdr} |")
    lines.append("| --- | " + " | ".join("---:" for _ in folds) + " |")
    for name in MODEL_NAMES:
        cells = []
        for f in folds:
            yr = str(f["year"])
            y = res_clean["per_year"].get(yr, {}).get(name)
            cells.append(f"{y['ls_pct']:+.3f}% ({y['rank_ic']:+.4f})" if y else "-")
        lines.append(f"| `{name}` | " + " | ".join(cells) + " |")

    if res_flow is not None:
        lines.extend([
            "",
            "## 2. Track B — `with_flow_30` (+Top-300 수급 4피처 · 생존편향 주의) vs Clean Delta",
            "",
            "> [!WARNING]",
            "> `investor_flow_pit`는 현재 상장 상위 300종목 기준(`2022–2026`)이므로 Track B 수치는 **생존편향 상한(optimistic upper bound)**일 수 있습니다. 실전 교체 판단은 반드시 Track A(`clean_26_pit`) 기준으로 하세요.",
            "",
            "| 모델 | Clean IC | +Flow IC | ΔIC | Clean L/S% | +Flow L/S% | ΔL/S% | +Flow NW t | +Flow 유지율 | +Flow 양수폴드 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for name in MODEL_NAMES:
            c = res_clean["pooled"][name]
            fl = res_flow["pooled"][name]
            lines.append(
                f"| `{name}` | {c['rank_ic']:+.4f} | {fl['rank_ic']:+.4f} | {fl['rank_ic']-c['rank_ic']:+.4f} | "
                f"{c['ls_pct']:+.3f}% | {fl['ls_pct']:+.3f}% | {fl['ls_pct']-c['ls_pct']:+.3f}% | "
                f"{fl['nw_tstat']:+.2f} | {fl['decay_oos_over_is']:.3f} | {fl['pos_folds']}/{fl['total_folds']} |"
            )

    lines.extend([
        "",
        "## 3. 폴드 구성 (Purge + Embargo 검증)",
        "",
        "| 연도 | 학습 기간 | 테스트 기간 | 최소 갭(거래일) |",
        "| ---: | --- | --- | ---: |",
    ])
    for f in folds:
        lines.append(
            f"| {f['year']} | `{f['train_start_day']} ~ {f['train_end_day']}` | `{f['test_start_day']} ~ {f['test_end_day']}` | `{f['gap_bars']}`일 (≥{TOTAL_GAP_BARS}) |"
        )

    lines.extend([
        "",
        "## 4. 기간·국면 커버리지 평가",
        "",
        "- **10년(`2017–2026`) 확장 시 포함 국면:** `2018` 미·중 무역전쟁 하락장 · `2020` 코로나 폭락/유동성 폭등 · `2022` 금리인상 하락장 · `2024` KRX 디커플링 하락장 · `2025–2026` 반등/상승장 (총 **3+ 완전 거시 사이클**).",
        "- **주의:** 수급 피처(`investor_flow_pit`)는 `2022–2026` 상위 300종목 한정이라 10년 깨끗한 생존편향 검증은 반드시 `--clean-only` (`clean_26_pit`) 기준으로 판단.",
        "",
    ])
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--start", default="2017-01-01")
    parser.add_argument("--years", default="", help="Comma-separated test years; default auto-detect after first year.")
    parser.add_argument("--clean-only", action="store_true", help="Run only survivorship-free clean_26_pit track.")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--json-out", type=Path, default=DEFAULT_JSON)
    args = parser.parse_args(argv)

    import gc  # noqa: PLC0415
    import catboost  # noqa: PLC0415
    import lightgbm  # noqa: PLC0415
    import sklearn  # noqa: PLC0415

    qlib_ver = "missing"
    try:
        import qlib  # noqa: PLC0415
        qlib_ver = str(getattr(qlib, "__version__", "installed"))
    except Exception:
        pass

    pkg_versions = {
        "lightgbm": lightgbm.__version__,
        "catboost": catboost.__version__,
        "sklearn": sklearn.__version__,
        "qlib": qlib_ver,
    }
    print(f"[bench] loading PIT matrices start={args.start} ({pkg_versions})...", flush=True)
    data = qml._load_matrices_and_features(args.db, start_day=args.start)
    if args.years.strip():
        target_years = tuple(int(y.strip()) for y in args.years.split(",") if y.strip())
    else:
        all_yrs = sorted({int(d[:4]) for d in data["days"]})
        target_years = tuple(all_yrs[1:]) if len(all_yrs) > 1 else TEST_YEARS
    folds = build_expanding_folds(data["days"], test_years=target_years)
    print(f"[bench] days={data['days'][0]}..{data['days'][-1]} ({data['T']}d x {data['N']}s) folds={[f['year'] for f in folds]} gap>={TOTAL_GAP_BARS}d", flush=True)

    res_clean = _run_track("clean_26_pit", 26, data, folds)
    res_flow = None if args.clean_only else _run_track("with_flow_30", 30, data, folds)

    # Free large feature tensor before loading ab_data matrices (important on 10y RAM footprint)
    data_days = list(data["days"])
    data_syms = list(data["symbols"])
    del data["X"], data["liquid"], data["fwd_5d"]
    gc.collect()

    # G06 1R portfolio check on clean_26_pit across all OOS folds
    print(f"[bench] simulating G06 1R OOS portfolios ({folds[0]['year']}-{folds[-1]['year']}, clean_26_pit)...", flush=True)
    conn = sqlite3.connect(f"file:{args.db.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        ab_data = ab._build_matrices(conn)
    finally:
        conn.close()
    ret_pct, r_mult, init_risk_pct = ab._compute_hybrid_forward_outcomes(
        ab_data["O"], ab_data["H"], ab_data["L"], ab_data["C"]
    )
    import numpy as np  # noqa: PLC0415

    day_map = {d: i for i, d in enumerate(data_days)}
    sym_map = {s: i for i, s in enumerate(data_syms)}
    ab_t_idx = [day_map.get(d, -1) for d in ab_data["days"]]
    ab_s_idx = [sym_map.get(s, -1) for s in ab_data["symbols"]]
    oos_start_idx = folds[0]["test_start"]
    oos_start_day = data_days[oos_start_idx]
    ab_oos_start = next((i for i, d in enumerate(ab_data["days"]) if d >= oos_start_day), 0)

    g06_clean: dict[str, dict[str, Any]] = {}
    for name in MODEL_NAMES:
        src_mask = res_clean["top10_masks"][name]
        dst_mask = np.zeros((ab_data["T"], ab_data["N"]), dtype=bool)
        for ti, src_t in enumerate(ab_t_idx):
            if src_t < 0:
                continue
            row = src_mask[src_t]
            if not np.any(row):
                continue
            for si, src_s in enumerate(ab_s_idx):
                if src_s >= 0 and row[src_s]:
                    dst_mask[ti, si] = True
        g06_clean[name] = ab._simulate_g06_portfolio_oos(
            ab_data, dst_mask, ret_pct, r_mult, init_risk_pct,
            oos_start_idx=ab_oos_start, label=f"clean26:{name}",
        )

    md = _render_report(
        res_clean, res_flow, g06_clean, folds, pkg_versions,
        start_day=data_days[0], end_day=data_days[-1],
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(md, encoding="utf-8")

    payload = {
        "generated_at_kst": _now_kst(),
        "range": f"{data_days[0]}..{data_days[-1]}",
        "clean_only": bool(args.clean_only),
        "packages": pkg_versions,
        "purge_bars": PURGE_BARS,
        "embargo_bars": EMBARGO_BARS,
        "total_gap_bars": TOTAL_GAP_BARS,
        "folds": [{k: v for k, v in f.items() if k not in ("train_idxs", "test_idxs")} for f in folds],
        "clean_26_pit": {k: v for k, v in res_clean.items() if k != "top10_masks"},
        "with_flow_30": ({k: v for k, v in res_flow.items() if k != "top10_masks"} if res_flow is not None else None),
        "g06_clean_26": g06_clean,
        "order_authorized": False,
    }
    args.json_out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    args.json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[bench] DONE report={args.report} json={args.json_out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
