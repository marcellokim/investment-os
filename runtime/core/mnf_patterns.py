"""Look-ahead-free MNF 8-pattern (P01-P08), MTF context, 6-axis market & holding lifecycle engine.

Pure Python standard library. Every bar-based function slices strictly `[:end + 1]`
so mutating future bars produces identical output (`order_authorized: False`).
"""

from __future__ import annotations

from datetime import date
from decimal import Context, Decimal, InvalidOperation, ROUND_CEILING, localcontext
from typing import Any

from runtime.core.mnf_rules import classify_exit_priority
from runtime.core.mnf_structure import analyze_daily_structure

PATTERN_IDS = ("P01", "P02", "P03", "P04", "P05", "P06", "P07", "P08")

# Additive mapping from legacy P01..P08 IDs to MNF 33-technique catalog IDs & dedup keys.
P01_P08_TO_TECHNIQUE_MAP: dict[str, dict[str, Any]] = {
    "P01": {"technique_ids": ("T22", "T23"), "dedup_key": "pb_sma20", "family": "pullback"},
    "P02": {"technique_ids": ("T14", "T18", "T24"), "dedup_key": "retest_prior_high", "family": "breakout"},
    "P03": {"technique_ids": ("T25", "T27"), "dedup_key": "pb_resume", "family": "pullback"},
    "P04": {"technique_ids": ("T12", "SWING_SQUEEZE_BREAKOUT"), "dedup_key": "bo_prior_high", "family": "breakout"},
    "P05": {"technique_ids": ("SWING_EARNINGS_PULLBACK", "T22", "T26"), "dedup_key": "sw_earnings_pb", "family": "pullback"},
    "P06": {"technique_ids": ("SWING_SECTOR_ROTATION", "T31", "T32", "T33"), "dedup_key": "sw_sector_rot", "family": "trend_structure"},
    "P07": {"technique_ids": ("SWING_TREND_REVERSAL", "T17"), "dedup_key": "sw_reversal", "family": "trend_structure"},
    "P08": {"technique_ids": ("T14", "T15"), "dedup_key": "bo_box_top", "family": "breakout"},
}

DEFAULT_PATTERN_THRESHOLDS: dict[str, dict[str, str | int]] = {
    "P01": {
        "ma_window": 20,
        "near_ma20_pct": "3.5",
        "max_pullback_pct": "12.0",
        "min_close_pos": "0.55",
    },
    "P02": {
        "box_lookback": 20,
        "max_box_height_pct": "15.0",
        "retest_tolerance_pct": "2.5",
        "min_close_pos": "0.55",
    },
    "P03": {
        "ma_window": 20,
        "max_pullback_pct": "12.0",
        "volume_contract_ratio": "0.80",
        "volume_expand_ratio": "1.20",
        "min_close_pos": "0.55",
    },
    "P04": {
        "resistance_lookback": 20,
        "compression_ratio_max": "0.75",
        "min_close_pos": "0.60",
    },
    "P05": {
        "max_pullback_pct": "12.0",
        "volume_expand_ratio": "1.15",
        "min_close_pos": "0.55",
    },
    "P06": {
        "max_extension_vs_ma20_pct": "10.0",
        "min_rs_pp": "0.0",
    },
    "P07": {
        "prior_downtrend_lookback": 20,
        "reclaim_ma_window": 20,
        "volume_expand_ratio": "1.20",
    },
    "P08": {
        "long_box_lookback": 40,
        "max_long_box_height_pct": "22.0",
        "retest_tolerance_pct": "3.0",
        "volume_expand_ratio": "1.25",
    },
}

DEFAULT_HYBRID_STOP_POLICY: dict[str, Any] = {
    "mode": "hybrid_swing",
    "initial_stop_mode": "INTRADAY",
    "profit_trailing_mode": "CLOSE_CONFIRMED",
    "disaster_stop_mode": "INTRADAY",
    "profit_lock_r": "0.5",
    "allow_scenario_override": True,
}


def _dec(value: Any, field: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{field} cannot be boolean")
    try:
        val = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"invalid decimal for {field}") from exc
    if not val.is_finite():
        raise ValueError(f"{field} must be finite")
    return val


