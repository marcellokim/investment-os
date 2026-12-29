"""Symbol screening helpers using shared VI, liquidity, and structural rules."""

from __future__ import annotations

from decimal import InvalidOperation
from runtime.core import mnf_patterns
from runtime.core.mnf_screen import LOOKBACK, STAGE1_RULE_VERSION, candidate_metrics, market_metrics, parse_min_turnover, validate_daily_csv
from runtime.ops.mnf_prep.survey import _PREP_PASSES

from runtime.core.common import session, timestamp
from runtime.core.mnf_rules import size_long_plan

from datetime import date, timedelta
from decimal import Context, Decimal, localcontext

from runtime.core import krx_market_rules, mnf_rules, mnf_screen, mnf_structure
from runtime.core.common import SYMBOL, fmt as _fmt, is_vi_active, now, numeric
from runtime.ops.mnf_prep.survey import (
    _safe_fetch,
    _nonneg_int,
    _parse_daily_bars,
    _parse_snapshot,
    _resolve_thresholds,
    DISPOSITION_ORDER,
)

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
