"""Local Investment OS routine. Read plans, compare options and record reviews."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys

from research import mnf_operations as operations
from research.scenarios.data import DEFAULT_ROOT, read


def add_commands(parser):
    commands = parser.add_subparsers(dest="operation", required=True)
    commands.add_parser("freeze", help="freeze the trading day plan").add_argument("path", type=Path)
    record = commands.add_parser("record", help="append evidence, a CIO choice or a review")
    record.add_argument("day")
    record.add_argument("phase", choices=sorted(operations.STAGES))
    record.add_argument("path", type=Path)
    daily = commands.add_parser("day", help="view the day's checks and process review")
    daily.add_argument("day")
    daily.add_argument("--at")
    daily.add_argument("--reveal", action="store_true")
    brief = commands.add_parser("brief", help="show the frozen plan and evidence available before opening")
    brief.add_argument("day")
    brief.add_argument("--at", help="pre-open cutoff with a timezone offset")
    options = commands.add_parser("options", help="compare options for a current CIO review request")
    options.add_argument("day")
    options.add_argument("request_id")
    options.add_argument("--at")
    options.add_argument("--focus", nargs="+", default=[])
    for view in (daily, brief, options):
        view.add_argument("--rehearsal", help="also read the matching synthetic SQLite rehearsal")
    weekly = commands.add_parser("week", help="save or read a weekly review")
    weekly.add_argument("monday")
    weekly.add_argument("--review", type=Path)


def run(args):
    root = args.store.resolve()
    try:
        match args.operation:
            case "freeze":
                result = operations.freeze(root, read(args.path))
            case "record":
                result = operations.record(root, args.day, args.phase, read(args.path))
            case "day":
                result = operations.day_view(root, args.day, at=args.at, reveal=args.reveal, rehearsal=args.rehearsal)
            case "brief":
                result = operations.briefing(root, args.day, at=args.at, rehearsal=args.rehearsal)
            case "options":
                result = operations.options(root, args.day, args.request_id, args.focus, at=args.at,
                                            rehearsal=args.rehearsal)
            case "week":
                result = operations.week(root, args.monday, read(args.review) if args.review else None)
    except (KeyError, OSError, TypeError, ValueError, sqlite3.Error) as exc:
        print(json.dumps({"status": "error", "reason": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="invest", description=__doc__)
    parser.add_argument("--store", type=Path, default=DEFAULT_ROOT)
    add_commands(parser)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