def _opt_dec(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        val = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return val if val.is_finite() else None


def _normalize_bars(bars: list[dict[str, Any]], end: int | None) -> list[dict[str, Any]]:
    if not isinstance(bars, list) or not bars:
        raise ValueError("bars must be a non-empty list of OHLCV dicts")
    if end is None:
        cutoff = len(bars) - 1
    else:
        if type(end) is not int or end < 0 or end >= len(bars):
            raise ValueError("end index out of range")
        cutoff = end
    sliced: list[dict[str, Any]] = []
    for idx in range(cutoff + 1):
        row = bars[idx]
        if not isinstance(row, dict):
            raise ValueError(f"bar[{idx}] must be a dict")
        d = str(row["date"])
        o = _dec(row["open"], f"bar[{idx}].open")
        h = _dec(row["high"], f"bar[{idx}].high")
        low = _dec(row["low"], f"bar[{idx}].low")
        c = _dec(row["close"], f"bar[{idx}].close")
        v = _dec(row["volume"], f"bar[{idx}].volume")
        if min(o, h, low, c) <= 0 or v < 0 or h < max(o, c) or low > min(o, c):
            raise ValueError(f"invalid OHLCV invariants at bar[{idx}]")
        sliced.append({"date": d, "open": o, "high": h, "low": low, "close": c, "volume": v})
    return sliced


def resample_daily_to_weekly(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strictly causal ISO-week OHLCV aggregation over already-sliced bars."""
    if not bars:
        return []
    weekly: list[dict[str, Any]] = []
    cur_key: tuple[int, int] | None = None
    for row in bars:
        d_obj = date.fromisoformat(str(row["date"]))
        iso = d_obj.isocalendar()
        key = (iso.year, iso.week)
        o = _dec(row["open"], "open")
        h = _dec(row["high"], "high")
        low = _dec(row["low"], "low")
        c = _dec(row["close"], "close")
        v = _dec(row["volume"], "volume")
        if key != cur_key:
            weekly.append({
                "week": f"{iso.year}-W{iso.week:02d}",
                "start_date": d_obj.isoformat(),
                "end_date": d_obj.isoformat(),
                "open": o,
                "high": h,
                "low": low,
                "close": c,
                "volume": v,
                "bars": 1,
            })
            cur_key = key
        else:
            bucket = weekly[-1]
            bucket["end_date"] = d_obj.isoformat()
            bucket["high"] = max(bucket["high"], h)
            bucket["low"] = min(bucket["low"], low)
            bucket["close"] = c
            bucket["volume"] += v
            bucket["bars"] += 1
    return weekly


def _parse_csv_to_bars(daily_csv: bytes, end: int) -> list[dict[str, Any]]:
    lines = bytes(daily_csv).splitlines()
    if type(end) is not int or end < 0 or end >= len(lines):
        raise ValueError("end index out of range")
    out: list[dict[str, Any]] = []
    for line in lines[: end + 1]:
        parts = line.decode("ascii").split(",")
        if len(parts) != 6:
            raise ValueError("invalid daily CSV row width")
        out.append({
            "date": parts[0],
            "open": parts[1],
            "high": parts[2],
            "low": parts[3],
            "close": parts[4],
            "volume": parts[5],
        })
    return out


def analyze_mtf_context(
    daily_csv: bytes,
    end: int,
    *,
    intraday_bars: list[dict[str, Any]] | None = None,
    turnover_by_day: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Compute causal 3-role MTF context: weekly bias, daily structure, optional intraday timing."""
    daily_bars = _parse_csv_to_bars(daily_csv, end)
    weekly_bars = resample_daily_to_weekly(daily_bars)
    daily_struct = analyze_daily_structure(daily_csv, end, turnover_by_day=turnover_by_day)

    with localcontext(Context(prec=38)):
        w_closes = [w["close"] for w in weekly_bars]
        w_sma10 = (sum(w_closes[-10:]) / Decimal(10)) if len(w_closes) >= 10 else None
        w_support = min(w["low"] for w in weekly_bars[-4:]) if len(weekly_bars) >= 4 else None
        w_resistance = max(w["high"] for w in weekly_bars[-4:]) if len(weekly_bars) >= 4 else None
        if w_sma10 is None or len(w_closes) < 11:
            weekly_trend = "insufficient"
        else:
            prev_sma10 = sum(w_closes[-11:-1]) / Decimal(10)
            if w_closes[-1] > w_sma10 and w_sma10 >= prev_sma10:
                weekly_trend = "uptrend"
            elif w_closes[-1] < w_sma10 and w_sma10 <= prev_sma10:
                weekly_trend = "downtrend"
            else:
                weekly_trend = "sideways"

        if not intraday_bars:
            intraday_ctx: dict[str, Any] = {
                "status": "daily_confirmed_only",
                "opening_5m_settled": None,
                "above_vwap": None,
                "vwap": None,
                "intraday_volume_pace": None,
            }
        else:
            pv = Decimal(0)
            tot_v = Decimal(0)
            parsed_intra: list[dict[str, Decimal]] = []
            for row in intraday_bars:
                h = _dec(row["high"], "intra.high")
                low = _dec(row["low"], "intra.low")
                c = _dec(row["close"], "intra.close")
                o = _dec(row.get("open", c), "intra.open")
                v = _dec(row["volume"], "intra.volume")
                typ = (h + low + c) / Decimal(3)
                pv += typ * v
                tot_v += v
                parsed_intra.append({"open": o, "high": h, "low": low, "close": c, "volume": v})
            vwap = (pv / tot_v) if tot_v > 0 else None
            first_open = parsed_intra[0]["open"]
            latest_c = parsed_intra[-1]["close"]
            # Consider opening 5m settled if at least 5 bars exist and latest >= opening bar low.
            settled = (latest_c >= parsed_intra[0]["low"] and latest_c >= first_open * Decimal("0.995")) if len(parsed_intra) >= 5 else None
            above_vwap = (latest_c >= vwap) if vwap is not None else None
            avg_v = tot_v / Decimal(len(parsed_intra)) if parsed_intra else Decimal(0)
            pace = (parsed_intra[-1]["volume"] / avg_v) if avg_v > 0 else None
            intraday_ctx = {
                "status": "intraday_available",
                "bars": len(parsed_intra),
                "opening_5m_settled": settled,
                "above_vwap": above_vwap,
                "vwap": f"{vwap:.2f}" if vwap is not None else None,
                "intraday_volume_pace": f"{pace:.2f}" if pace is not None else None,
            }

    return {
        "bars_analyzed": len(daily_bars),
        "weekly": {
            "bars": len(weekly_bars),
            "trend": weekly_trend,
            "sma_10": f"{w_sma10:.2f}" if w_sma10 is not None else None,
            "support": f"{w_support:.2f}" if w_support is not None else None,
            "resistance": f"{w_resistance:.2f}" if w_resistance is not None else None,
        },
        "daily": daily_struct,
        "intraday": intraday_ctx,
        "order_authorized": False,
    }


def _sma(vals: list[Decimal], window: int) -> Decimal | None:
    if len(vals) < window:
        return None
    return sum(vals[-window:]) / Decimal(window)


def _close_pos(bar: dict[str, Any]) -> Decimal | None:
    rng = bar["high"] - bar["low"]
    if rng <= 0:
        return None
    return (bar["close"] - bar["low"]) / rng


def _tr_list(bars: list[dict[str, Any]]) -> list[Decimal]:
    out: list[Decimal] = []
    for idx in range(1, len(bars)):
        out.append(max(
            bars[idx]["high"] - bars[idx]["low"],
            abs(bars[idx]["high"] - bars[idx - 1]["close"]),
            abs(bars[idx]["low"] - bars[idx - 1]["close"]),
        ))
    return out


def _avg_vol(bars: list[dict[str, Any]], start: int, stop: int) -> Decimal | None:
    window = [b["volume"] for b in bars[start:stop]]
    if not window or any(v <= 0 for v in window):
        return None
    return sum(window) / Decimal(len(window))


def _bool_or_none(val: Any) -> bool | None:
    if val is None:
        return None
    return bool(val)


def evaluate_pattern(
    pattern_id: str,
    bars: list[dict[str, Any]],
    *,
    end: int | None = None,
    context: dict[str, Any] | None = None,
    thresholds: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate one MNF pattern (P01-P08) strictly causally at bar index `end`."""
    if pattern_id not in PATTERN_IDS:
        raise ValueError(f"unknown pattern_id: {pattern_id}")
    b = _normalize_bars(bars, end)
    ctx = context if isinstance(context, dict) else {}
    th = {**DEFAULT_PATTERN_THRESHOLDS[pattern_id], **(thresholds or {})}

    closes = [r["close"] for r in b]
    highs = [r["high"] for r in b]
    lows = [r["low"] for r in b]
    latest = b[-1]
    c_pos = _close_pos(latest)

    predicates: dict[str, bool | None]
    invalidation_px: Decimal | None = None

    with localcontext(Context(prec=38)):
        n = len(b)
        sma20 = _sma(closes, 20)
        sma20_prev = _sma(closes[:-5], 20) if n >= 25 else None
        prior_20_avg_vol = _avg_vol(b, max(0, n - 21), n - 1) if n >= 21 else None
        rel_vol = (latest["volume"] / prior_20_avg_vol) if (prior_20_avg_vol and prior_20_avg_vol > 0) else None
        rebound_ok = (latest["close"] > b[-2]["close"] and (c_pos is None or c_pos >= Decimal("0.50"))) if n >= 2 else None

        if pattern_id == "P01":
            near_pct = _dec(th["near_ma20_pct"], "near_ma20_pct")
            max_pb = _dec(th["max_pullback_pct"], "max_pullback_pct")
            min_cp = _dec(th["min_close_pos"], "min_close_pos")
            if n < 25 or sma20 is None or sma20_prev is None:
                predicates = {
                    "prior_uptrend": None,
                    "pullback_orderly": None,
                    "near_ma20": None,
                    "support_confirmed": None,
                    "rebound_confirmed": None,
                }
            else:
                peak_20 = max(highs[-21:-1])
                pb_pct = (peak_20 - min(lows[-5:])) / peak_20 * 100
                dist_ma20_pct = abs(latest["close"] / sma20 - 1) * 100
                predicates = {
                    "prior_uptrend": sma20 > sma20_prev and peak_20 > sma20,
                    "pullback_orderly": pb_pct <= max_pb and min(lows[-5:]) >= sma20 * Decimal("0.96"),
                    "near_ma20": dist_ma20_pct <= near_pct or abs(latest["low"] / sma20 - 1) * 100 <= near_pct,
                    "support_confirmed": latest["close"] >= sma20 and min(lows[-3:]) >= sma20 * Decimal("0.97"),
                    "rebound_confirmed": latest["close"] > b[-2]["close"] and (c_pos is not None and c_pos >= min_cp),
                }
                invalidation_px = min(min(lows[-5:]), sma20 * Decimal("0.97"))

        elif pattern_id == "P02":
            lb = int(th["box_lookback"])
            max_h = _dec(th["max_box_height_pct"], "max_box_height_pct")
            tol = _dec(th["retest_tolerance_pct"], "retest_tolerance_pct") / Decimal(100)
            min_cp = _dec(th["min_close_pos"], "min_close_pos")
            if n < lb + 5:
                predicates = {
                    "box_defined": None,
                    "upside_breakout": None,
                    "retest_hold": None,
                    "rebound_confirmed": None,
                }
            else:
                box_slice_h = highs[-(lb + 5) : -5]
                box_slice_l = lows[-(lb + 5) : -5]
                box_hi = max(box_slice_h)
                box_lo = min(box_slice_l)
                box_height_pct = (box_hi - box_lo) / box_lo * 100
                broke_out = any(c > box_hi for c in closes[-5:-1]) or latest["close"] > box_hi
                retest_ok = min(lows[-4:]) >= box_hi * (Decimal(1) - tol) and latest["close"] >= box_hi
                predicates = {
                    "box_defined": box_height_pct <= max_h,
                    "upside_breakout": broke_out,
                    "retest_hold": retest_ok,
                    "rebound_confirmed": latest["close"] > b[-2]["close"] and (c_pos is not None and c_pos >= min_cp),
                }
                invalidation_px = box_hi * (Decimal(1) - tol)

        elif pattern_id == "P03":
            max_pb = _dec(th["max_pullback_pct"], "max_pullback_pct")
            vol_c = _dec(th["volume_contract_ratio"], "volume_contract_ratio")
            vol_e = _dec(th["volume_expand_ratio"], "volume_expand_ratio")
            min_cp = _dec(th["min_close_pos"], "min_close_pos")
            if n < 25 or sma20 is None or sma20_prev is None or prior_20_avg_vol is None:
                predicates = {
                    "prior_uptrend": None,
                    "pullback_orderly": None,
                    "contracted_volume": None,
                    "support_confirmed": None,
                    "renewed_activity": None,
                    "rebound_confirmed": None,
                }
            else:
                peak_20 = max(highs[-21:-1])
                pb_pct = (peak_20 - min(lows[-5:])) / peak_20 * 100
                pb_avg_vol = _avg_vol(b, n - 5, n - 1)
                contracted = (pb_avg_vol is not None and pb_avg_vol <= prior_20_avg_vol * vol_c)
                renewed = rel_vol is not None and rel_vol >= vol_e
                predicates = {
                    "prior_uptrend": sma20 > sma20_prev,
                    "pullback_orderly": pb_pct <= max_pb,
                    "contracted_volume": contracted,
                    "support_confirmed": min(lows[-3:]) >= min(lows[-10:-3]) * Decimal("0.98"),
                    "renewed_activity": renewed,
                    "rebound_confirmed": latest["close"] > b[-2]["close"] and (c_pos is not None and c_pos >= min_cp),
                }
                invalidation_px = min(lows[-5:])

        elif pattern_id == "P04":
            lb = int(th["resistance_lookback"])
            comp_max = _dec(th["compression_ratio_max"], "compression_ratio_max")
            min_cp = _dec(th["min_close_pos"], "min_close_pos")
            trs = _tr_list(b)
            if n < lb + 5 or len(trs) < 20:
                predicates = {
                    "resistance_defined": None,
                    "compression": None,
                    "higher_or_stable_lows": None,
                    "upside_breakout": None,
                    "follow_through": None,
                }
            else:
                res_level = max(highs[-(lb + 1) : -1])
                atr5 = sum(trs[-5:]) / Decimal(5)
                atr20 = sum(trs[-20:]) / Decimal(20)
                comp_ok = atr20 > 0 and (atr5 / atr20) <= comp_max
                higher_lows = min(lows[-5:]) >= min(lows[-15:-5]) * Decimal("0.99")
                broke = latest["close"] > res_level or (b[-2]["close"] > res_level and latest["close"] > res_level)
                follow = latest["close"] >= b[-2]["close"] and (c_pos is not None and c_pos >= min_cp)
                predicates = {
                    "resistance_defined": res_level > min(lows[-(lb + 1) : -1]),
                    "compression": comp_ok,
                    "higher_or_stable_lows": higher_lows,
                    "upside_breakout": broke,
                    "follow_through": follow,
                }
                invalidation_px = min(lows[-5:])

        elif pattern_id == "P05":
            event_ctx = ctx.get("event")
            max_pb = _dec(th["max_pullback_pct"], "max_pullback_pct")
            vol_e = _dec(th["volume_expand_ratio"], "volume_expand_ratio")
            min_cp = _dec(th["min_close_pos"], "min_close_pos")
            if not isinstance(event_ctx, dict):
                predicates = {
                    "event_verified": None,
                    "prior_positive_response": None,
                    "first_orderly_pullback": None,
                    "support_confirmed": None,
                    "renewed_activity": None,
                }
            else:
                ev_verified = _bool_or_none(event_ctx.get("verified"))
                pos_resp = _bool_or_none(event_ctx.get("positive_response"))
                sup_px = _opt_dec(event_ctx.get("support_price_krw"))
                if n < 6:
                    predicates = {
                        "event_verified": ev_verified,
                        "prior_positive_response": pos_resp,
                        "first_orderly_pullback": None,
                        "support_confirmed": None,
                        "renewed_activity": None,
                    }
                else:
                    peak_5 = max(highs[-6:-1])
                    pb_pct = (peak_5 - min(lows[-4:])) / peak_5 * 100
                    sup_ok = (latest["close"] >= sup_px) if sup_px is not None else (min(lows[-3:]) >= lows[-6])
                    renewed = (rel_vol is not None and rel_vol >= vol_e) if rel_vol is not None else None
                    predicates = {
                        "event_verified": ev_verified,
                        "prior_positive_response": pos_resp,
                        "first_orderly_pullback": pb_pct <= max_pb,
                        "support_confirmed": sup_ok and (c_pos is None or c_pos >= min_cp),
                        "renewed_activity": renewed,
                    }
                    invalidation_px = sup_px if sup_px is not None else min(lows[-4:])

        elif pattern_id == "P06":
            sec_ctx = ctx.get("sector")
            max_ext = _dec(th["max_extension_vs_ma20_pct"], "max_extension_vs_ma20_pct")
            min_rs = _dec(th["min_rs_pp"], "min_rs_pp")
            not_ext = ((latest["close"] / sma20 - 1) * 100 <= max_ext) if sma20 is not None else None
            if not isinstance(sec_ctx, dict):
                predicates = {
                    "leader_persists": None,
                    "broadening_sector": None,
                    "own_relative_strength": None,
                    "entry_not_extended": not_ext,
                }
            else:
                rs_val = _opt_dec(sec_ctx.get("relative_strength_pp"))
                predicates = {
                    "leader_persists": _bool_or_none(sec_ctx.get("leader_persists")),
                    "broadening_sector": _bool_or_none(sec_ctx.get("broadening")),
                    "own_relative_strength": (rs_val > min_rs) if rs_val is not None else None,
                    "entry_not_extended": not_ext,
                }
                invalidation_px = min(lows[-5:]) if n >= 5 else latest["low"]

        elif pattern_id == "P07":
            lb = int(th["prior_downtrend_lookback"])
            vol_e = _dec(th["volume_expand_ratio"], "volume_expand_ratio")
            if n < lb + 5 or sma20 is None:
                predicates = {
                    "downtrend_stalled": None,
                    "higher_low": None,
                    "breakout_or_reclaim": None,
                    "renewed_activity": None,
                }
            else:
                early_low = min(lows[-(lb + 5) : -10]) if n >= lb + 10 else min(lows[:-5])
                recent_low = min(lows[-5:])
                stalled = latest["close"] >= min(closes[-10:]) and b[-1]["close"] > b[-5]["close"]
                higher_low = recent_low > early_low
                reclaim = latest["close"] > sma20 or latest["close"] > max(highs[-10:-1])
                renewed = rel_vol is not None and rel_vol >= vol_e
                predicates = {
                    "downtrend_stalled": stalled,
                    "higher_low": higher_low,
                    "breakout_or_reclaim": reclaim,
                    "renewed_activity": renewed,
                }
                invalidation_px = recent_low

        else:  # P08
            lb = int(th["long_box_lookback"])
            max_h = _dec(th["max_long_box_height_pct"], "max_long_box_height_pct")
            tol = _dec(th["retest_tolerance_pct"], "retest_tolerance_pct") / Decimal(100)
            vol_e = _dec(th["volume_expand_ratio"], "volume_expand_ratio")
            if n < lb + 5:
                predicates = {
                    "long_box_defined": None,
                    "upside_breakout": None,
                    "renewed_activity": None,
                    "retest_hold": None,
                }
            else:
                box_hi = max(highs[-(lb + 5) : -5])
                box_lo = min(lows[-(lb + 5) : -5])
                height_pct = (box_hi - box_lo) / box_lo * 100
                broke = any(c > box_hi for c in closes[-5:])
                renewed = max(b[i]["volume"] for i in range(-5, 0)) >= (prior_20_avg_vol * vol_e) if prior_20_avg_vol else False
                retest = min(lows[-4:]) >= box_hi * (Decimal(1) - tol) and latest["close"] >= box_hi
                predicates = {
                    "long_box_defined": height_pct <= max_h,
                    "upside_breakout": broke,
                    "renewed_activity": renewed,
                    "retest_hold": retest,
                }
                invalidation_px = box_hi * (Decimal(1) - tol)

        # Avoid unused variable lint warnings while retaining rebound check clarity
        _ = rebound_ok

        vals = list(predicates.values())
        unknown = [k for k, v in predicates.items() if v is None]
        matched = all(v is True for v in vals)
        true_count = sum(1 for v in vals if v is True)
        conf = Decimal(true_count) / Decimal(len(vals)) if vals else Decimal(0)

    return {
        "pattern_id": pattern_id,
        "matched": matched,
        "unknown_predicates": unknown,
        "predicates": predicates,
        "invalidation_price_krw": int(invalidation_px) if invalidation_px is not None else None,
        "confidence_score": f"{conf:.2f}",
        "bars_analyzed": len(b),
        "order_authorized": False,
    }


def evaluate_all_patterns(
    bars: list[dict[str, Any]],
    *,
    end: int | None = None,
    enabled_patterns: list[str] | tuple[str, ...] | None = None,
    context: dict[str, Any] | None = None,
    thresholds_by_pattern: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Evaluate all 8 MNF patterns (or declared subset) causally at index `end`."""
    selected = list(PATTERN_IDS if enabled_patterns is None else enabled_patterns)
    for pid in selected:
        if pid not in PATTERN_IDS:
            raise ValueError(f"unknown pattern_id: {pid}")
    th_map = thresholds_by_pattern or {}
    results: dict[str, dict[str, Any]] = {}
    matched_ids: list[str] = []
    for pid in PATTERN_IDS:
        res = evaluate_pattern(pid, bars, end=end, context=context, thresholds=th_map.get(pid))
        res["enabled"] = pid in selected
        results[pid] = res
        if res["enabled"] and res["matched"]:
            matched_ids.append(pid)
    return {
        "enabled_patterns": selected,
        "matched_patterns": matched_ids,
        "patterns": results,
        "order_authorized": False,
    }


def evaluate_market_six_axes(inputs: dict[str, Any]) -> dict[str, Any]:
    """Evaluate MNF 6-axis market permission preserving `None` for any missing axis."""
    if not isinstance(inputs, dict):
        raise ValueError("inputs must be a mapping")
    axes: dict[str, bool | None] = {
        "index_trend": _bool_or_none(inputs.get("index_trend_ok")),
        "market_breadth": _bool_or_none(inputs.get("breadth_ok")),
        "market_turnover": _bool_or_none(inputs.get("turnover_ok")),
        "volatility_vkospi": _bool_or_none(inputs.get("vkospi_ok")),
        "leader_defense": _bool_or_none(inputs.get("leader_defense_ok")),
        "setup_follow_through": _bool_or_none(inputs.get("setup_follow_through_ok")),
    }
    missing = [k for k, v in axes.items() if v is None]
    passed = sum(1 for v in axes.values() if v is True)
    failed = sum(1 for v in axes.values() if v is False)
    if missing:
        suggested = "unknown" if len(missing) >= 3 else ("B" if passed >= 3 and failed <= 1 else "C")
    elif passed >= 5:
        suggested = "A"
    elif passed >= 4:
        suggested = "B"
    elif passed >= 2:
        suggested = "C"
    else:
        suggested = "D"
    return {
        "axes": axes,
        "passed_count": passed,
        "failed_count": failed,
        "missing_axes": missing,
        "suggested_grade": suggested,
        "order_authorized": False,
    }


def evaluate_holding_lifecycle(
    position: dict[str, Any],
    market_state: dict[str, Any],
    *,
    stop_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate hybrid swing stop mode, partial-exit remainder plan, and 5-level exit hierarchy."""
    policy = {**DEFAULT_HYBRID_STOP_POLICY, **(stop_policy or {})}
    qty = position["quantity"]
    if type(qty) is not int or qty <= 0:
        raise ValueError("position.quantity must be a positive integer")
    avg_entry = _dec(position["avg_entry_krw"], "avg_entry_krw")
    stop_px = _dec(position["stop_price_krw"], "stop_price_krw")
    stress_px = _dec(position["stress_exit_krw"], "stress_exit_krw")
    initial_r_unit = _dec(position["initial_r_per_share_krw"], "initial_r_per_share_krw")
    if initial_r_unit <= 0:
        raise ValueError("initial_r_per_share_krw must be positive")

    cur_px = _dec(market_state["current_price_krw"], "current_price_krw")
    confirmed_close = _opt_dec(market_state.get("confirmed_close_krw"))
    is_intraday = bool(market_state.get("is_intraday", True))

    with localcontext(Context(prec=38)):
        current_r = (cur_px - avg_entry) / initial_r_unit
        profit_lock_r = _dec(policy["profit_lock_r"], "profit_lock_r")
        in_profit_lock = (current_r >= profit_lock_r) or bool(position.get("trailing_active", False))

        if policy["mode"] == "intraday":
            active_stop_mode = "INTRADAY"
        elif policy["mode"] == "close_confirmed":
            active_stop_mode = "CLOSE_CONFIRMED"
        else:
            active_stop_mode = policy["profit_trailing_mode"] if in_profit_lock else policy["initial_stop_mode"]

        disaster_broken = cur_px <= stress_px
        intraday_stop_hit = cur_px <= stop_px
        close_stop_hit = confirmed_close is not None and confirmed_close <= stop_px
        structure_broken = disaster_broken or (
            intraday_stop_hit if active_stop_mode == "INTRADAY" else close_stop_hit
        )

    exit_class = classify_exit_priority({
        "structure_broken": structure_broken,
        "market_damaged": market_state.get("market_damaged", False),
        "sector_damaged": market_state.get("sector_damaged", False),
        "leader_broken": market_state.get("leader_broken", False),
        "uncontrollable_event": market_state.get("uncontrollable_event", False),
        "time_stop_due": market_state.get("time_stop_due", False),
        "relative_strength_lost": market_state.get("relative_strength_lost", False),
        "target_reached": market_state.get("target_reached", False),
        "overheated": market_state.get("overheated", False),
    })

    partial_qty = int(position.get("partial_exit_qty", 0))
    remainder_plan = None
    if partial_qty > 0 and partial_qty < qty:
        rem_qty = qty - partial_qty
        # Never loosen stop below prior stop or entry once partial profit taken.
        next_stop = max(stop_px, avg_entry) if in_profit_lock else stop_px
        remainder_plan = {
            "remaining_quantity": rem_qty,
            "next_stop_price_krw": int(next_stop),
            "next_stop_mode": policy["profit_trailing_mode"] if in_profit_lock else active_stop_mode,
            "refresh_reaction_deadline": True,
        }

    if disaster_broken:
        decision = "DISASTER_EXIT_REVIEW"
    elif exit_class["priority"] in (1, 2, 3):
        decision = "EXIT_REVIEW"
    elif exit_class["priority"] == 4:
        decision = "REDUCE_REVIEW"
    elif exit_class["priority"] == 5:
        decision = "TAKE_PROFIT_REVIEW"
    elif intraday_stop_hit and active_stop_mode == "CLOSE_CONFIRMED" and is_intraday:
        decision = "HOLD_WAIT_CLOSE_CONFIRM"
    else:
        decision = "KEEP_REVIEW"

    return {
        "symbol": position.get("symbol"),
        "decision": decision,
        "current_r": f"{current_r:.2f}",
        "in_profit_lock": in_profit_lock,
        "active_stop_mode": active_stop_mode,
        "disaster_stop_mode": "INTRADAY",
        "disaster_broken": disaster_broken,
        "structure_broken": structure_broken,
        "exit_priority": exit_class,
        "partial_remainder_plan": remainder_plan,
        "order_authorized": False,
    }


def build_event_gap_options(
    position: dict[str, Any],
    event_info: dict[str, Any],
    *,
    equity_krw: int,
    risk_per_trade_pct: Decimal | str = Decimal("1.50"),
) -> dict[str, Any]:
    """Build 2 CIO options (`reduce_to_1r_gap_cap` vs `hold_full`) for earnings/major event gaps.

    Never auto-liquidates; supplies quantitative cushion, historical gap stats, and counter-evidence.
    """
    if type(equity_krw) is not int or equity_krw <= 0:
        raise ValueError("equity_krw must be a positive integer")
    qty = position["quantity"]
    if type(qty) is not int or qty <= 0:
        raise ValueError("position.quantity must be a positive integer")
    cur_px = _dec(position["current_price_krw"], "current_price_krw")
    avg_entry = _dec(position["avg_entry_krw"], "avg_entry_krw")
    initial_r_unit = _dec(position["initial_r_per_share_krw"], "initial_r_per_share_krw")
    risk_pct = _dec(risk_per_trade_pct, "risk_per_trade_pct")
    gap_pct = _dec(event_info["expected_adverse_gap_pct"], "expected_adverse_gap_pct")
    if gap_pct <= 0:
        raise ValueError("expected_adverse_gap_pct must be positive")

    with localcontext(Context(prec=38)):
        one_r_krw = int((Decimal(equity_krw) * risk_pct / Decimal(100)).to_integral_value(rounding=ROUND_CEILING))
        unrealized_r = (cur_px - avg_entry) / initial_r_unit
        profit_cushion_krw = max(Decimal(0), (cur_px - avg_entry) * Decimal(qty))
        per_share_gap_loss = cur_px * gap_pct / Decimal(100)
        full_gap_loss_krw = int((per_share_gap_loss * Decimal(qty)).to_integral_value(rounding=ROUND_CEILING))
        net_gap_after_cushion = max(0, full_gap_loss_krw - int(profit_cushion_krw))
        exceeds_1r = net_gap_after_cushion > one_r_krw

        max_loss_total = Decimal(one_r_krw) + profit_cushion_krw
        safe_keep_qty = min(qty, int(max_loss_total // per_share_gap_loss)) if per_share_gap_loss > 0 else qty
        trim_qty = max(0, qty - safe_keep_qty)

    evidence = {
        "event_type": event_info.get("event_type", "earnings_or_disclosure"),
        "event_date": event_info.get("event_date"),
        "current_r_cushion": f"{unrealized_r:.2f}",
        "profit_cushion_krw": int(profit_cushion_krw),
        "one_r_budget_krw": one_r_krw,
        "expected_adverse_gap_pct": f"{gap_pct:.2f}",
        "full_gap_loss_krw": full_gap_loss_krw,
        "net_gap_loss_after_cushion_krw": net_gap_after_cushion,
        "exceeds_1r_budget": exceeds_1r,
        "historical_avg_gap_pct": event_info.get("historical_avg_gap_pct"),
        "disclosure_summary": event_info.get("disclosure_summary"),
        "flow_summary": event_info.get("flow_summary"),
        "counter_evidence": event_info.get("counter_evidence"),
    }

    return {
        "symbol": position.get("symbol"),
        "decision_required": True,
        "auto_action": None,
        "default_if_unanswered": "keep_existing_protection_and_alert",
        "evidence": evidence,
        "options": [
            {
                "option_id": "reduce_to_1r_gap_cap",
                "label": "예상 갭 손실이 1R 이내에 들도록 일부 축소",
                "trim_quantity": trim_qty,
                "keep_quantity": safe_keep_qty,
                "expected_net_gap_loss_krw": max(
                    0,
                    int((per_share_gap_loss * Decimal(safe_keep_qty)).to_integral_value(rounding=ROUND_CEILING))
                    - int(profit_cushion_krw * Decimal(safe_keep_qty) / Decimal(qty)),
                ),
                "pros": "최악 갭 하락 시에도 계좌 손실을 1R 한도 내로 통제",
                "cons": "예상 밖 호재 갭상승 시 수익 규모 축소",
            },
            {
                "option_id": "hold_full",
                "label": "전량 유지 (수익 쿠션·비상 손절선 감수)",
                "trim_quantity": 0,
                "keep_quantity": qty,
                "expected_net_gap_loss_krw": net_gap_after_cushion,
                "pros": "추세·호재 갭상승 수익 극대화",
                "cons": "하방 갭 발생 시 계획 1R 초과 손실 가능(비상 손절선 갭 슬리피지 위험)",
            },
        ],
        "order_authorized": False,
    }
