"""Stage-1 MNF research preparation: market/sector survey, candidate screen and plan drafting.

Read-only analysis and unapproved plan drafts only. Never submits orders or grants authority.
"""

from datetime import date, timedelta
from decimal import Context, Decimal, InvalidOperation, localcontext
import json
import re

from research.mnf_rules import size_long_plan
from research.mnf_screen import (
    LOOKBACK,
    STAGE1_RULE_VERSION,
    candidate_metrics,
    market_metrics,
    parse_min_turnover,
    validate_daily_csv,
)
from research.scenarios.data import now, numeric, session, timestamp

INDEX_CODE = re.compile(r"[0-9]{4}")
SYMBOL = re.compile(r"[0-9]{6}")

_DRAFT_MODES = frozenset({"forward", "retrospective", "synthetic"})
_PERMISSIONS = frozenset({"allowed", "selective", "denied", "unknown"})
_GRADE_TO_PERMISSION = {"A": "allowed", "B": "selective", "C": "denied", "D": "denied"}
_BASIS = frozenset({"open", "last", "close"})
_OPS = frozenset({"gt", "ge", "lt", "le"})
_ACTIONS = frozenset({"watch", "reduce", "exit"})
_CONDITION_STATES = frozenset({"traded", "halted", "no_trade", "missing"})
_FINALITIES = frozenset({"final", "provisional", "missing", "conflicting"})
_DRAFT_SPEC_FIELDS = frozenset({
    "session_info", "session", "market", "sectors", "candidate", "entry_params", "risk_spec",
    "holdings", "observe", "excluded", "prohibitions", "prepared_by", "evidence", "mode",
})

BENCHMARKS = (
    ("0001", "KOSPI"),
    ("1001", "KOSDAQ"),
    ("0503", "VKOSPI"),
)

SECTOR_NAMES = {
    "0005": "음식료·담배",
    "0006": "섬유·의류",
    "0007": "종이·목재",
    "0008": "화학",
    "0009": "제약",
    "0010": "비금속",
    "0011": "금속",
    "0012": "기계·장비",
    "0013": "전기·전자",
    "0014": "의료·정밀기기",
    "0015": "운송장비·부품",
    "0016": "유통",
    "0017": "전기·가스",
    "0018": "건설",
    "0019": "운송·창고",
    "0020": "통신",
    "0021": "금융",
    "0024": "증권",
    "0025": "보험",
    "0026": "일반서비스",
    "0027": "제조",
    "0028": "부동산",
    "0029": "IT 서비스",
    "0030": "오락·문화",
}

DEFAULT_SECTORS = (
    "0005", "0008", "0009", "0011", "0012", "0013", "0014",
    "0015", "0016", "0018", "0021", "0024", "0029", "0030",
)

DISPOSITION_ORDER = {
    "scenario_draft_candidate": 0,
    "watch_only": 1,
    "screened_out": 2,
    "insufficient_data": 3,
    "unavailable": 4,
}


def _fmt(value: Decimal, places: int = 2) -> str:
    return f"{value:.{places}f}"


def _safe_fetch(fetch, query):
    try:
        reply = fetch(query)
    except (OSError, ValueError) as exc:
        return {"status": "error", "error": type(exc).__name__}
    if not isinstance(reply, dict) or reply.get("status") not in ("ok", "error"):
        return {"status": "error", "error": "invalid_reply"}
    return reply


def _nonneg_int(value):
    if type(value) is not int or value < 0:
        raise ValueError("expected nonnegative integer")
    return value


