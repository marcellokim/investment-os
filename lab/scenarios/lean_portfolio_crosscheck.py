"""Run QuantConnect Lean offline multi-position G06 cross-check vs vector simulation.

Uses the existing pinned rootless Docker Lean image via `lab/scenarios/kis_lean_runtime.sh`.
Generates `lab/scenarios/lean-crosscheck-report.md`.
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from lab.scenarios.kis_lean_history import IMAGE, VENUE_METADATA, _check_runtime

SEOUL = ZoneInfo("Asia/Seoul")
PHASES = (("09:01", "open"), ("15:28", "range"), ("15:29", "close"))
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = REPO_ROOT / ".local" / "datasets" / "krx-pit-5y" / "pit.sqlite3"
DEFAULT_REPORT = REPO_ROOT / "lab" / "scenarios" / "lean-crosscheck-report.md"


def _write_minute_zips(project: Path, data_dir: Path, plan: dict) -> None:
    clock = project / "clock"
    clock.mkdir(parents=True, exist_ok=True)
    for day in plan["days"]:
        stamp = day.replace("-", "")
        (clock / f"{stamp}.csv").write_text(
            "".join(f"{day}T{tm}:00,{nm}\n" for tm, nm in PHASES),
            encoding="utf-8",
        )
        for code, bar in (plan["bars"].get(day) or {}).items():
            steps = [
                [bar["open"]] * 4,
                [bar["open"], bar["high"], bar["low"], bar["close"]],
                [bar["close"]] * 4,
            ]
            lines = []
            for (tm, _), prices in zip(PHASES, steps, strict=True):
                hh, mm = map(int, tm.split(":"))
                millis = (hh * 60 + mm - 1) * 60000
                vals = [millis, *(max(1, round(float(p) * 10000)) for p in prices), 1]
                lines.append(",".join(map(str, vals)) + "\n")
            lean_code = code.lower()
            folder = data_dir / "equity" / "krx" / "minute" / lean_code
            folder.mkdir(parents=True, exist_ok=True)
            with ZipFile(folder / f"{stamp}_trade.zip", "w", ZIP_DEFLATED) as zf:
                zf.writestr(f"{stamp}_{lean_code}_minute_trade.csv", "".join(lines))


def run_in_lean(backtester: Path, workspace: Path) -> dict:
    executor_file = _check_runtime(backtester)
    sys.path.insert(0, str(backtester))
    from kis_backtest.lean import executor
    from kis_backtest.lean.project_manager import LeanProjectManager

    if Path(executor.__file__).resolve() != executor_file or executor.LEAN_IMAGE != IMAGE:
        raise ValueError("unexpected Lean runtime")
    plan = json.loads((workspace / "input.json").read_bytes())
    for rel in VENUE_METADATA:
        tgt = workspace / "data" / rel
        tgt.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(backtester / ".lean-workspace/data" / rel, tgt)
    hours_path = workspace / "data" / VENUE_METADATA[0]
    hours = json.loads(hours_path.read_bytes())
    regular = [{"start": "09:00:00", "end": "15:30:00", "state": "market"}]
    hours["entries"]["Equity-krx-[*]"] = {
        "dataTimeZone": "Asia/Seoul",
        "exchangeTimeZone": "Asia/Seoul",
        **dict.fromkeys(("monday", "tuesday", "wednesday", "thursday", "friday"), regular),
        "saturday": [],
        "sunday": [],
    }
    hours_path.write_text(json.dumps(hours), encoding="utf-8")
    with (workspace / "data" / VENUE_METADATA[1]).open("a", encoding="utf-8") as fh:
        fh.write("\nkrx,[*],equity,,KRW,1,1,1,,1,1,1\n")
    LeanProjectManager.set_workspace(str(workspace))
    project = LeanProjectManager.create_project(
        "portfolio_crosscheck", plan["symbols"], plan["days"][0], plan["days"][-1], plan["initial_cash"]
    )
    shutil.copyfile(Path(__file__).resolve().parent / "lean_portfolio_algorithm.py", project.main_py)
    shutil.copyfile(workspace / "input.json", project.project_dir / "input.json")
    _write_minute_zips(project.project_dir, workspace / "data", plan)
    executor.LeanExecutor.run(project, timeout=240)
    return json.loads((project.output_dir / "portfolio_crosscheck.json").read_bytes())


def build_crosscheck_payload(db_path: Path, *, strategy_key: str = "T32+weekly_mtf", max_symbols: int = 80) -> tuple[dict, dict]:
    """Extract promoted OOS signals & bars using oos_ablation_5y exact signal engine."""
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415
    from lab.scenarios import oos_ablation_5y as ab  # noqa: PLC0415

    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        data = ab._build_matrices(conn)
    finally:
        conn.close()
    days, symbols, T = data["days"], data["symbols"], data["T"]
    is_end_idx = max(i for i, d in enumerate(days) if d <= ab.IS_END_DATE)
    oos_start_idx = min(T - 1, is_end_idx + ab.EMBARGO_BARS + 1)
    signals, filters, _feats = ab._compute_signals_and_features(data)
    ret_pct, r_mult, init_risk_pct = ab._compute_hybrid_forward_outcomes(data["O"], data["H"], data["L"], data["C"])

    sig_mask = signals["T32"] & filters["weekly_mtf"]
    vec_res = ab._simulate_g06_portfolio_oos(
        data, sig_mask, ret_pct, r_mult, init_risk_pct, oos_start_idx=oos_start_idx, label=f"promoted:{strategy_key}"
    )

    low5 = pd.DataFrame(data["L"]).rolling(5, min_periods=1).min().to_numpy(dtype=np.float64)
    TO = data["TO"]
    oos_days = days[oos_start_idx:T]

    # Collect unique symbols firing in OOS (ranked by signal frequency, capped for fast Lean zip build)
    sym_hits: dict[int, int] = {}
    for t in range(oos_start_idx, T - ab.MAX_HOLD_BARS - 1):
        for si in np.where(sig_mask[t])[0]:
            sym_hits[int(si)] = sym_hits.get(int(si), 0) + 1
    chosen_si = [si for si, _cnt in sorted(sym_hits.items(), key=lambda x: -x[1])[:max_symbols]]
    chosen_set = set(chosen_si)
    chosen_syms = [symbols[si] for si in chosen_si]

    sig_by_entry_day: dict[str, list[dict]] = {}
    for t in range(oos_start_idx, T - ab.MAX_HOLD_BARS - 1):
        cands = [int(si) for si in np.where(sig_mask[t])[0] if int(si) in chosen_set and np.isfinite(data["O"][t + 1, si])]
        if not cands:
            continue
        cands.sort(key=lambda si: -float(TO[t, si]))
        entry_day = days[t + 1]
        sig_by_entry_day[entry_day] = [
            {"symbol": symbols[si], "low5": round(float(low5[t, si]), 2)}
            for si in cands
        ]

    bars_by_day: dict[str, dict[str, dict]] = {}
    for ti, d in enumerate(oos_days):
        t = oos_start_idx + ti
        day_map: dict[str, dict] = {}
        for si in chosen_si:
            if np.isfinite(data["C"][t, si]) and np.isfinite(data["O"][t, si]) and data["C"][t, si] > 0:
                day_map[symbols[si]] = {
                    "open": round(float(data["O"][t, si]), 2),
                    "high": round(float(data["H"][t, si]), 2),
                    "low": round(float(data["L"][t, si]), 2),
                    "close": round(float(data["C"][t, si]), 2),
                }
        bars_by_day[d] = day_map

    plan = {
        "strategy_key": strategy_key,
        "initial_cash": 100_000_000,
        "round_trip_cost": ab.ROUND_TRIP_COST_PCT / 100.0,
        "max_hold": ab.MAX_HOLD_BARS,
        "days": oos_days,
        "symbols": chosen_syms,
        "signals": sig_by_entry_day,
        "bars": bars_by_day,
    }
    return plan, vec_res


def _summarize_lean_equity(eq_series: list[list], fills: list[dict], init_cash: float = 100_000_000.0) -> dict:
    if not eq_series:
        return {"final_equity_krw": int(init_cash), "total_return_pct": 0.0, "cagr_pct": 0.0, "max_drawdown_pct": 0.0, "trades": 0}
    vals = [float(x[1]) for x in eq_series]
    peak = init_cash
    mdd = 0.0
    for v in vals:
        if v > peak:
            peak = v
        if peak > 0:
            mdd = max(mdd, (peak - v) / peak * 100.0)
    final_eq = vals[-1]
    ret_pct = (final_eq / init_cash - 1.0) * 100.0
    years = max(len(vals) / 252.0, 0.25)
    cagr = ((max(final_eq, 1.0) / init_cash) ** (1.0 / years) - 1.0) * 100.0
    entry_trades = sum(1 for f in fills if f.get("reason") == "next_open")
    return {
        "final_equity_krw": int(round(final_eq)),
        "total_return_pct": round(ret_pct, 2),
        "cagr_pct": round(cagr, 2),
        "max_drawdown_pct": round(mdd, 2),
        "trades": entry_trades,
        "total_fills": len(fills),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--max-symbols", type=int, default=80)
    parser.add_argument("--worker", nargs=2, default=None, help="internal: <backtester> <workspace>")
    args = parser.parse_args(argv)

    if args.worker:
        out = run_in_lean(Path(args.worker[0]).resolve(), Path(args.worker[1]).resolve())
        print(json.dumps(out, allow_nan=False))
        return 0

    print("[lean-cc] building OOS portfolio payload...", flush=True)
    plan, vec_res = build_crosscheck_payload(args.db, max_symbols=args.max_symbols)
    print(f"[lean-cc] days={len(plan['days'])} symbols={len(plan['symbols'])} signal_days={len(plan['signals'])}", flush=True)

    runtime_sh = REPO_ROOT / "lab" / "scenarios" / "kis_lean_runtime.sh"
    with TemporaryDirectory(prefix="invos-lean-cc-") as tmp:
        ws = Path(tmp)
        (ws / "input.json").write_text(json.dumps(plan), encoding="utf-8")
        # Call isolated rootless Docker runner via existing kis_lean_runtime.sh
        env = dict(__import__("os").environ)
        env["TMPDIR"] = "/tmp"
        cp = subprocess.run(
            ["bash", "-c", f'set -euo pipefail; base="$HOME/.local/share/investment-os"; backtester="$base/kis-research-apps-f098dc7/backtester"; bin="$base/docker-rootless-29.10.1/bin"; rundir="${{XDG_RUNTIME_DIR}}/investment-os-docker"; socket="unix://$rundir/docker.sock"; bash "{runtime_sh}" start >&2; TMPHOME="$(mktemp -d)"; trap "rm -rf $TMPHOME" EXIT; /usr/bin/env -i HOME="$TMPHOME" PATH="$bin:/usr/sbin:/usr/bin:/bin" DOCKER_HOST="$socket" LANG=C.UTF-8 "$backtester/.venv/bin/python" -I -B "{Path(__file__).resolve()}" --worker "$backtester" "{ws}"'],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        if cp.returncode != 0:
            lean_status = "runtime_unavailable"
            lean_summary = {"error": (cp.stderr or cp.stdout)[-400:]}
        else:
            last_line = [ln for ln in cp.stdout.splitlines() if ln.strip()][-1]
            lean_raw = json.loads(last_line)
            lean_status = "ok"
            lean_summary = _summarize_lean_equity(lean_raw.get("equity") or [], lean_raw.get("fills") or [], plan["initial_cash"])
            lean_summary["daily_cb_hits"] = lean_raw.get("daily_cb_hits", 0)
            lean_summary["weekly_cb_hits"] = lean_raw.get("weekly_cb_hits", 0)
            lean_summary["open_positions_remaining"] = lean_raw.get("open_positions_remaining", 0)

    ts = datetime.now(SEOUL).isoformat()
    final_str = f"{lean_summary['final_equity_krw']:,}" if isinstance(lean_summary.get("final_equity_krw"), int) else "-"
    ret_str = f"{lean_summary['total_return_pct']:+.2f}%" if "total_return_pct" in lean_summary else "-"
    cagr_str = f"{lean_summary['cagr_pct']:+.2f}%" if "cagr_pct" in lean_summary else "-"
    mdd_str = f"{lean_summary['max_drawdown_pct']:.2f}%" if "max_drawdown_pct" in lean_summary else "-"
    lines = [
        "# QuantConnect Lean 오프라인 멀티포지션 G06 교차검증 리포트",
        "",
        f"- 생성 시각 (KST): `{ts}`",
        f"- 전략: `promoted:{plan['strategy_key']}` (`1R=1.5%`, 단일종목 `25%`, 오픈캡 `6R`, 왕복비용 `0.23%`)",
        f"- OOS 기간: `{plan['days'][0]} ~ {plan['days'][-1]}` (`{len(plan['days'])}`거래일, 종목 `{len(plan['symbols'])}`개)",
        f"- Lean 이미지: `{IMAGE}`",
        "- **`order_authorized: False`**",
        "",
        "## 엔진 비교표 (벡터 시뮬레이션 vs QuantConnect Lean 이벤트 엔진)",
        "",
        "| 항목 | 벡터 백테스트 (`oos_ablation_5y`) | QuantConnect Lean (오프라인 Docker) |",
        "| --- | ---: | ---: |",
        f"| 상태 | `ok` | `{lean_status}` |",
        f"| 진입 거래 수 | {vec_res['trades']} | {lean_summary.get('trades', '-')} |",
        f"| 최종 자산 (KRW) | {vec_res['final_equity_krw']:,} | {final_str} |",
        f"| 누적 수익률 | {vec_res['total_return_pct']:+.2f}% | {ret_str} |",
        f"| CAGR | {vec_res['cagr_pct']:+.2f}% | {cagr_str} |",
        f"| MDD | {vec_res['max_drawdown_pct']:.2f}% | {mdd_str} |",
        f"| 일일/주간 CB | {vec_res['daily_cb_hits']} / {vec_res['weekly_cb_hits']} | {lean_summary.get('daily_cb_hits', '-')} / {lean_summary.get('weekly_cb_hits', '-')} |",
        "",
    ]
    if lean_status != "ok":
        lines.extend([
            "## 참고: Lean 실행 로그",
            "```",
            str(lean_summary.get("error", "")),
            "```",
            "",
        ])
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"status": lean_status, "vector": vec_res, "lean": lean_summary, "report": str(args.report)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
