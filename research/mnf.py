"""Local Investment OS routine. Read plans, compare options and record reviews."""

import argparse
from decimal import InvalidOperation
import json
from pathlib import Path
import sqlite3
import sys

from research import mnf_operations as operations
from research import mnf_prep as prep
from research import mnf_review as review
from research import mnf_rules as rules
from research import strategy_engine
from research import telemetry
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
    survey.add_argument("--sectors", nargs="*", default=None,
                        help="four-digit KIS industry index codes")
    survey.add_argument("--all-sectors", action="store_true", help="include KOSPI and KOSDAQ default sectors")
    survey.add_argument("--no-intraday", action="store_true", help="skip unverified intraday snapshots")
    survey.add_argument("--evening-provisional", action="store_true",
                        help="Pass 1 evening provisional survey after 15:30 KST")
    screen = sub("screen", help="compress 1-12 KRX symbols on confirmed KIS daily bars (MNF-F02)")
    screen.add_argument("--through", required=True, help="last confirmed trading day (YYYY-MM-DD)")
    screen.add_argument("--min-turnover", help="minimum 20-bar average daily trading value in KRW")
    screen.add_argument("--intraday", action="store_true", help="also read separate intraday KIS quotes")
    screen.add_argument("--orderbook", action="store_true", help="also read live top-5 asking price liquidity")
    screen.add_argument("--evening-provisional", action="store_true",
                        help="Pass 1 evening provisional screen after 15:30 KST")
    screen.add_argument("symbols", nargs="+", help="six-digit KRX stock codes")
    size = sub("size", help="calculate exact MNF quantity from price and risk limits (MNF-F05)")
    size.add_argument("path", type=Path)
    draft = sub("draft", help="assemble an unapproved freeze-compatible Stage-1 plan draft")
    draft.add_argument("path", type=Path)
    wk_review = sub("review", help="run read-only dual-blind weekly review analysis (L5/Z06)")
    wk_review.add_argument("monday", help="Monday ISO date YYYY-MM-DD")
    wk_review.add_argument("--at")
    wk_review.add_argument("--reveal", action="store_true")
    prisk = sub("portfolio-risk", help="evaluate portfolio Open R, concentration and circuit breakers")
    prisk.add_argument("path", type=Path)
    telem = sub("telemetry", help="compute read-only CIO overhead, discipline, and counterfactual KPIs")
    telem.add_argument("--days", nargs="*", default=None, help="optional ISO dates filter")
    telem.add_argument("--chat-id", default=None, help="optional Telegram chat_id filter")
    strat_eval = sub("strategy-eval", help="evaluate multi-strategy TAA conflict and cash-floor allocation")
    strat_eval.add_argument("path", type=Path)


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
                chosen_sectors = (
                    args.sectors
                    if args.sectors is not None
                    else (list(prep.ALL_DEFAULT_SECTORS) if args.all_sectors else list(prep.DEFAULT_SECTORS))
                )
                result = prep.market_survey(
                    _kis_fetch(),
                    through_date=args.through,
                    sectors=chosen_sectors,
                    include_intraday=not args.no_intraday,
                    prep_pass="evening_provisional" if args.evening_provisional else "confirmed",
                )
            case "screen":
                result = prep.screen_symbols(
                    _kis_fetch(),
                    args.symbols,
                    through_date=args.through,
                    min_avg_turnover_krw=args.min_turnover,
                    include_intraday=args.intraday,
                    include_orderbook=args.orderbook,
                    prep_pass="evening_provisional" if args.evening_provisional else "confirmed",
                )
            case "size":
                result = rules.size_long_plan(read(args.path))
            case "draft":
                result = prep.draft_plan_from_spec(read(args.path))
            case "review":
                result = review.analyze_week(
                    root, args.monday, at=args.at, reveal_outcomes=args.reveal,
                )
            case "portfolio-risk":
                spec = read(args.path)
                if not isinstance(spec, dict) or "holdings" not in spec:
                    raise ValueError("portfolio-risk spec requires an object with 'holdings'")
                result = rules.portfolio_risk_summary(**spec)
            case "telemetry":
                result = telemetry.compute_operational_kpis(root, days=args.days, chat_id=args.chat_id)
            case "strategy-eval":
                spec = read(args.path)
                allowed_keys = {
                    "signals", "emergency_halt", "regime_grade",
                    "holdings", "max_gross_exposure", "cash_floor_by_grade",
                }
                if not isinstance(spec, dict) or "signals" not in spec or set(spec) - allowed_keys:
                    raise ValueError("strategy-eval spec requires an object with 'signals' and valid TAA keys")
                result = strategy_engine.resolve_portfolio_allocation(**spec)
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