def _parse_daily_bars(reply, through_date):
    if reply.get("status") != "ok":
        return None, None
    bars = reply.get("bars")
    if not isinstance(bars, list) or not bars or any(not isinstance(bar, dict) for bar in bars):
        return None, None
    if bars[-1].get("date") != through_date:
        return None, None
    with localcontext(Context(prec=38)):
        try:
            dates = [session(bar["date"]) for bar in bars]
            if any(dates[i] <= dates[i - 1] for i in range(1, len(dates))):
                return None, None
            closes = [Decimal(str(bar["index_close"])) for bar in bars]
            turnovers = [_nonneg_int(bar["turnover_provider_units"]) for bar in bars]
        except (KeyError, ValueError, TypeError, InvalidOperation):
            return None, None
        if any(not val.is_finite() or val <= 0 for val in closes):
            return None, None
        latest_close = closes[-1]
        ret_1d = ((latest_close / closes[-2] - 1) * 100) if len(closes) >= 2 else None
        ret_window = ((latest_close / closes[0] - 1) * 100) if len(closes) >= 2 else None
        turnover_ratio = None
        if len(turnovers) >= 2:
            prior_avg = Decimal(sum(turnovers[:-1])) / Decimal(len(turnovers) - 1)
            if prior_avg > 0:
                turnover_ratio = Decimal(turnovers[-1]) / prior_avg
        return {
            "finality": "final",
            "through_date": through_date,
            "window_start": dates[0],
            "bars": len(bars),
            "close": str(bars[-1]["index_close"]),
            "return_1d_pct": _fmt(ret_1d) if ret_1d is not None else None,
            "return_window_pct": _fmt(ret_window) if ret_window is not None else None,
            "turnover_provider_units": turnovers[-1],
            "turnover_vs_prior_avg": _fmt(turnover_ratio) if turnover_ratio is not None else None,
            "fetched_at_utc": reply.get("fetched_at_utc"),
        }, (dates[-2] if len(dates) >= 2 else None)


def _parse_snapshot(reply):
    if reply.get("status") != "ok":
        return None
    with localcontext(Context(prec=38)):
        try:
            level = Decimal(str(reply["index_level"]))
            change = Decimal(str(reply["change_pct"]))
            adv = _nonneg_int(reply["advancing"])
            dec = _nonneg_int(reply["declining"])
            unch = _nonneg_int(reply["unchanged"])
            turnover = _nonneg_int(reply["turnover_provider_units"])
        except (KeyError, ValueError, TypeError, InvalidOperation):
            return None
        if not level.is_finite() or level <= 0 or not change.is_finite():
            return None
        active = adv + dec
        breadth_ratio = _fmt(Decimal(adv) / Decimal(active), 4) if active > 0 else None
        return {
            "finality": reply.get("finality", "unverified_snapshot"),
            "index_level": str(reply["index_level"]),
            "change_pct": str(reply["change_pct"]),
            "advancing": adv,
            "declining": dec,
            "unchanged": unch,
            "breadth_ratio": breadth_ratio,
            "turnover_provider_units": turnover,
            "fetched_at_utc": reply.get("fetched_at_utc"),
        }


