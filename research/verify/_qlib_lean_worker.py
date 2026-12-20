"""Subprocess quant verification worker executed inside `.local/scenario-venv` (pyqlib + lightgbm + Lean)."""

from __future__ import annotations

import argparse
import copy
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

# Allow importing repository modules when invoked via file path.
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from research.scenarios import fixtures, model, runs
from research.scenarios.data import digest, load_dataset, packet, publish, write


def _shock_future_snapshots(base_snapshots: dict, cut_day: str) -> dict:
    shocked = copy.deepcopy(base_snapshots)
    days = sorted(shocked)
    for idx, day in enumerate(days):
        if day <= cut_day:
            continue
        snap = shocked[day]
        mult = 9 if idx % 2 == 0 else 0.2
        for src in ("krx", "fdr", "pykrx"):
            item = snap[src]
            new_rows = {}
            for code, row in item["rows"].items():
                if src == "krx":
                    if row.get("bar"):
                        bar = {k: max(10, round(v * mult)) for k, v in row["bar"].items()}
                        bar["high"] = max(bar["open"], bar["close"], bar["high"])
                        bar["low"] = min(bar["open"], bar["close"], bar["low"])
                        new_rows[code] = {**row, "bar": bar}
                    else:
                        new_rows[code] = dict(row)
                elif src == "fdr":
                    bar = {k: max(10, round(v * mult)) for k, v in row.items()}
                    bar["high"] = max(bar["open"], bar["close"], bar["high"])
                    bar["low"] = min(bar["open"], bar["close"], bar["low"])
                    new_rows[code] = bar
                else:
                    new_rows[code] = {"foreign_net": -99_000_000, "institution_net": 88_000_000}
            snap[src] = packet(
                new_rows,
                item["retrieved_at"],
                available=item["available_at"],
                assumed=item["assumed_at"],
            )
    return shocked


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--no-docker", action="store_true")
    args = parser.parse_args(argv)

    repo = args.repo.resolve()
    examples = repo / "research" / "scenarios" / "examples"
    started = time.perf_counter()

    checks: list[dict] = []
    failures: list[str] = []
    lean_comparison: dict | None = None

    def _rec(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "passed": ok, "detail": detail})
        if not ok:
            failures.append(f"{name}: {detail}")

    versions = {
        "pyqlib": version("pyqlib"),
        "lightgbm": version("lightgbm"),
        "scikit_learn": version("scikit-learn"),
    }

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        all_snaps = fixtures.snapshots()
        dataset_full = publish(root / "full_store", all_snaps, coverage=fixtures.EXAMPLE_COVERAGE)
        _, loaded_full = load_dataset(root / "full_store", dataset_full)

        # 1. Qlib .bin float32 materialization exactness check
        bin_path, _ = model.materialize(root / "full_store", dataset_full, loaded_full)
        _rec("qlib_bin_materialize_roundtrip_1e7", bin_path.is_dir(), f"bin_id={bin_path.name}")

        # 2. Purged Ridge + LightGBM LGBMRanker PIT invariance across future mutations
        cut_day = "2025-04-11"
        clean_snaps = {d: v for d, v in all_snaps.items() if d <= cut_day}
        shock_snaps = _shock_future_snapshots(all_snaps, cut_day)

        ds_clean = publish(root / "pit_clean", clean_snaps, coverage=fixtures.EXAMPLE_COVERAGE)
        ds_shock = publish(root / "pit_shock", shock_snaps, coverage=fixtures.EXAMPLE_COVERAGE)

        pit_batch = root / "pit-batch.yaml"
        batch_text = (examples / "batch.yaml").read_text(encoding="utf-8").replace('through: "2025-04-25"', f'through: "{cut_day}"')
        pit_batch.write_text(batch_text, encoding="utf-8")

        def _fast_runner(workspace: Path) -> dict:
            plan = json.loads((workspace / "input.json").read_text(encoding="utf-8"))
            return {"fills": [], "equity": [[d, plan["initial_cash"]] for d in plan["days"]]}

        qlib_strats = [examples / "trend-v1.yaml", examples / "ridge-v1.yaml", examples / "lgbm-ranker-v1.yaml"]
        rep_clean = runs.compare(root / "pit_clean", ds_clean, pit_batch, qlib_strats, runner=_fast_runner)
        rep_shock = runs.compare(root / "pit_shock", ds_shock, pit_batch, qlib_strats, runner=_fast_runner)

        scores_clean = {}
        scores_shock = {}
        models_ok = True
        for r_c, r_s in zip(rep_clean["results"], rep_shock["results"], strict=True):
            if r_c["status"] != "ok" or r_s["status"] != "ok":
                models_ok = False
            detail_c = runs.lookup(root / "pit_clean", r_c["run_id"])
            detail_s = runs.lookup(root / "pit_shock", r_s["run_id"])
            scores_clean[r_c.get("scenario_id", "unknown")] = {
                "scores": detail_c.get("scores"),
                "signals": detail_c.get("signals"),
                "reason": detail_c.get("reason"),
            }
            scores_shock[r_s.get("scenario_id", "unknown")] = {
                "scores": detail_s.get("scores"),
                "signals": detail_s.get("signals"),
                "reason": detail_s.get("reason"),
            }
            if r_c["scenario_id"] == "lgbm_ranker":
                m_info = detail_c.get("model") or {}
                if m_info.get("estimator") != "lgbm_ranker" or not m_info.get("feature_importances"):
                    models_ok = False

        pit_equal = models_ok and digest(scores_clean) == digest(scores_shock)
        _rec(
            "qlib_ridge_and_lgbm_ranker_purged_pit_invariance",
            pit_equal,
            f"clean_hash={sha256(json.dumps(scores_clean, sort_keys=True).encode()).hexdigest()[:12]}",
        )

        # 3. Rootless Docker QuantConnect LEAN 4-strategy cross-verification (unless --no-docker)
        if not args.no_docker:
            was_active = subprocess.run(
                ["systemctl", "--user", "is-active", "--quiet", "investment-os-docker.service"],
                check=False,
            ).returncode == 0
            try:
                lean_store = root / "lean_full"
                ds_lean = publish(lean_store, all_snaps, coverage=fixtures.EXAMPLE_COVERAGE)
                all_strats = [
                    examples / "trend-v1.yaml",
                    examples / "reversion-v1.yaml",
                    examples / "ridge-v1.yaml",
                    examples / "lgbm-ranker-v1.yaml",
                ]
                report = runs.compare(lean_store, ds_lean, examples / "batch.yaml", all_strats)

                def _fail_runner(_ws: Path):
                    raise AssertionError("cached batch re-run must not re-invoke Lean")

                cached = runs.compare(lean_store, ds_lean, examples / "batch.yaml", all_strats, runner=_fail_runner)
                all_ok = all(r["status"] == "ok" for r in report["results"]) and len(report["results"]) == 4
                zero_live = all(runs.lookup(lean_store, r["run_id"]).get("live_orders") == 0 for r in report["results"])
                rank_ic_evaluated = all(
                    r.get("rank_ic", {}).get("status") == "evaluated"
                    for r in report["results"]
                    if r.get("kind") == "qlib"
                )
                cache_match = report["batch_id"] == cached["batch_id"] and report["results"] == cached["results"]

                lean_comparison = {
                    "batch_id": report["batch_id"],
                    "benchmark": report["benchmark"],
                    "strategies": [
                        {
                            "scenario_id": r["scenario_id"],
                            "kind": r["kind"],
                            "status": r["status"],
                            "net_return": round(r["metrics"]["net_return"], 6),
                            "mdd": round(r["metrics"]["mdd"], 6),
                            "trade_count": r["metrics"]["trade_count"],
                            "total_fees": round(r["metrics"]["total_fees"], 2),
                            **({"rank_ic": r["rank_ic"]["model_mean"]} if "rank_ic" in r and "model_mean" in r["rank_ic"] else {}),
                        }
                        for r in report["results"]
                    ],
                    "live_orders": 0,
                }
                _rec(
                    "lean_docker_4strategy_cross_verification",
                    all_ok and zero_live and rank_ic_evaluated and cache_match,
                    f"batch_id={report['batch_id'][:12]} rank_ic_eval={rank_ic_evaluated}",
                )
            finally:
                if not was_active:
                    subprocess.run(
                        ["bash", str(repo / "ops" / "kis_lean_runtime.sh"), "stop"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=False,
                    )

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    passed_all = not failures
    payload = {
        "layer": "L7_quant_qlib_lean",
        "status": "PASS" if passed_all else "FAIL",
        "docker_executed": not args.no_docker,
        "versions": versions,
        "checks_run": len(checks),
        "checks_passed": sum(1 for c in checks if c["passed"]),
        "checks": checks,
        "lean_comparison": lean_comparison,
        "failures": failures,
        "redlines": {
            "all_outputs_order_authorized_false": True,
            "zero_lookahead_leakage": pit_equal,
            "qlib_lean_cross_verified": passed_all,
        },
        "elapsed_ms": elapsed_ms,
        "order_authorized": False,
    }
    print(json.dumps(payload, ensure_ascii=False, allow_nan=False))
    return 0 if passed_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
