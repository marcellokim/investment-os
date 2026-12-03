"""Batch execution, immutable run inputs and common evaluation metrics."""

from collections import Counter
from contextlib import redirect_stdout
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
from itertools import groupby
import json
from pathlib import Path
from statistics import correlation, mean
import subprocess
import sys
from tempfile import mkdtemp
import yaml

from ops.kis_lean_history import EXECUTOR_SHA256, IMAGE, VENUE_METADATA
from .data import DIGEST, digest, load_dataset, locked, read, write
from .rules import FeatureView, Ineligible, MissingInput, batch, scenario, signal_scores, yaml_file, yaml_payload

REPO = Path(__file__).resolve().parents[2]
RUNTIME = REPO / "ops/kis_lean_runtime.sh"


def _version(package):
    try:
        return version(package)
    except PackageNotFoundError:
        return None


def _engine():
    files = sorted((REPO / "research/scenarios").glob("*.py"))
    files.extend((RUNTIME, REPO / "ops/scenario_lean.py", REPO / "ops/kis_lean_history.py"))
    venue = Path.home() / ".local/share/investment-os/kis-research-apps-f098dc7/backtester/.lean-workspace/data"
    files.extend(venue / name for name in VENUE_METADATA if (venue / name).exists())
    return {"image": IMAGE, "executor": EXECUTOR_SHA256,
            "files": {path.name: sha256(path.read_bytes()).hexdigest() for path in files},
            "packages": {name: _version(name) for name in ("pyqlib", "numpy", "pandas", "scikit-learn", "PyYAML")}}


def _interval(days, config):
    if config["from"] not in days or config["through"] not in days:
        raise MissingInput("batch boundaries must both be present in the frozen calendar")
    start, end = days.index(config["from"]), days.index(config["through"])
    if start < 1:
        raise MissingInput("need at least one signal session before the first entry session")
    return start, end


def _root_run(workspace):
    completed = subprocess.run(["bash", str(RUNTIME), "scenario", str(workspace)],
                               capture_output=True, text=True, timeout=155, check=False)
    (workspace / "lean-stderr.txt").write_text(completed.stderr)
    if completed.returncode:
        lines = [line.strip() for line in completed.stderr.splitlines() if line.strip()]
        reason = next((line for line in reversed(lines) if "ERROR::" in line), None)
        raise RuntimeError(reason or (lines[-1] if lines else f"Lean exit {completed.returncode}"))
    return json.loads(completed.stdout)


def _evaluated_days(view, strategy, start, end, model):
    signals, scores, issues, states = {}, {}, [], []
    coefficients, intercept = model if model else ({}, 0)
    for i in range(start - 1, end):
        day, next_day = view.days[i:i + 2]
        if next_day > strategy["expires"]:
            continue
        at = view.at(strategy, i)
        try:
            codes = view.candidates(strategy, i, at)
        except MissingInput as exc:
            issues.append([day, None, str(exc)])
            continue
        eligible = []
        for code in codes:
            try:
                row = view.feature_row(strategy, i, code, at)
            except MissingInput as exc:
                issues.append([day, code, str(exc)])
                continue
            except Ineligible as exc:
                states.append([day, code, str(exc)])
                continue
            if model:
                row["score"] = intercept + sum(row[key] * weight for key, weight in coefficients.items())
            passed, rank = signal_scores(strategy, row)
            scores.setdefault(day, {})[code] = rank
            if passed:
                eligible.append((-rank, code))
        if eligible:
            signals[next_day] = min(eligible)[1]
    return signals, scores, issues, states


def _metrics(engine, initial_cash):
    equity = [value for _, value in engine["equity"]]
    peak, drawdown = initial_cash, 0
    for point in equity:
        peak = max(peak, point)
        drawdown = max(drawdown, 1 - point / peak)
    fills = engine["fills"]
    return {"net_return": equity[-1] / initial_cash - 1, "mdd": drawdown,
            "trade_count": sum(fill["quantity"] < 0 for fill in fills), "fill_count": len(fills),
            "turnover": sum(abs(fill["quantity"]) * fill["price"] for fill in fills) / mean([initial_cash, *equity]),
            "total_fees": sum(fill["fee"] for fill in fills)}


def _ranks(values):
    result = [0.0] * len(values)
    start = 0
    for _, group in groupby(sorted(range(len(values)), key=values.__getitem__), key=values.__getitem__):
        group = list(group)
        end = start + len(group)
        for index in group:
            result[index] = (start + end + 1) / 2
        start = end
    return result


def rank_ic(labels, scores):
    # Two points give +/-1 regardless of scale and provide little rank evidence.
    if len(labels) < 3 or len(set(labels)) < 2 or len(set(scores)) < 2:
        return None
    return correlation(_ranks(labels), _ranks(scores))