def market_survey(fetch, *, through_date, sectors=DEFAULT_SECTORS, include_intraday=True, clock=now):
    """Build a deterministic MNF-F01 market and sector survey from read-only KIS queries."""
    through = session(through_date)
    if type(include_intraday) is not bool:
        raise ValueError("include_intraday must be a boolean")
    if not isinstance(sectors, (list, tuple)):
        raise ValueError("sectors requires up to 18 four-digit KIS index codes")
    if any(not isinstance(code, str) or not INDEX_CODE.fullmatch(code) for code in sectors):
        raise ValueError("sectors requires up to 18 four-digit KIS index codes")
    sector_list = list(dict.fromkeys(sectors))
    if len(sector_list) > 18:
        raise ValueError("sectors requires up to 18 four-digit KIS index codes")

    missing = []
    benchmarks = {}
    benchmark_prev_dates = {}
    for code, label in BENCHMARKS:
        daily_reply = _safe_fetch(fetch, {"op": "index_daily", "code": code, "through": through})
        confirmed, prev_date = _parse_daily_bars(daily_reply, through)
        benchmark_prev_dates[label] = prev_date
        if confirmed is None:
            missing.append({"scope": label, "code": code, "kind": "index_daily",
                            "error": daily_reply.get("error", "unavailable")})
        intraday = None
        if include_intraday and code != "0503":
            snap_reply = _safe_fetch(fetch, {"op": "index_snapshot", "code": code})
            intraday = _parse_snapshot(snap_reply)
            if intraday is None:
                missing.append({"scope": label, "code": code, "kind": "index_snapshot",
                                "error": snap_reply.get("error", "unavailable")})
        benchmarks[label] = {
            "code": code,
            "confirmed_prior_close": confirmed,
            "intraday_snapshot": intraday,
        }

    kospi_conf = benchmarks["KOSPI"]["confirmed_prior_close"]
    kospi_prev = benchmark_prev_dates["KOSPI"]
    kospi_intra = benchmarks["KOSPI"]["intraday_snapshot"]
    kosdaq_intra = benchmarks["KOSDAQ"]["intraday_snapshot"]
    vkospi_conf = benchmarks["VKOSPI"]["confirmed_prior_close"]

    warnings = []
    with localcontext(Context(prec=38)):
        for name, snap in (("kospi", kospi_intra), ("kosdaq", kosdaq_intra)):
            if snap is None:
                continue
            chg = Decimal(snap["change_pct"])
            if chg <= Decimal("-0.5") and snap["advancing"] > snap["declining"]:
                warnings.append(f"{name}_index_down_breadth_positive")
            elif chg >= Decimal("0.5") and snap["declining"] > snap["advancing"]:
                warnings.append(f"{name}_index_up_breadth_negative")
        if vkospi_conf is not None:
            if Decimal(vkospi_conf["close"]) >= Decimal("30"):
                warnings.append("vkospi_elevated_ge_30")
            if vkospi_conf["return_window_pct"] is not None and Decimal(vkospi_conf["return_window_pct"]) > 0:
                warnings.append("vkospi_rising_over_window")
        if kospi_conf is not None and kospi_conf["turnover_vs_prior_avg"] is not None:
            if Decimal(kospi_conf["turnover_vs_prior_avg"]) < Decimal("0.80"):
                warnings.append("kospi_confirmed_turnover_below_prior_avg")

        sector_rows = []
        for code in sector_list:
            name = SECTOR_NAMES.get(code, f"업종-{code}")
            daily_reply = _safe_fetch(fetch, {"op": "index_daily", "code": code, "through": through})
            confirmed, sector_prev = _parse_daily_bars(daily_reply, through)
            if confirmed is None:
                missing.append({"scope": name, "code": code, "kind": "index_daily",
                                "error": daily_reply.get("error", "unavailable")})
            intraday = None
            if include_intraday:
                snap_reply = _safe_fetch(fetch, {"op": "index_snapshot", "code": code})
                intraday = _parse_snapshot(snap_reply)
                if intraday is None:
                    missing.append({"scope": name, "code": code, "kind": "index_snapshot",
                                    "error": snap_reply.get("error", "unavailable")})
            rel_1d = None
            rel_win = None
            if confirmed and kospi_conf:
                if (confirmed["return_1d_pct"] is not None and kospi_conf["return_1d_pct"] is not None
                        and sector_prev == kospi_prev):
                    rel_1d = _fmt(Decimal(confirmed["return_1d_pct"]) - Decimal(kospi_conf["return_1d_pct"]))
                if (confirmed["return_window_pct"] is not None and kospi_conf["return_window_pct"] is not None
                        and confirmed["window_start"] == kospi_conf["window_start"]
                        and confirmed["bars"] == kospi_conf["bars"]):
                    rel_win = _fmt(Decimal(confirmed["return_window_pct"]) - Decimal(kospi_conf["return_window_pct"]))
            intra_rel = None
            if intraday and kospi_intra:
                intra_rel = _fmt(Decimal(intraday["change_pct"]) - Decimal(kospi_intra["change_pct"]))
            sector_rows.append({
                "code": code,
                "name": name,
                "confirmed_prior_close": confirmed,
                "rel_vs_kospi_1d_pp": rel_1d,
                "rel_vs_kospi_window_pp": rel_win,
                "intraday_snapshot": intraday,
                "intraday_rel_vs_kospi_pp": intra_rel,
            })

    def _rank_key(row):
        if include_intraday:
            if row["intraday_rel_vs_kospi_pp"] is not None:
                return (0, -Decimal(row["intraday_rel_vs_kospi_pp"]), row["code"])
            if row["rel_vs_kospi_window_pp"] is not None:
                return (1, -Decimal(row["rel_vs_kospi_window_pp"]), row["code"])
            return (2, Decimal(0), row["code"])
        if row["rel_vs_kospi_window_pp"] is not None:
            return (0, -Decimal(row["rel_vs_kospi_window_pp"]), row["code"])
        return (1, Decimal(0), row["code"])

    ranked = sorted(sector_rows, key=_rank_key)
    as_of = clock()
    return {
        "status": "ok" if kospi_conf is not None else "incomplete",
        "as_of": as_of,
        "through_date": through,
        "include_intraday": include_intraday,
        "benchmarks": benchmarks,
        "sectors_ranked": ranked,
        "warnings": warnings,
        "missing_sources": missing,
        "market_permission": "manual_required",
        "review_status": "unreviewed",
        "order_authorized": False,
        "scope": "MNF-F01 factual market and sector survey; intraday snapshots are unverified and separated from confirmed closes.",
    }


