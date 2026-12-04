"""Local scenario preparation, comparison, review and fake-broker rehearsal."""

import argparse
from datetime import timedelta
import json
from pathlib import Path
import sys

import yaml

from ops import mnf_inputs
from research import mnf_operations
from . import fixtures, journal, rehearsal, runs
from .data import DEFAULT_ROOT, load_dataset, locked, now, publish, read, record_failure, status, timestamp
from .providers import PRICE_BASIS, collect
from .rules import scenario, yaml_file

EXAMPLES = Path(__file__).with_name("examples")


def _collection(args):
    try:
        config = read(args.spec)
        coverage = {"calendar": config["calendar_source"], "price_basis": PRICE_BASIS,
                    "symbols": sorted(config["symbols"])}
        key = mnf_inputs._key("KRX", args.prompt_key)
        snapshots = collect(config["sessions"], config["following_session"], config["symbols"], key,
                            fdr_revision=config["fdr_revision"], halted=config.get("halted"))
    except mnf_inputs.InputError as exc:
        with locked(args.store):
            record_failure(args.store, exc)
        raise
    except (ImportError, KeyError, OSError, TypeError, ValueError) as exc:
        with locked(args.store):
            record_failure(args.store, exc)
        raise
    except Exception as exc:
        error = ValueError(f"collection failed in provider library: {type(exc).__name__}")
        with locked(args.store):
            record_failure(args.store, error)
        raise error from None
    return {"dataset": publish(args.store, snapshots, coverage=coverage, correction=args.correction)}