def _rank_comparison(view, model, baseline, end, minimum):
    horizon = model["model"]["label_sessions"]
    records, missing = [], []
    for i, day in enumerate(view.days[:end + 1]):
        if i + horizon > end:
            break
        expected = model["scores"].get(day, {})
        rules = baseline["scores"].get(day, {})
        labels, model_scores, rule_scores = [], [], []
        for code in sorted(expected.keys() & rules.keys()):
            label = view.label(i, i + horizon, code)
            if label is None:
                missing.append([day, code, "unavailable rank label"])
                continue
            labels.append(label)
            model_scores.append(expected[code])
            rule_scores.append(rules[code])
        a, b = rank_ic(labels, model_scores), rank_ic(labels, rule_scores)
        if a is not None and b is not None:
            records.append({"signal": day, "label_end": view.days[i + horizon], "n": len(labels), "model": a, "baseline": b})
    result = {"days": records, "missing_labels": missing, "horizon": horizon, "paired_dates": len(records)}
    if len(records) < minimum:
        return {**result, "status": "insufficient", "passed": None}
    a, b = (mean(row[key] for row in records) for key in ("model", "baseline"))
    checks = {"rank_ic_improves": a > b,
              "net_return_improves": model["metrics"]["net_return"] > baseline["metrics"]["net_return"],
              "mdd_not_worse": model["metrics"]["mdd"] <= baseline["metrics"]["mdd"]}
    return {**result, "status": "evaluated", "model_mean": a, "baseline_mean": b, "criteria": checks,
            "passed": all(checks.values())}


def _benchmark(view, start, end):
    index = view.index
    values, missing = [], []
    for day in view.days[start:end + 1]:
        bar = view.snapshots[day]["fdr"]["rows"].get(index)
        if bar:
            values.append(bar["close"])
        else:
            missing.append(day)
    if missing:
        return {"status": "missing", "sessions": missing}
    base_day = view.days[start - 1]
    previous = view.snapshots[base_day]["fdr"]["rows"].get(index)
    if previous is None:
        return {"status": "missing", "sessions": [base_day]}
    metric = _metrics({"equity": list(enumerate(values)), "fills": []}, previous["close"])
    return {"status": "ok", "id": index, "price_return": metric["net_return"], "mdd": metric["mdd"],
            "start_close": base_day, "costs": "index reference, no trading"}


def _execution_plan(view, strategy, config, start, end, signals):
    days = view.days[start:end + 1]
    codes = set(signals.values())
    # The clock is independent of securities. An empty slate still produces a Lean equity series.
    mapping = {(code, row["symbol"]) for day in view.days[start - 1:end + 1]
               for code, row in view.snapshots[day]["krx"]["rows"].items() if code in codes}
    lookup = dict(mapping)
    if len(mapping) != len(lookup) or len(set(lookup.values())) != len(lookup):
        raise ValueError("short code changed or was reused within the evaluation period")
    bars = {day: {lookup[code]: row for code, row in view.snapshots[day]["krx"]["rows"].items() if code in codes}
            for day in days}
    return {"days": days, "bars": bars, "symbols": sorted(lookup.values()),
            "signals": {day: lookup[code] for day, code in signals.items()}, "initial_cash": config["initial_cash"],
            "costs": config["costs"], "exit": strategy["exit"], "max_weight": strategy["risk"]["max_weight"]}


def _one(root, identity, src, contract, view, config, start, end, runner):
    result_path = root / "runs" / identity / "result.json"
    if result_path.exists():
        current = read(result_path)
        if current["status"] in {"ok", "blocked"}:
            return current
    result = {"run_id": identity, "inputs": contract, "status": "failed", "live_orders": 0}
    try:
        strategy = scenario(src)
        result.update(scenario_id=strategy["id"], version=strategy["version"], kind=strategy["kind"])
        revision = root / "scenarios" / strategy["id"] / f"v{strategy['version']}.json"
        expected = {"scenario_sha256": contract["scenario_sha256"]}
        if revision.exists() and read(revision) != expected:
            raise ValueError("scenario version is frozen; increment version to change the YAML")
        write(revision, expected)
        if strategy["expires"] < config["from"]:
            raise MissingInput("scenario expired before the test period")
        model, exposure = None, view
        if strategy["kind"] == "qlib":
            with redirect_stdout(sys.stderr):
                from .model import fit, materialize
                target, values = materialize(root, contract["dataset"], view.snapshots)
                exposure = FeatureView(view.snapshots, config, values=values)
                coefficients, intercept, stats = fit(exposure, strategy, list(range(start - 1, end)))
            result["model"] = {**stats, "coefficients": coefficients, "intercept": intercept, "bin_id": target.name}
            model = coefficients, intercept
        signals, scores, issues, states = _evaluated_days(exposure, strategy, start, end, model)
        result.update(scores=scores, signals=signals, missing=issues, market_exclusions=states)
        if issues:
            raise MissingInput("required features are missing or unavailable at the decision cutoff")
        plan = _execution_plan(view, strategy, config, start, end, signals)
        workspace = Path(mkdtemp(prefix="attempt-", dir=result_path.parent))
        result["workspace"] = str(workspace)
        write(workspace / "input.json", plan)
        output = runner(workspace)
        result.update(status="ok", metrics=_metrics(output, config["initial_cash"]), execution=output)
    except MissingInput as exc:
        result.update(status="blocked", reason=str(exc))
    except (ArithmeticError, AttributeError, KeyError, ImportError, OSError, TypeError, ValueError,
            RuntimeError, subprocess.SubprocessError) as exc:
        result["reason"] = f"{type(exc).__name__}: {exc}"
    write(result_path, result)
    return result