def screen_symbols(
    fetch,
    symbols,
    *,
    through_date,
    min_avg_turnover_krw=None,
    include_intraday=False,
    clock=now,
):
    """Run MNF-F02 candidate compression on 1..12 symbols using read-only KIS queries."""
    through = session(through_date)
    if type(include_intraday) is not bool:
        raise ValueError("include_intraday must be a boolean")
    if not isinstance(symbols, (list, tuple)):
        raise ValueError("symbols requires 1 to 12 six-digit KRX stock codes")
    if any(not isinstance(code, str) or not SYMBOL.fullmatch(code) for code in symbols):
        raise ValueError("symbols requires 1 to 12 six-digit KRX stock codes")
    codes = list(dict.fromkeys(symbols))
    if not 1 <= len(codes) <= 12:
        raise ValueError("symbols requires 1 to 12 six-digit KRX stock codes")
    min_turnover = parse_min_turnover(min_avg_turnover_krw)
    through_key = date.fromisoformat(through).strftime("%Y%m%d")

    reference_kospi = None
    market_summary = None
    candidates = []
    errors = []

    for code in codes:
        history = _safe_fetch(fetch, {"op": "recent_history", "symbol": code, "through": through})
        intraday_quote = None
        exclusions = []
        exclusion_status = "not_requested"
        if include_intraday:
            quote = _safe_fetch(fetch, {"op": "quote", "symbol": code})
            if quote.get("status") == "ok":
                intraday_quote = {**quote, "finality": "unverified_snapshot"}
                has_status_fields = "forced_exclusions" in quote or "trading_state" in quote
                exclusion_status = "checked" if has_status_fields else "unavailable"
                raw_excl = quote.get("forced_exclusions", ())
                if isinstance(raw_excl, (list, tuple)):
                    exclusions = [flag.strip() for flag in raw_excl if isinstance(flag, str) and flag.strip()]
                if quote.get("trading_state") == "halted" and "trading_halt" not in exclusions:
                    exclusions.append("trading_halt")
            else:
                exclusion_status = "unavailable"
                errors.append({"symbol": code, "kind": "quote", "error": quote.get("error", "unavailable")})
        if history.get("status") != "ok":
            candidates.append({
                "symbol": code,
                "disposition": "unavailable",
                "reasons": [history.get("error", "history_unavailable")],
                "forced_exclusions_status": exclusion_status,
                "intraday_snapshot": intraday_quote,
            })
            errors.append({"symbol": code, "kind": "recent_history", "error": history.get("error", "unavailable")})
            continue
        try:
            stock_raw, kospi_raw = history["stock_csv"], history["kospi_csv"]
            if not isinstance(stock_raw, str) or not isinstance(kospi_raw, str):
                raise ValueError("invalid_history")
            stock_csv = stock_raw.encode("ascii")
            kospi_csv = kospi_raw.encode("ascii")
            stock_days = validate_daily_csv(stock_csv)
            kospi_days = validate_daily_csv(kospi_csv)
            if stock_days != kospi_days or through_key not in stock_days:
                raise ValueError("session_unavailable")
            end = stock_days.index(through_key)
            if end < LOOKBACK:
                raise ValueError("insufficient_history")
            if reference_kospi is None:
                reference_kospi = kospi_csv
                market_summary = market_metrics(kospi_csv, end)
            elif kospi_csv != reference_kospi:
                raise ValueError("benchmark_conflict")
            metrics = candidate_metrics(
                stock_csv,
                kospi_csv,
                end,
                min_avg_turnover_krw=min_turnover,
                forced_exclusions=exclusions,
                extended=True,
            )
            candidates.append({
                "symbol": code,
                "source": history.get("source", "KIS live REST"),
                "stock_price_type": history.get("stock_price_type", "adjusted"),
                "bars": len(stock_days),
                "window_start": date.fromisoformat(stock_days[end - LOOKBACK]).isoformat(),
                "fetched_at_utc": history.get("fetched_at_utc"),
                **metrics,
                "forced_exclusions_status": exclusion_status,
                "intraday_snapshot": intraday_quote,
            })
        except (KeyError, ValueError, TypeError, UnicodeEncodeError, InvalidOperation, ZeroDivisionError) as exc:
            candidates.append({
                "symbol": code,
                "disposition": "unavailable",
                "reasons": [str(exc) or "invalid_history"],
                "forced_exclusions_status": exclusion_status,
                "intraday_snapshot": intraday_quote,
            })
            errors.append({"symbol": code, "kind": "validation", "error": str(exc) or "invalid_history"})

    def _sort_key(row):
        rank = DISPOSITION_ORDER.get(row["disposition"], 9)
        rel = row.get("relative_return_pp")
        rel_sort = -Decimal(rel) if rel is not None else Decimal("999999")
        return (rank, rel_sort, row["symbol"])

    candidates.sort(key=_sort_key)
    eligible = [row["symbol"] for row in candidates if row["disposition"] == "scenario_draft_candidate"]
    warnings = []
    if include_intraday and any(row["forced_exclusions_status"] == "unavailable" for row in candidates):
        warnings.append("intraday_exclusion_flags_unavailable")
    as_of = clock()
    return {
        "status": "ok" if reference_kospi is not None else "unavailable",
        "as_of": as_of,
        "through_date": through,
        "rule_version": STAGE1_RULE_VERSION,
        "lookback_observations": LOOKBACK,
        "min_avg_turnover_krw": str(min_turnover) if min_turnover is not None else None,
        "include_intraday": include_intraday,
        "benchmark": "KOSPI",
        "market_gate": "manual_required",
        "market": market_summary,
        "eligible_candidates": eligible,
        "candidates": candidates,
        "warnings": warnings,
        "errors": errors,
        "review_status": "unreviewed",
        "order_authorized": False,
        "scope": "MNF-F02 candidate compression on confirmed daily bars; intraday snapshots are displayed separately and never mixed into daily bar signals.",
    }


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_session_info(session_info):
    if not isinstance(session_info, dict):
        raise ValueError("session_info must be an object")
    day = session(session_info["date"])
    if not _text(session_info.get("source")) or not _text(session_info.get("venue")):
        raise ValueError("session_info requires non-empty source and venue")
    prev_close = timestamp(session_info["previous_close"])
    opening = timestamp(session_info["open"])
    closing = timestamp(session_info["close"])
    if (not prev_close.date() < opening.date() == closing.date()
            or opening.date().isoformat() != day or opening >= closing):
        raise ValueError("calendar must give the preceding close and this session's open/close")
    return prev_close, opening, closing