def _demo(root):
    disclosure = "synthetic acceptance fixture"
    stored_plan = root / "journal" / "discretionary" / "v1" / "plan.json"
    expires = (read(stored_plan)["expires"] if stored_plan.exists()
               else (timestamp(now()) + timedelta(days=1)).isoformat())
    plan = journal.freeze(root, "discretionary", 1, EXAMPLES / "discretionary-v1.md", expires)
    if timestamp(now()) <= timestamp(plan["expires"]):
        observation = {"at": plan["frozen_at"], "source": disclosure,
                       "notes": "가상 업종이 약해지고 공시 해석이 필요해 장전 판단을 보류했다."}
        journal.record(root, "discretionary", 1, "observation", observation)
        journal.record(root, "discretionary", 1, "outcome", {
            **observation, "notes": "합성 장후 관측에서 상대강도 하락이 이어졌다. 진입과 실현 손익은 없다."})
    return journal.review(root, "discretionary", 1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, default=DEFAULT_ROOT)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    commands.add_parser("fixture")
    commands.add_parser("journal-fixture")
    derive = commands.add_parser("derive", help="materialize and verify Qlib binary fields")
    derive.add_argument("dataset")
    validate = commands.add_parser("validate")
    validate.add_argument("path", type=Path)
    import_data = commands.add_parser("import")
    import_data.add_argument("path", type=Path, help="local data export containing coverage and snapshots")
    import_data.add_argument("--correction", action="store_true")
    collect_data = commands.add_parser("collect")
    collect_data.add_argument("spec", type=Path,
                              help="JSON with sessions, following_session, calendar_source, symbols and fdr_revision")
    collect_data.add_argument("--correction", action="store_true")
    collect_data.add_argument("--prompt-key", action="store_true")
    compare = commands.add_parser("compare")
    compare.add_argument("dataset")
    compare.add_argument("batch", type=Path)
    compare.add_argument("strategies", type=Path, nargs="+")
    show = commands.add_parser("show")
    show.add_argument("id")
    freeze = commands.add_parser("freeze")
    freeze.add_argument("path", type=Path)
    freeze.add_argument("id")
    freeze.add_argument("version", type=int)
    freeze.add_argument("expires")
    record = commands.add_parser("record")
    record.add_argument("id")
    record.add_argument("version", type=int)
    record.add_argument("kind", choices=("observation", "blind_review", "outcome"))
    record.add_argument("path", type=Path)
    review = commands.add_parser("review")
    review.add_argument("id")
    review.add_argument("version", type=int)
    review.add_argument("--reveal", action="store_true")
    rehearse = commands.add_parser("rehearse")
    rehearse.add_argument("--stop-after", type=int)
    mnf = commands.add_parser("mnf", help="freeze and review the MNF employee swing routine")
    operations = mnf.add_subparsers(dest="operation", required=True)
    operations.add_parser("freeze").add_argument("path", type=Path)
    log = operations.add_parser("record")
    log.add_argument("day")
    log.add_argument("phase", choices=sorted(mnf_operations.STAGES))
    log.add_argument("path", type=Path)
    daily = operations.add_parser("day")
    daily.add_argument("day")
    daily.add_argument("--at")
    daily.add_argument("--reveal", action="store_true")
    brief = operations.add_parser("brief", help="show the frozen plan and evidence available before opening")
    brief.add_argument("day")
    brief.add_argument("--at", help="pre-open cutoff with a timezone offset")
    options = operations.add_parser("options", help="compare options for a current CIO review request")
    options.add_argument("day")
    options.add_argument("request_id")
    options.add_argument("--at")
    options.add_argument("--focus", nargs="+", default=[])
    weekly = operations.add_parser("week")
    weekly.add_argument("monday")
    weekly.add_argument("--review", type=Path)
    args = parser.parse_args(argv)
    args.store = args.store.resolve()
    root = args.store
    try:
        match args.command:
            case "status":
                result = status(root)
            case "fixture":
                result = {"dataset": publish(root, fixtures.snapshots(), coverage=fixtures.EXAMPLE_COVERAGE)}
            case "validate":
                plan = scenario(yaml_file(args.path)[0])
                result = {"status": "ok", "scenario_id": plan["id"], "version": plan["version"]}
            case "derive":
                from .model import materialize
                _, snapshots = load_dataset(root, args.dataset)
                with locked(root / "results"):
                    path, values = materialize(root, args.dataset, snapshots)
                result = {"dataset": args.dataset, "bin_id": path.name, "verified_rows": len(values)}
            case "import":
                try:
                    data = read(args.path)
                    coverage, snapshots = data["coverage"], data["snapshots"]
                except (KeyError, OSError, TypeError, ValueError) as exc:
                    with locked(root):
                        record_failure(root, exc)
                    raise
                result = {"dataset": publish(root, snapshots, coverage=coverage, correction=args.correction)}
            case "collect":
                result = _collection(args)
            case "compare":
                result = runs.compare(root, args.dataset, args.batch, args.strategies)
            case "show":
                result = runs.lookup(root, args.id)
            case "freeze":
                result = journal.freeze(root, args.id, args.version, args.path, args.expires)
            case "record":
                result = journal.record(root, args.id, args.version, args.kind, read(args.path))
            case "review":
                result = journal.review(root, args.id, args.version, reveal=args.reveal)
            case "journal-fixture":
                result = _demo(root)
            case "rehearse":
                if args.stop_after is not None and args.stop_after < 1:
                    raise ValueError("stop-after must be positive")
                result = rehearsal.run(root, fixtures.worker(), stop_after=args.stop_after)
            case "mnf":
                match args.operation:
                    case "freeze":
                        result = mnf_operations.freeze(root, read(args.path))
                    case "record":
                        result = mnf_operations.record(root, args.day, args.phase, read(args.path))
                    case "day":
                        result = mnf_operations.day_view(root, args.day, at=args.at, reveal=args.reveal)
                    case "brief":
                        result = mnf_operations.briefing(root, args.day, at=args.at)
                    case "options":
                        result = mnf_operations.options(root, args.day, args.request_id, args.focus, at=args.at)
                    case "week":
                        result = mnf_operations.week(root, args.monday, read(args.review) if args.review else None)
    except (KeyError, OSError, TypeError, ValueError, yaml.YAMLError, mnf_inputs.InputError) as exc:
        print(json.dumps({"status": "error", "reason": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    if args.command == "compare" and (result["benchmark"]["status"] != "ok"
                                      or any(r["status"] != "ok" for r in result["results"])):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
