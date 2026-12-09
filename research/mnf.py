"""Local Investment OS routine. Read plans, compare options and record reviews."""

import argparse
from decimal import InvalidOperation
import json
from pathlib import Path
import sqlite3
import sys

from research import mnf_operations as operations
from research import mnf_prep as prep
from research import mnf_rules as rules
from research.scenarios.data import DEFAULT_ROOT, read


def add_commands(parser):
    commands = parser.add_subparsers(dest="operation", required=True)

    def sub(name, **kw):
        return commands.add_parser(name, allow_abbrev=False, **kw)
    sub("freeze", help="freeze the trading day plan").add_argument("path", type=Path)
    record = sub("record", help="append evidence, a CIO choice or a review")
    record.add_argument("day")
    record.add_argument("phase", choices=sorted(operations.STAGES))
    record.add_argument("path", type=Path)
    daily = sub("day", help="view the day's checks and process review")
    daily.add_argument("day")
    daily.add_argument("--at")
    daily.add_argument("--reveal", action="store_true")
    brief = sub("brief", help="show the frozen plan and evidence available before opening")
    brief.add_argument("day")
    brief.add_argument("--at", help="pre-open cutoff with a timezone offset")
    options = sub("options", help="compare options for a current CIO review request")
    options.add_argument("day")
    options.add_argument("request_id")
    options.add_argument("--at")
    options.add_argument("--focus", nargs="+", default=[])
    for view in (daily, brief, options):
        view.add_argument("--rehearsal", help="also read the matching synthetic SQLite rehearsal")
    weekly = sub("week", help="save or read a weekly review")
    weekly.add_argument("monday")
    weekly.add_argument("--review", type=Path)
    survey = sub("survey", help="run a read-only KIS market and sector survey (MNF-F01)")
    survey.add_argument("--through", required=True, help="last confirmed trading day (YYYY-MM-DD)")
    survey.add_argument("--sectors", nargs="*", default=list(prep.DEFAULT_SECTORS),
                        help="four-digit KIS industry index codes")
    survey.add_argument("--no-intraday", action="store_true", help="skip unverified intraday snapshots")
    screen = sub("screen", help="compress 1-12 KRX symbols on confirmed KIS daily bars (MNF-F02)")
    screen.add_argument("--through", required=True, help="last confirmed trading day (YYYY-MM-DD)")
    screen.add_argument("--min-turnover", help="minimum 20-bar average daily trading value in KRW")
    screen.add_argument("--intraday", action="store_true", help="also read separate intraday KIS quotes")
    screen.add_argument("symbols", nargs="+", help="six-digit KRX stock codes")
    size = sub("size", help="calculate exact MNF quantity from price and risk limits (MNF-F05)")
    size.add_argument("path", type=Path)
    draft = sub("draft", help="assemble an unapproved freeze-compatible Stage-1 plan draft")
    draft.add_argument("path", type=Path)


def _kis_fetch():
    from ops.kis_market_service import ADDRESS, request
    return lambda query: request(ADDRESS, query)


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
            case "survey":
                result = prep.market_survey(_kis_fetch(), through_date=args.through, sectors=args.sectors,
                                            include_intraday=not args.no_intraday)
            case "screen":
                result = prep.screen_symbols(_kis_fetch(), args.symbols, through_date=args.through,
                                             min_avg_turnover_krw=args.min_turnover, include_intraday=args.intraday)
            case "size":
                result = rules.size_long_plan(read(args.path))
            case "draft":
                result = prep.draft_plan_from_spec(read(args.path))
        output = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    except (KeyError, OSError, TypeError, ValueError, InvalidOperation, sqlite3.Error) as exc:
        print(json.dumps({"status": "error", "reason": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(output)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="invest", description=__doc__, allow_abbrev=False)
    parser.add_argument("--store", type=Path, default=DEFAULT_ROOT)
    add_commands(parser)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