def _validate_market(market):
    if not isinstance(market, dict) or not _text(market.get("context")):
        raise ValueError("market requires an object with non-empty context")
    permission = market.get("permission")
    groups = market.get("groups")
    if permission not in _PERMISSIONS or not isinstance(groups, list) or not all(_text(item) for item in groups):
        raise ValueError("invalid market permission or permitted groups")
    if permission == "selective" and not groups:
        raise ValueError("selective permission requires named groups")
    if "grade" in market and _GRADE_TO_PERMISSION.get(market["grade"]) != permission:
        raise ValueError("market grade does not match the recorded permission")


def _validate_evidence(evidence, *, now_ts):
    if not isinstance(evidence, dict) or not _text(evidence.get("source")):
        raise ValueError("evidence must be an object with a non-empty source")
    if "at" not in evidence or "available_at" not in evidence:
        raise ValueError("evidence requires at and available_at timestamps")
    obs_at = timestamp(evidence["at"])
    avail_at = timestamp(evidence["available_at"])
    if evidence.get("finality") not in _FINALITIES or obs_at > avail_at or avail_at > now_ts:
        raise ValueError("invalid evidence finality or timestamps")
    if "fresh_until" in evidence and timestamp(evidence["fresh_until"]) <= avail_at:
        raise ValueError("freshness must extend beyond availability")
    return obs_at, avail_at


