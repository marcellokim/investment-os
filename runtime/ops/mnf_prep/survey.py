"""Market and sector breadth survey helpers for MNF Stage-1 preparation."""

from __future__ import annotations

from runtime.core.common import session, timestamp

from datetime import date, timedelta
from decimal import Context, Decimal, InvalidOperation, localcontext
import re

from runtime.core import mnf_rules
from runtime.core.common import SYMBOL, fmt as _fmt, is_vi_active, now, numeric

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
