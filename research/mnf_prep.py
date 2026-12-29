"""Stage-1 MNF research preparation: market/sector survey, candidate screen and plan drafting.

Read-only analysis and unapproved plan drafts only. Never submits orders or grants authority.
"""

from datetime import date, time as clock_time, timedelta
from decimal import Context, Decimal, InvalidOperation, localcontext
import json
from pathlib import Path
import re

from research import mnf_patterns, scenario_ir
from research.mnf_rules import size_long_plan
from research.mnf_screen import (
    LOOKBACK,
    STAGE1_RULE_VERSION,
    candidate_metrics,
    market_metrics,
    parse_min_turnover,
    validate_daily_csv,
)
from research.scenarios.data import locked, now, numeric, session, timestamp, write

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
    "no_entry_reason", "technique", "opening_confirm_after_minutes", "monitoring", "structural_constraints",
})
_PREP_PASSES = frozenset({"confirmed", "evening_provisional"})
_PREP_ARTIFACT_KINDS = frozenset({"survey", "screen", "draft", "ingest"})
_DEFAULT_SURVEY_THRESHOLDS = {
    "breadth_divergence_pct": "0.5",
    "vkospi_elevated": "30",
    "turnover_below_prior_avg_ratio": "0.80",
}
_FREEZE_BASE_CANDIDATE_FIELDS = ("group", "reason", "next_check")
_FREEZE_ACTIVE_CANDIDATE_FIELDS = (
    *_FREEZE_BASE_CANDIDATE_FIELDS, "liquidity", "structure", "location", "flow", "event_risk"
)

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

KOSDAQ_SECTOR_NAMES = {
    "1006": "코스닥 일반서비스",
    "1010": "코스닥 건설",
    "1011": "코스닥 유통",
    "1013": "코스닥 운송·창고",
    "1014": "코스닥 금융",
    "1015": "코스닥 오락·문화",
    "1019": "코스닥 음식료·담배",
    "1023": "코스닥 화학",
    "1024": "코스닥 제약",
    "1026": "코스닥 금속",
    "1027": "코스닥 기계·장비",
    "1028": "코스닥 전기·전자",
    "1029": "코스닥 의료·정밀기기",
    "1030": "코스닥 운송장비·부품",
    "1032": "코스닥 통신",
    "1033": "코스닥 IT 서비스",
}

SECTOR_NAMES = {**SECTOR_NAMES, **KOSDAQ_SECTOR_NAMES}

DEFAULT_SECTORS = (
    "0005", "0008", "0009", "0011", "0012", "0013", "0014",
    "0015", "0016", "0018", "0021", "0024", "0029", "0030",
)
DEFAULT_KOSDAQ_SECTORS = ("1006", "1015", "1023", "1024", "1027", "1028", "1029", "1033")
ALL_DEFAULT_SECTORS = DEFAULT_SECTORS + DEFAULT_KOSDAQ_SECTORS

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


def _resolve_thresholds(thresholds):
    merged = dict(_DEFAULT_SURVEY_THRESHOLDS)
    if thresholds is not None:
        if not isinstance(thresholds, dict):
            raise ValueError("thresholds must be an object")
        unknown = set(thresholds) - set(_DEFAULT_SURVEY_THRESHOLDS)
        if unknown:
            raise ValueError(f"unknown survey threshold(s): {', '.join(sorted(unknown))}")
        for key, raw in thresholds.items():
            try:
                val = Decimal(str(raw))
            except (InvalidOperation, ValueError) as exc:
                raise ValueError(f"invalid threshold decimal for {key}") from exc
            if type(raw) is bool or not val.is_finite() or val <= 0:
                raise ValueError(f"threshold {key} must be positive")
            merged[key] = str(val)
    return merged