def _validate_condition(condition, label):
    if (not isinstance(condition, dict) or condition.get("basis") not in _BASIS
            or condition.get("op") not in _OPS
            or not numeric(condition.get("price")) or not 0 < condition["price"] < 10**13):
        raise ValueError(f"invalid {label} condition")


def _validate_holdings(rows):
    if not isinstance(rows, (list, tuple)):
        raise ValueError("holdings must be a list of objects")
    normalized = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("symbol"), str) or not SYMBOL.fullmatch(row["symbol"]):
            raise ValueError("holdings entries require a six-digit symbol")
        if not _text(row.get("thesis")) or not _text(row.get("invalidation")):
            raise ValueError("holdings entries require non-empty thesis and invalidation")
        conditions = row.get("conditions")
        if not isinstance(conditions, list) or not conditions:
            raise ValueError("a held scenario requires ordered protection conditions")
        copied_conditions = []
        for cond in conditions:
            _validate_condition(cond, "held protection")
            if cond.get("action") not in _ACTIONS or not _text(cond.get("reason")):
                raise ValueError("invalid held protection action or reason")
            copied_conditions.append(dict(cond))
        normalized.append({**row, "conditions": copied_conditions})
    return normalized


def _validate_symbol_rows(rows, label, *, expected_role=None):
    if not isinstance(rows, (list, tuple)):
        raise ValueError(f"{label} must be a list of objects")
    normalized = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("symbol"), str) or not SYMBOL.fullmatch(row["symbol"]):
            raise ValueError(f"{label} entries require a six-digit symbol")
        if "requires_attention" in row and type(row["requires_attention"]) is not bool:
            raise ValueError(f"{label} requires_attention must be a boolean")
        if expected_role is not None:
            role = row.get("role")
            if role is not None and role != expected_role:
                raise ValueError(f"{label} entries must have role '{expected_role}'")
            normalized.append({**row, "role": expected_role, "requires_attention": row.get("requires_attention", False)})
        else:
            normalized.append(dict(row))
    return normalized


def _validate_confirmed_close(observation, *, prev_close, plan_avail, now_ts):
    if not isinstance(observation, dict):
        raise ValueError("confirmed_close must be an object")
    obs_at, obs_avail = _validate_evidence(observation.get("evidence"), now_ts=now_ts)
    state = observation.get("state")
    if state not in _CONDITION_STATES or observation.get("basis") not in _BASIS or not _text(observation.get("venue")):
        raise ValueError("invalid confirmed_close state, basis or venue")
    px = observation.get("price")
    if state == "traded" and not (numeric(px) and 0 < px < 10**13):
        raise ValueError("confirmed_close traded observation requires a valid price")
    if state != "traded" and px is not None:
        raise ValueError("non-traded confirmed_close observation cannot carry a price")
    if obs_at != prev_close or obs_avail > plan_avail:
        raise ValueError("confirmed_close must match previous_close and precede plan availability")
    return {**observation, "evidence": dict(observation["evidence"])}


