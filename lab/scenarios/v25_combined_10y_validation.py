"""10-year (`2018–2026`) combined crisis-survival validation for Investment OS v2.5.

Evaluates strictly out-of-sample Walk-Forward `lgbm_reg_v25` (`Bot 25%` veto) and
strictly causal `KS11` trend filters (`KS11 >= SMA60`, `KS11 >= SMA20`) combined with
`T32+weekly_mtf` and swing candidates over the 9-year OOS ML window (`2018-01-02..2026-12-29`).

Never authorizes orders (`order_authorized: False`).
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

SEOUL = ZoneInfo("Asia/Seoul")
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = REPO_ROOT / ".local" / "datasets" / "krx-pit-5y" / "pit.sqlite3"
DEFAULT_REPORT = REPO_ROOT / "lab" / "scenarios" / "krx-v25-10y-combined-report.md"
DEFAULT_JSON = REPO_ROOT / ".local" / "models" / "v25_combined_10y.json"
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
        "profit_factor": round(pf, 3),
        "expectancy_r": round(float(rm.mean()), 4),
    }


def _regime_tag(yr: int) -> str:
    return {2018: "무역전쟁", 2020: "코로나", 2022: "금리인상", 2024: "하락장"}.get(yr, "OOS")


def run_validation(
    db_path: Path = DEFAULT_DB,
    report_path: Path = DEFAULT_REPORT,
    json_out: Path = DEFAULT_JSON,
) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        data = ab._build_matrices(conn)
        days, symbols, T, N = data["days"], data["symbols"], data["T"], data["N"]
        day_idx = {d: i for i, d in enumerate(days)}
        sym_idx = {s: i for i, s in enumerate(symbols)}

        # Strictly OOS Walk-Forward lgbm_reg_v25 scores (2018..2026)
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

        # Strictly causal KS11 closes -> SMA20 / SMA60
        ks_rows = conn.execute(
            "SELECT day, close FROM index_ohlcv WHERE index_code = 'KS11' AND close > 0 ORDER BY day"
        ).fetchall()
    finally:
        conn.close()

    ks_map = {r["day"]: float(r["close"]) for r in ks_rows}
    ks_close = np.array([ks_map.get(d, np.nan) for d in days], dtype=np.float64)
    ks_s = pd.Series(ks_close).ffill()
    ks_sma20 = ks_s.rolling(20, min_periods=20).mean().to_numpy()
    ks_sma60 = ks_s.rolling(60, min_periods=60).mean().to_numpy()
    ks_above_20 = (np.isfinite(ks_sma20) & (ks_s.to_numpy() >= ks_sma20))[:, None]
    ks_above_60 = (np.isfinite(ks_sma60) & (ks_s.to_numpy() >= ks_sma60))[:, None]

    # Veto mask: block bottom 25% strictly where ML OOS score exists (fail-open if missing)
    ml_pass_bot25 = (~np.isfinite(ml_pct)) | (ml_pct > VETO_PCT)

    signals, filters, _feats = ab._compute_signals_and_features(data)
    ret_pct, r_mult, init_risk_pct = ab._compute_hybrid_forward_outcomes(
        data["O"], data["H"], data["L"], data["C"]
    )

    win_start = next(i for i, d in enumerate(days) if d >= "2018-01-01")
    is_end_idx = max(i for i, d in enumerate(days) if d <= IS_END_DATE)
    oos_start_idx = min(T - 1, is_end_idx + ab.EMBARGO_BARS + 1)
    win_end = T - ab.MAX_HOLD_BARS - 1

    combos = [
        ("T32+weekly_mtf", signals["T32"] & filters["weekly_mtf"]),
        ("T32+weekly_mtf+ml_veto_bot25", signals["T32"] & filters["weekly_mtf"] & ml_pass_bot25),
        ("T32+weekly_mtf+ks11_sma60", signals["T32"] & filters["weekly_mtf"] & ks_above_60),
        ("T32+weekly_mtf+ml_veto_bot25+ks11_sma60", signals["T32"] & filters["weekly_mtf"] & ml_pass_bot25 & ks_above_60),
        ("T32+weekly_mtf+ml_veto_bot25+ks11_sma20", signals["T32"] & filters["weekly_mtf"] & ml_pass_bot25 & ks_above_20),
        ("SWING_BOX_BOTTOM+mtf+ks11+ml_veto_bot25", signals["SWING_BOX_BOTTOM"] & filters["weekly_mtf"] & filters["ks11_regime"] & ml_pass_bot25),
        ("SWING_TREND_REVERSAL+mtf+ks11+ml_veto_bot25", signals["SWING_TREND_REVERSAL"] & filters["weekly_mtf"] & filters["ks11_regime"] & ml_pass_bot25),
    ]

    years = list(range(2018, 2027))
    results: list[dict[str, Any]] = []
    for name, mask in combos:
        all9 = _summarize(mask, ret_pct, r_mult, win_start, win_end)
        is_s = _summarize(mask, ret_pct, r_mult, win_start, is_end_idx + 1)
        oos_s = _summarize(mask, ret_pct, r_mult, oos_start_idx, win_end)
        g06_9y = ab._simulate_g06_portfolio_oos(
            data, mask, ret_pct, r_mult, init_risk_pct,
            oos_start_idx=win_start, label=f"9y:{name}",
        )
        g06_oos4y = ab._simulate_g06_portfolio_oos(
            data, mask, ret_pct, r_mult, init_risk_pct,
            oos_start_idx=oos_start_idx, label=f"oos4y:{name}",
        )
        gate = ab.evaluate_promotion_gate(is_s, oos_s)
        by_yr: dict[str, Any] = {}
        for yr in years:
            idxs = [i for i, d in enumerate(days) if d.startswith(f"{yr}-")]
            if idxs:
                ys, ye = idxs[0], min(idxs[-1] + 1, win_end)
                by_yr[str(yr)] = _summarize(mask, ret_pct, r_mult, ys, ye) if ye > ys else {"trades": 0, "avg_return_pct": 0.0, "expectancy_r": 0.0}
        pos_yrs = sum(1 for y in years if by_yr.get(str(y), {}).get("avg_return_pct", -1) > 0)
        results.append({
            "name": name,
            "all_9y": all9,
            "is_18_22": is_s,
            "oos_23_26": oos_s,
            "g06_9y": g06_9y,
            "g06_oos_4y": g06_oos4y,
            "gate": gate,
            "pos_years": pos_yrs,
            "total_years": len(years),
            "by_year": by_yr,
        })

    by_name = {r["name"]: r for r in results}
    base = by_name["T32+weekly_mtf"]["g06_9y"]
    sma60 = by_name["T32+weekly_mtf+ks11_sma60"]["g06_9y"]
    both = by_name["T32+weekly_mtf+ml_veto_bot25+ks11_sma60"]
    ks11_sma60_proven = (
        sma60["cagr_pct"] > base["cagr_pct"]
        and sma60["max_drawdown_pct"] < base["max_drawdown_pct"]
        and both["oos_23_26"]["trades"] >= 30
    )

    now_kst = datetime.now(SEOUL).isoformat()
    lines = [
        "# KRX 10년(`2018–2026`) v2.5 결합 위기 생존 검증 보고서",
        "",
        f"- 생성 시각 (KST): `{now_kst}`",
        f"- ML OOS 점수: `{MODEL_VERSION}` (9폴드 Expanding Walk-Forward, Purge+Embargo ≥21거래일, **누수 0**, `{len(ml_rows):,}`행)",
        f"- 평가 창: **`{days[win_start]} ~ {days[win_end - 1]}`** (9년: 2018 무역전쟁·2020 코로나·2022 금리인상·2024 하락장 포함)",
        f"- 분할: IS `2018–2022` → embargo `{ab.EMBARGO_BARS}`일 → OOS `2023–2026`",
        f"- `KS11 < SMA60` 하락장 게이트 실증 판정: **`{'PROVEN_PROMOTE' if ks11_sma60_proven else 'NOT_PROVEN_REPORT_ONLY'}`**",
        "- **`order_authorized: False`**",
        "",
        "## 1. 결합 전략 성과 요약 (9년 Walk-Forward OOS · G06 1R 포트폴리오)",
        "",
        "| 전략 | 9y 거래 | 9y 평균% | IS(18-22) 평균% | OOS(23-26) 거래 | OOS 평균% | ex-top2% | PF | 기대값(R) | 양수연도 | G06(9y) 최종자산 | CAGR | MDD | 게이트 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for r in results:
        a, i, o, g = r["all_9y"], r["is_18_22"], r["oos_23_26"], r["g06_9y"]
        lines.append(
            f"| `{r['name']}` | {a['trades']:,} | {a['avg_return_pct']:+.3f}% | {i['avg_return_pct']:+.3f}% | "
            f"{o['trades']:,} | {o['avg_return_pct']:+.3f}% | {o['ex_top2_return_pct']:+.3f}% | "
            f"{o['profit_factor']:.2f} | {o['expectancy_r']:+.3f}R | {r['pos_years']}/{r['total_years']} | "
            f"{g['final_equity_krw']:,} | {g['cagr_pct']:+.2f}% | {g['max_drawdown_pct']:.2f}% | `{r['gate']['authority']}` |"
        )

    lines.extend([
        "",
        "## 2. 연도별 위기 생존성 (`2018–2026`, 평균 순수익% / 거래수 / 기대값R)",
        "",
        "| 전략 | " + " | ".join(f"{yr} ({_regime_tag(yr)})" for yr in years) + " |",
        "| --- | " + " | ".join("---:" for _ in years) + " |",
    ])
    for r in results:
        cells = []
        for yr in years:
            y = r["by_year"].get(str(yr))
            cells.append(f"{y['avg_return_pct']:+.2f}% ({y['trades']:,}, {y['expectancy_r']:+.2f}R)" if y and y["trades"] > 0 else "0")
        lines.append(f"| `{r['name']}` | " + " | ".join(cells) + " |")

    lines.append("")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines), encoding="utf-8")

    payload = {
        "generated_at_kst": now_kst,
        "model_version": MODEL_VERSION,
        "veto_percentile": VETO_PCT,
        "ml_oos_rows_used": len(ml_rows),
        "window": f"{days[win_start]}..{days[win_end - 1]}",
        "ks11_sma60_proven": bool(ks11_sma60_proven),
        "results": results,
        "order_authorized": False,
    }
    json_out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "ok", "ks11_sma60_proven": bool(ks11_sma60_proven), "report": str(report_path)}, ensure_ascii=False))
    return payload


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--json-out", type=Path, default=DEFAULT_JSON)
    args = parser.parse_args(argv)
    run_validation(args.db, args.report, args.json_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