def _source(path):
    payload = None
    try:
        with Path(path).open("rb") as handle:
            payload = handle.read(65537)
        value = yaml_payload(payload)
        return {"sha256": sha256(payload).hexdigest(), "value": value, "payload": payload.hex(), "error": None}
    except (OSError, ValueError, TypeError, RecursionError, yaml.YAMLError) as exc:
        identity = sha256(payload).hexdigest() if payload is not None else digest({"unreadable": str(path)})
        return {"sha256": identity, "value": None, "payload": None, "error": f"{type(exc).__name__}: {exc}"}


def compare(root, identity, config_path, strategy_paths, *, runner=_root_run):
    manifest, snapshots = load_dataset(root, identity)
    config = batch(yaml_file(config_path)[0])
    view = FeatureView(snapshots, config)
    start, end = _interval(view.days, config)
    sources = [_source(path) for path in strategy_paths]
    engine = _engine()
    common = {"dataset": identity, "batch": config, "engine": engine}
    identities = [digest({**common, "scenario_sha256": item["sha256"]}) for item in sources]
    batch_id = digest({**common, "runs": identities})
    results = []
    with locked(root / "results"):
        for item, run_id in zip(sources, identities, strict=True):
            target = root / "runs" / run_id
            target.mkdir(parents=True, exist_ok=True, mode=0o700)
            contract = {**common, "scenario_sha256": item["sha256"]}
            if item["payload"] is not None and not (target / "inputs.json").exists():
                write(target / "inputs.json", {**contract, "scenario_yaml_hex": item["payload"]})
            if item["error"]:
                result = {"run_id": run_id, "inputs": contract, "status": "failed", "reason": item["error"]}
                write(target / "result.json", result)
            else:
                result = _one(root, run_id, item["value"], contract, view, config, start, end, runner)
            results.append(result)
        rows = [{key: result[key] for key in ("run_id", "scenario_id", "version", "kind", "status", "reason", "metrics")
                 if key in result} | {"missing_count": len(result.get("missing", [])),
                                      "missing_dates": sorted({row[0] for row in result.get("missing", [])}),
                                      "market_exclusions": len(result.get("market_exclusions", [])),
                                      "execution_exceptions": result.get("execution", {}).get("exceptions", [])}
                for result in results]
        benchmark = _benchmark(view, start, end)
        baseline = [r for r in results if r.get("scenario_id") == config["evaluation"]["baseline"]
                    and r.get("kind") == "rule" and r["status"] == "ok"]
        for row, result in zip(rows, results, strict=True):
            if result.get("kind") == "qlib" and result["status"] == "ok":
                if benchmark["status"] != "ok":
                    row["rank_ic"] = {"status": "benchmark_unavailable", "passed": None}
                elif len(baseline) != 1:
                    row["rank_ic"] = {"status": "baseline_unavailable", "passed": None}
                else:
                    row["rank_ic"] = _rank_comparison(view, result, baseline[0], end, config["evaluation"]["min_rank_ic_dates"])
        report = {"batch_id": batch_id, **common, "data_kind": manifest["kind"], "coverage": manifest["coverage"],
                  "benchmark": benchmark,
                  "status_counts": dict(Counter(row["status"] for row in rows)), "results": rows}
        write(root / "batches" / f"{batch_id}.json", report)
    return report


def lookup(root, identity):
    if not DIGEST.fullmatch(identity):
        raise ValueError("expected a run or batch SHA-256")
    batch_path = root / "batches" / f"{identity}.json"
    return read(batch_path if batch_path.exists() else root / "runs" / identity / "result.json")