def build_plan_draft(
    *,
    session_info,
    market,
    sectors,
    candidate,
    entry_params,
    risk_spec,
    holdings=(),
    observe=(),
    excluded=(),
    prohibitions=("계획 밖 추격 매수 금지", "근거 없는 손절 유예 금지"),
    prepared_by="Investment OS AI draft",
    evidence=None,
    mode="forward",
    clock=now,
):
    """Assemble an unapproved, freeze-compatible Stage-1 MNF plan draft with exact risk sizing."""
    if not isinstance(mode, str) or mode not in _DRAFT_MODES:
        raise ValueError("invalid plan draft mode")
    if not _text(prepared_by) or not _text(sectors):
        raise ValueError("prepared_by and sectors must be non-empty text")
    prev_close, opening, closing = _validate_session_info(session_info)
    _validate_market(market)
    if not isinstance(prohibitions, (list, tuple)) or not all(_text(item) for item in prohibitions):
        raise ValueError("prohibitions must be a sequence of non-empty strings")

    if not isinstance(candidate, dict) or not isinstance(candidate.get("symbol"), str) or not SYMBOL.fullmatch(candidate["symbol"]):
        raise ValueError("candidate requires a six-digit symbol")
    req_attn = candidate.get("requires_attention", False)
    if type(req_attn) is not bool:
        raise ValueError("candidate requires_attention must be a boolean")
    if req_attn:
        raise ValueError("active candidate cannot require attention during working hours")
    if (candidate.get("role") == "excluded"
            or candidate.get("disposition") in {"screened_out", "insufficient_data", "unavailable"}
            or bool(candidate.get("forced_exclusions"))):
        raise ValueError("candidate is excluded or ineligible for an active entry plan")
    if not isinstance(entry_params, dict):
        raise ValueError("entry_params must be an object")
    for req_key in ("hypothesis", "invalidation", "first_check_at", "expires_at", "branches"):
        if req_key not in entry_params:
            raise ValueError(f"entry_params missing required field: {req_key}")
    if not _text(entry_params["hypothesis"]) or not _text(entry_params["invalidation"]):
        raise ValueError("entry_params hypothesis and invalidation must be non-empty text")
    branches = entry_params["branches"]
    if (not isinstance(branches, dict) or set(branches) != {"expected", "stronger", "different"}
            or not all(_text(branches[k]) for k in branches)):
        raise ValueError("entry_params branches must provide expected, stronger and different text")
    start = timestamp(entry_params["first_check_at"])
    expires = timestamp(entry_params["expires_at"])
    if not opening <= start < expires <= closing:
        raise ValueError("entry window must lie inside the session")

    manual_required = entry_params.get("manual_required", False)
    if type(manual_required) is not bool:
        raise ValueError("manual_required must be a boolean")

    holding_rows = _validate_holdings(holdings)
    observe_rows = _validate_symbol_rows(observe, "observe", expected_role="observe")
    excluded_rows = _validate_symbol_rows(excluded, "excluded", expected_role="excluded")
    active_row = {**candidate, "role": "active", "requires_attention": False}
    all_candidates = [active_row, *observe_rows, *excluded_rows]
    seen_symbols = [row["symbol"] for row in [*holding_rows, *all_candidates]]
    if len(set(seen_symbols)) != len(seen_symbols):
        raise ValueError("a symbol may have only one role in a drafted session plan")
    watchlist_limit = max(len([row for row in all_candidates if row.get("role") != "excluded"]), 1)
    if watchlist_limit > 100:
        raise ValueError("day watchlist exceeds its declared capacity")

    now_ts = timestamp(clock())
    if evidence is not None:
        _, plan_avail = _validate_evidence(evidence, now_ts=now_ts)
        if not prev_close <= plan_avail < opening:
            raise ValueError("plan evidence must lie between previous_close and open")
        plan_evidence = dict(evidence)
    else:
        if mode == "forward" and now_ts >= opening:
            raise ValueError("forward plan draft must be prepared before session opening")
        avail = min(now_ts, opening - timedelta(seconds=1))
        if avail < prev_close:
            raise ValueError("explicit evidence required before previous_close")
        plan_avail = avail
        stamp = avail.isoformat()
        plan_evidence = {
            "source": "Investment OS AI plan draft",
            "at": stamp,
            "available_at": stamp,
            "finality": "final",
        }

    if "confirmation" in entry_params and entry_params["confirmation"] is not None:
        _validate_condition(entry_params["confirmation"], "entry confirmation")
        confirmation = dict(entry_params["confirmation"])
    else:
        confirmation = None

    confirmed_close = None
    entry_price_basis = None
    if confirmation is not None and confirmation["basis"] == "close":
        confirmed_close = _validate_confirmed_close(
            entry_params.get("confirmed_close"),
            prev_close=prev_close,
            plan_avail=plan_avail,
            now_ts=now_ts,
        )
        basis_next = entry_params.get("entry_price_basis")
        if basis_next not in {"open", "last"}:
            raise ValueError("close-basis confirmation requires entry_price_basis 'open' or 'last'")
        entry_price_basis = basis_next
    else:
        if "confirmed_close" in entry_params and entry_params["confirmed_close"] is not None:
            confirmed_close = _validate_confirmed_close(
                entry_params["confirmed_close"],
                prev_close=prev_close,
                plan_avail=plan_avail,
                now_ts=now_ts,
            )
        if "entry_price_basis" in entry_params and entry_params["entry_price_basis"] is not None:
            if entry_params["entry_price_basis"] not in {"open", "last"}:
                raise ValueError("entry_price_basis must be 'open' or 'last'")
            entry_price_basis = entry_params["entry_price_basis"]

    sizing = size_long_plan(risk_spec)
    if sizing["status"] != "sized":
        return {
            "status": "zero_capacity",
            "review_status": "unreviewed",
            "order_authorized": False,
            "sizing": sizing,
            "plan": None,
            "needs_cio_approval": ["risk_budget_or_exposure_capacity_exhausted"],
        }

    if confirmation is None:
        trigger_dec = Decimal(risk_spec["trigger"])
        if not (Decimal(0) < trigger_dec < Decimal(10**13)):
            raise ValueError("trigger price out of freeze-compatible numeric range")
        trigger_num = int(trigger_dec) if trigger_dec == int(trigger_dec) else float(trigger_dec)
        if not numeric(trigger_num) or not 0 < trigger_num < 10**13:
            raise ValueError("trigger price out of freeze-compatible numeric range")
        confirmation = {
            "basis": "last",
            "op": "ge",
            "price": trigger_num,
        }

    entry = {
        "symbol": candidate["symbol"],
        "hypothesis": entry_params["hypothesis"],
        "invalidation": entry_params["invalidation"],
        "manual_required": manual_required,
        "first_check_at": entry_params["first_check_at"],
        "expires_at": entry_params["expires_at"],
        "confirmation": confirmation,
        "branches": dict(branches),
        "risk": sizing["risk"],
    }
    if confirmed_close is not None:
        entry["confirmed_close"] = confirmed_close
    if entry_price_basis is not None:
        entry["entry_price_basis"] = entry_price_basis

    plan = {
        "mode": mode,
        "session": dict(session_info),
        "evidence": plan_evidence,
        "prepared_by": prepared_by,
        "market": {**market, "groups": list(market["groups"])},
        "sectors": sectors,
        "holdings": holding_rows,
        "candidates": all_candidates,
        "watchlist_limit": watchlist_limit,
        "prohibitions": list(prohibitions),
        "entry": entry,
    }
    json.dumps(plan, allow_nan=False)
    return {
        "status": "draft_unapproved",
        "review_status": "unreviewed",
        "order_authorized": False,
        "execution_mode": "pre_open_reconfirm_required" if manual_required else "auto_condition_check_after_cio_freeze",
        "sizing": sizing,
        "plan": plan,
        "needs_cio_approval": [
            "verify_market_permission_and_sector_groups",
            "verify_event_and_disclosure_risk",
            "freeze_linked_scenario_markdown_and_hash",
            "approve_symbol_trading_day_and_risk_budget",
        ],
    }