def market_survey(
    fetch,
    *,
    through_date,
    sectors=DEFAULT_SECTORS,
    include_intraday=True,
    thresholds=None,
    prep_pass="confirmed",
    clock=now,
):
    """Build a deterministic MNF-F01 market and sector survey from read-only KIS queries."""
    through = session(through_date)
    if type(include_intraday) is not bool:
        raise ValueError("include_intraday must be a boolean")
    if prep_pass not in _PREP_PASSES:
        raise ValueError("prep_pass must be 'confirmed' or 'evening_provisional'")
    active_thresholds = _resolve_thresholds(thresholds)
    if not isinstance(sectors, (list, tuple)):
        raise ValueError("sectors requires up to 24 four-digit KIS index codes")
    if any(not isinstance(code, str) or not INDEX_CODE.fullmatch(code) for code in sectors):
        raise ValueError("sectors requires up to 24 four-digit KIS index codes")
    sector_list = list(dict.fromkeys(sectors))
    if len(sector_list) > 24:
        raise ValueError("sectors requires up to 24 four-digit KIS index codes")

    def _daily_query(code):
        q = {"op": "index_daily", "code": code, "through": through}
        if prep_pass == "evening_provisional":
            q["allow_today"] = True
        return q

    missing = []
    benchmarks = {}
    benchmark_prev_dates = {}
    for code, label in BENCHMARKS:
        daily_reply = _safe_fetch(fetch, _daily_query(code))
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
    if prep_pass == "evening_provisional":
        warnings.append("evening_provisional_requires_pre_open_confirmation")
    div_thresh = Decimal(active_thresholds["breadth_divergence_pct"])
    vkospi_thresh = Decimal(active_thresholds["vkospi_elevated"])
    turnover_thresh = Decimal(active_thresholds["turnover_below_prior_avg_ratio"])

    with localcontext(Context(prec=38)):
        for name, snap in (("kospi", kospi_intra), ("kosdaq", kosdaq_intra)):
            if snap is None:
                continue
            chg = Decimal(snap["change_pct"])
            if chg <= -div_thresh and snap["advancing"] > snap["declining"]:
                warnings.append(f"{name}_index_down_breadth_positive")
            elif chg >= div_thresh and snap["declining"] > snap["advancing"]:
                warnings.append(f"{name}_index_up_breadth_negative")
        if vkospi_conf is not None:
            if Decimal(vkospi_conf["close"]) >= vkospi_thresh:
                warnings.append("vkospi_elevated_ge_30")
            if vkospi_conf["return_window_pct"] is not None and Decimal(vkospi_conf["return_window_pct"]) > 0:
                warnings.append("vkospi_rising_over_window")
        if kospi_conf is not None and kospi_conf["turnover_vs_prior_avg"] is not None:
            if Decimal(kospi_conf["turnover_vs_prior_avg"]) < turnover_thresh:
                warnings.append("kospi_confirmed_turnover_below_prior_avg")

        sector_rows = []
        for code in sector_list:
            name = SECTOR_NAMES.get(code, f"업종-{code}")
            daily_reply = _safe_fetch(fetch, _daily_query(code))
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

    def _confirmed_rank_key(row):
        if row["rel_vs_kospi_window_pp"] is not None:
            return (0, -Decimal(row["rel_vs_kospi_window_pp"]), row["code"])
        if row["rel_vs_kospi_1d_pp"] is not None:
            return (1, -Decimal(row["rel_vs_kospi_1d_pp"]), row["code"])
        return (2, Decimal(0), row["code"])

    ranked = sorted(sector_rows, key=_rank_key)
    confirmed_ranked = sorted(sector_rows, key=_confirmed_rank_key)
    intraday_ranked = (
        sorted(
            [row for row in sector_rows if row["intraday_rel_vs_kospi_pp"] is not None],
            key=lambda row: (-Decimal(row["intraday_rel_vs_kospi_pp"]), row["code"]),
        )
        if include_intraday
        else []
    )
    as_of = clock()
    finality = (
        "provisional_evening_draft"
        if prep_pass == "evening_provisional"
        else ("confirmed" if kospi_conf is not None else "incomplete")
    )
    return {
        "status": "ok" if kospi_conf is not None else "incomplete",
        "as_of": as_of,
        "through_date": through,
        "prep_pass": prep_pass,
        "finality": finality,
        "include_intraday": include_intraday,
        "warning_thresholds_used": active_thresholds,
        "benchmarks": benchmarks,
        "sectors_ranked": ranked,
        "sectors_confirmed_ranked": confirmed_ranked,
        "sectors_intraday_ranked": intraday_ranked,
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
    include_structure=True,
    include_orderbook=False,
    prep_pass="confirmed",
    clock=now,
):
    """Run MNF-F02 candidate compression on 1..12 symbols using read-only KIS queries."""
    through = session(through_date)
    if type(include_intraday) is not bool or type(include_structure) is not bool or type(include_orderbook) is not bool:
        raise ValueError("include_intraday, include_structure and include_orderbook must be booleans")
    if prep_pass not in _PREP_PASSES:
        raise ValueError("prep_pass must be 'confirmed' or 'evening_provisional'")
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
        hist_query = {"op": "recent_history", "symbol": code, "through": through}
        if prep_pass == "evening_provisional":
            hist_query["allow_today"] = True
        history = _safe_fetch(fetch, hist_query)
        intraday_quote = None
        orderbook_liq = None
        exclusions = []
        exclusion_status = "not_requested"
        if include_intraday:
            quote = _safe_fetch(fetch, {"op": "quote", "symbol": code})
            if quote.get("status") == "ok":
                intraday_quote = {**quote, "finality": "unverified_snapshot"}
                vol = quote.get("volume")
                if type(vol) is int and vol > 0:
                    ratios = {"finality": "provisional"}
                    for qty_key, out_key in (
                        ("foreign_net_qty", "foreign_net_ratio_pct"),
                        ("program_net_qty", "program_net_ratio_pct"),
                    ):
                        qty = quote.get(qty_key)
                        if type(qty) is int:
                            ratios[out_key] = _fmt(Decimal(qty) / Decimal(vol) * Decimal(100))
                    if len(ratios) > 1:
                        intraday_quote["flow_ratios"] = ratios
                has_status_fields = "forced_exclusions" in quote or "trading_state" in quote
                exclusion_status = "checked" if has_status_fields else "unavailable"
                raw_excl = quote.get("forced_exclusions", ())
                if isinstance(raw_excl, (list, tuple)):
                    exclusions = [flag.strip() for flag in raw_excl if isinstance(flag, str) and flag.strip()]
                if quote.get("trading_state") == "halted" and "trading_halt" not in exclusions:
                    exclusions.append("trading_halt")
                vi_code = quote.get("vi_cls_code")
                if isinstance(vi_code, str) and vi_code.strip().upper() not in ("", "0", "00", "N") and "vi_active" not in exclusions:
                    exclusions.append("vi_active")
            else:
                exclusion_status = "unavailable"
                errors.append({"symbol": code, "kind": "quote", "error": quote.get("error", "unavailable")})
        if include_orderbook:
            ob_reply = _safe_fetch(fetch, {"op": "asking_price", "symbol": code})
            if ob_reply.get("status") == "ok":
                orderbook_liq = {
                    k: ob_reply[k]
                    for k in (
                        "best_ask_krw", "best_bid_krw", "spread_krw", "spread_bps",
                        "top5_ask_value_krw", "top5_bid_value_krw", "vi_cls_code", "finality",
                    )
                    if k in ob_reply
                }
                ob_vi = ob_reply.get("vi_cls_code")
                if isinstance(ob_vi, str) and ob_vi.strip().upper() not in ("", "0", "00", "N") and "vi_active" not in exclusions:
                    exclusions.append("vi_active")
                    if exclusion_status == "not_requested":
                        exclusion_status = "checked"
            else:
                errors.append({"symbol": code, "kind": "asking_price", "error": ob_reply.get("error", "unavailable")})
        if history.get("status") != "ok":
            candidates.append({
                "symbol": code,
                "disposition": "unavailable",
                "reasons": [history.get("error", "history_unavailable")],
                "forced_exclusions_status": exclusion_status,
                "intraday_snapshot": intraday_quote,
                **({"orderbook_liquidity": orderbook_liq} if include_orderbook else {}),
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
            if through_key not in stock_days or through_key not in kospi_days:
                raise ValueError("session_unavailable")
            end = stock_days.index(through_key)
            if stock_days[: end + 1] != kospi_days[: end + 1]:
                raise ValueError("session_unavailable")
            if end < LOOKBACK:
                raise ValueError("insufficient_history")
            kospi_pit = b"\n".join(kospi_csv.splitlines()[: end + 1])
            if reference_kospi is None:
                reference_kospi = kospi_pit
                market_summary = market_metrics(kospi_pit, end)
            elif kospi_pit != reference_kospi:
                raise ValueError("benchmark_conflict")
            metrics = candidate_metrics(
                stock_csv,
                kospi_csv,
                end,
                min_avg_turnover_krw=min_turnover,
                forced_exclusions=exclusions,
                extended=True,
                turnover_by_day=history.get("turnover_by_day"),
                include_structure=include_structure,
            )
            pattern_summary = None
            if include_structure:
                pit_bars = [
                    {
                        "date": f"{parts[0][:4]}-{parts[0][4:6]}-{parts[0][6:8]}",
                        "open": parts[1],
                        "high": parts[2],
                        "low": parts[3],
                        "close": parts[4],
                        "volume": parts[5],
                    }
                    for raw_line in stock_csv.splitlines()[: end + 1]
                    for parts in (raw_line.decode("ascii").split(","),)
                ]
                pat_eval = mnf_patterns.evaluate_all_patterns(pit_bars, end=end)
                pattern_summary = {
                    "matched_patterns": pat_eval["matched_patterns"],
                    "enabled_patterns": pat_eval["enabled_patterns"],
                }
            candidates.append({
                "symbol": code,
                "source": history.get("source", "KIS live REST"),
                "stock_price_type": history.get("stock_price_type", "adjusted"),
                "bars": end + 1,
                "window_start": date.fromisoformat(stock_days[end - LOOKBACK]).isoformat(),
                "fetched_at_utc": history.get("fetched_at_utc"),
                **metrics,
                **({"patterns": pattern_summary} if pattern_summary is not None else {}),
                "forced_exclusions_status": exclusion_status,
                "intraday_snapshot": intraday_quote,
                **({"orderbook_liquidity": orderbook_liq} if include_orderbook else {}),
            })
        except (KeyError, ValueError, TypeError, UnicodeEncodeError, InvalidOperation, ZeroDivisionError) as exc:
            candidates.append({
                "symbol": code,
                "disposition": "unavailable",
                "reasons": [str(exc) or "invalid_history"],
                "forced_exclusions_status": exclusion_status,
                "intraday_snapshot": intraday_quote,
                **({"orderbook_liquidity": orderbook_liq} if include_orderbook else {}),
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
    if prep_pass == "evening_provisional":
        warnings.append("evening_provisional_requires_pre_open_confirmation")
    if include_intraday and any(row["forced_exclusions_status"] == "unavailable" for row in candidates):
        warnings.append("intraday_exclusion_flags_unavailable")
    as_of = clock()
    return {
        "status": "ok" if reference_kospi is not None else "unavailable",
        "as_of": as_of,
        "through_date": through,
        "prep_pass": prep_pass,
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


def _validate_symbol_rows(rows, label, *, expected_role=None, required_fields=()):
    if not isinstance(rows, (list, tuple)):
        raise ValueError(f"{label} must be a list of objects")
    normalized = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("symbol"), str) or not SYMBOL.fullmatch(row["symbol"]):
            raise ValueError(f"{label} entries require a six-digit symbol")
        if "requires_attention" in row and type(row["requires_attention"]) is not bool:
            raise ValueError(f"{label} requires_attention must be a boolean")
        for req_field in required_fields:
            if not _text(row.get(req_field)):
                raise ValueError(f"{label} entries require non-empty {req_field}")
        if expected_role is not None:
            role = row.get("role")
            if role is not None and role != expected_role:
                raise ValueError(f"{label} entries must have role '{expected_role}'")
            normalized.append({**row, "role": expected_role, "requires_attention": row.get("requires_attention", False)})
        else:
            normalized.append(dict(row))
    return normalized


def _validate_technique(technique):
    if technique is None:
        return None
    req_axes = ("family", "reference_zone", "trigger_type", "management")
    if not isinstance(technique, dict) or set(technique) != set(req_axes):
        raise ValueError("entry technique requires family, reference_zone, trigger_type and management")
    if not all(_text(technique.get(axis)) for axis in req_axes):
        raise ValueError("entry technique axes must be non-empty text")
    return {axis: technique[axis].strip() for axis in req_axes}


def _validate_monitoring(monitoring):
    if monitoring is None:
        return None
    if not isinstance(monitoring, dict):
        raise ValueError("monitoring must be an object")
    copied = dict(monitoring)
    if "interval_minutes" in copied:
        iv = copied["interval_minutes"]
        if type(iv) is not int or not 5 <= iv <= 60:
            raise ValueError("monitoring interval_minutes must be an integer in [5, 60]")
    for key in ("afternoon_risk_at", "overnight_risk_at"):
        if key in copied:
            raw = copied[key]
            if not isinstance(raw, str):
                raise ValueError(f"monitoring {key} must be HH:MM")
            parsed_t = clock_time.fromisoformat(raw)
            if parsed_t.tzinfo is not None or parsed_t.second or parsed_t.isoformat(timespec="minutes") != raw:
                raise ValueError(f"monitoring {key} must be HH:MM")
    return copied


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
    candidate=None,
    entry_params=None,
    risk_spec=None,
    holdings=(),
    observe=(),
    excluded=(),
    prohibitions=("계획 밖 추격 매수 금지", "근거 없는 손절 유예 금지"),
    prepared_by="Investment OS AI draft",
    evidence=None,
    mode="forward",
    no_entry_reason=None,
    technique=None,
    opening_confirm_after_minutes=None,
    monitoring=None,
    structural_constraints=None,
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
    validated_monitoring = _validate_monitoring(monitoring)
    if structural_constraints is not None:
        if not isinstance(structural_constraints, (list, tuple)) or not all(
            isinstance(item, (str, dict)) for item in structural_constraints
        ):
            raise ValueError("structural_constraints must be a list of strings or objects")

    holding_rows = _validate_holdings(holdings)
    observe_rows = _validate_symbol_rows(
        observe, "observe", expected_role="observe", required_fields=_FREEZE_BASE_CANDIDATE_FIELDS
    )
    excluded_rows = _validate_symbol_rows(
        excluded, "excluded", expected_role="excluded", required_fields=_FREEZE_BASE_CANDIDATE_FIELDS
    )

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

    # Branch A: entry: null (cash/hold-only plan)
    if candidate is None:
        if entry_params is not None or risk_spec is not None:
            raise ValueError("cash/hold-only plan requires entry_params=None and risk_spec=None when candidate is None")
        if not _text(no_entry_reason):
            raise ValueError("no_entry_reason is required when candidate is None")
        all_candidates = [*observe_rows, *excluded_rows]
        seen_symbols = [row["symbol"] for row in [*holding_rows, *all_candidates]]
        if len(set(seen_symbols)) != len(seen_symbols):
            raise ValueError("a symbol may have only one role in a drafted session plan")
        watchlist_limit = max(len([row for row in all_candidates if row.get("role") != "excluded"]), 1)
        if watchlist_limit > 100:
            raise ValueError("day watchlist exceeds its declared capacity")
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
            "entry": None,
            "no_entry_reason": no_entry_reason,
        }
        if validated_monitoring is not None:
            plan["monitoring"] = validated_monitoring
        if structural_constraints is not None:
            plan["structural_constraints"] = list(structural_constraints)
        json.dumps(plan, allow_nan=False)
        return {
            "status": "draft_unapproved",
            "review_status": "unreviewed",
            "order_authorized": False,
            "execution_mode": "cash_or_holdings_only",
            "sizing": None,
            "plan": plan,
            "needs_cio_approval": [
                "verify_market_permission_and_sector_groups",
                "verify_event_and_disclosure_risk",
                "freeze_linked_scenario_markdown_and_hash",
            ],
        }

    # Branch B: active entry candidate draft
    if market["permission"] in {"denied", "unknown"}:
        raise ValueError("cannot draft an active entry when market permission is denied or unknown")
    if not isinstance(candidate, dict) or not isinstance(candidate.get("symbol"), str) or not SYMBOL.fullmatch(candidate["symbol"]):
        raise ValueError("candidate requires a six-digit symbol")
    for req_field in _FREEZE_ACTIVE_CANDIDATE_FIELDS:
        if not _text(candidate.get(req_field)):
            raise ValueError(f"active candidate missing freeze-required field: {req_field}")
    if market["permission"] == "selective" and candidate["group"] not in market["groups"]:
        raise ValueError("active candidate group is outside selective market groups")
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
    if risk_spec is None:
        raise ValueError("risk_spec is required for an active entry draft")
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
    validated_technique = _validate_technique(entry_params.get("technique", technique))
    settle_mins = entry_params.get("opening_confirm_after_minutes", opening_confirm_after_minutes)
    if settle_mins is not None and (type(settle_mins) is not int or not 1 <= settle_mins <= 30):
        raise ValueError("opening_confirm_after_minutes must be an integer in [1, 30]")

    active_row = {**candidate, "role": "active", "requires_attention": False}
    all_candidates = [active_row, *observe_rows, *excluded_rows]
    seen_symbols = [row["symbol"] for row in [*holding_rows, *all_candidates]]
    if len(set(seen_symbols)) != len(seen_symbols):
        raise ValueError("a symbol may have only one role in a drafted session plan")
    watchlist_limit = max(len([row for row in all_candidates if row.get("role") != "excluded"]), 1)
    if watchlist_limit > 100:
        raise ValueError("day watchlist exceeds its declared capacity")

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
        trigger_dec = Decimal(str(risk_spec["trigger"]))
        if not (Decimal(0) < trigger_dec < Decimal(10**13)):
            raise ValueError("trigger price out of freeze-compatible numeric range")
        trigger_num = int(trigger_dec) if trigger_dec == trigger_dec.to_integral_value() else float(trigger_dec)
        if not numeric(trigger_num) or Decimal(str(trigger_num)) != trigger_dec or not 0 < trigger_num < 10**13:
            raise ValueError("trigger price cannot be represented exactly without Decimal drift")
        confirmation = {
            "basis": "last",
            "op": "ge",
            "price": trigger_num,
        }

    with localcontext(Context(prec=38)):
        conf_dec = Decimal(str(confirmation["price"]))
        protect_dec = Decimal(sizing["risk"]["protect"])
        cap_dec = Decimal(sizing["risk"]["cap"])
        target_dec = Decimal(sizing["risk"]["target"])
        if not (protect_dec < conf_dec <= cap_dec < target_dec):
            raise ValueError("entry confirmation price must satisfy protect < confirmation.price <= cap < target")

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
    if validated_technique is not None:
        entry["technique"] = validated_technique
    if settle_mins is not None:
        entry["opening_confirm_after_minutes"] = settle_mins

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
    if validated_monitoring is not None:
        plan["monitoring"] = validated_monitoring
    if structural_constraints is not None:
        plan["structural_constraints"] = list(structural_constraints)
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
    for key in ("market", "sectors"):
        if key not in spec:
            raise ValueError(f"plan draft missing required field: {key}")
    is_cash_only = ("candidate" in spec and spec["candidate"] is None) or (
        "candidate" not in spec and "no_entry_reason" in spec
    )
    if not is_cash_only:
        for key in ("candidate", "entry_params", "risk_spec"):
            if key not in spec:
                raise ValueError(f"plan draft missing required field: {key}")
    kwargs = {
        "session_info": session_info,
        "market": spec["market"],
        "sectors": spec["sectors"],
        "candidate": spec.get("candidate"),
        "entry_params": spec.get("entry_params"),
        "risk_spec": spec.get("risk_spec"),
        "clock": clock,
    }
    for key in (
        "holdings", "observe", "excluded", "prohibitions", "prepared_by", "evidence", "mode",
        "no_entry_reason", "technique", "opening_confirm_after_minutes", "monitoring", "structural_constraints",
    ):
        if key in spec:
            kwargs[key] = spec[key]
    return build_plan_draft(**kwargs)


def save_prep_artifact(root, day, kind, payload):
    """Persist a precomputed read-only Stage-1 prep JSON artifact for non-blocking gateway access."""
    day_iso = session(day)
    if kind not in _PREP_ARTIFACT_KINDS:
        raise ValueError(f"invalid prep artifact kind: {kind}")
    if not isinstance(payload, dict) or payload.get("order_authorized") is not False:
        raise ValueError("prep artifact requires an object with order_authorized=False")
    json.dumps(payload, allow_nan=False)
    prep_dir = Path(root) / "mnf" / "prep" / day_iso
    with locked(prep_dir):
        target = prep_dir / f"{kind}.json"
        write(target, payload)
    return target


def draft_ir_from_spec(spec):
    """Build and validate a canonical Executable Scenario IR document from a user spec."""
    return scenario_ir.validate_ir(spec)