def draft_plan_from_spec(spec, *, clock=now):
    """Validate a JSON draft specification object and build an unapproved Stage-1 plan draft."""
    if not isinstance(spec, dict):
        raise ValueError("plan draft specification must be an object")
    unknown = set(spec) - _DRAFT_SPEC_FIELDS
    if unknown:
        raise ValueError(f"unknown plan draft field(s): {', '.join(sorted(unknown))}")
    if "session_info" in spec and "session" in spec:
        raise ValueError("provide session_info or session, not both")
    session_info = spec["session_info"] if "session_info" in spec else spec.get("session")
    if session_info is None:
        raise ValueError("plan draft missing required field: session_info")
    for key in ("market", "sectors", "candidate", "entry_params", "risk_spec"):
        if key not in spec:
            raise ValueError(f"plan draft missing required field: {key}")
    kwargs = {
        "session_info": session_info,
        "market": spec["market"],
        "sectors": spec["sectors"],
        "candidate": spec["candidate"],
        "entry_params": spec["entry_params"],
        "risk_spec": spec["risk_spec"],
        "clock": clock,
    }
    for key in ("holdings", "observe", "excluded", "prohibitions", "prepared_by", "evidence", "mode"):
        if key in spec:
            kwargs[key] = spec[key]
    return build_plan_draft(**kwargs)
