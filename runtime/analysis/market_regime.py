"""MNF Market & Macro Regime Engine (`MNF-MKT-001~035`), pure Python 3.12 stdlib.

Implements:
- 2-axis separation: `MacroAssetCycleState` × `TacticalMarketRegimeState` (`MNF-MKT-001`)
- Fixed 7-step macro packet with explicit missing fields (`MNF-MKT-002`, `020~027`)
- Chart-Last 5-step tactical gate (`MNF-MKT-003`)
- 6 structure axes + 8-class regime taxonomy + 3 top buckets (`MNF-MKT-004~010`)
- Multi-day state transition `D1 → D2 → D3+` (`MNF-MKT-011`)
- 2-fail breakout lock (`MNF-MKT-012`), opening-fade lock (`MNF-MKT-013`),
  2-day leader rotation lock (`MNF-MKT-014`)
- Theme 4-stage lifecycle (`EMERGENCE` / `DIFFUSION` / `OVERHEAT` / `EXHAUSTION`)
- Korea external transmission & mega-cap/semiconductor index illusion check (`MNF-MKT-026`)
- Fail-closed `REPORT_ONLY` gating until promoted in `calibrated_registry.json`.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from runtime.analysis.params import is_feature_promoted, load_calibrated_registry
from runtime.analysis.pit_reader import load_market_inputs_as_of, open_readonly
from runtime.analysis.schema import AnalysisEnvelope, make_unknown_envelope

SEOUL = ZoneInfo("Asia/Seoul")

MACRO_CYCLE_STATES = (
    "EXPANSION",
    "LATE_CYCLE_OVERHEAT",
    "SLOWDOWN",
    "RECESSION_STRESS",
    "UNKNOWN",
)
TACTICAL_REGIME_8 = (
    "STRONG_DIFFUSION_BULL",
    "WEAK_BULL",
    "INDEX_CONCENTRATED_ILLUSION",
    "SIDEWAYS_CHOP",
    "WEAK_CORRECTION_BEAR",
    "CAPITULATION_BEAR",
    "POST_CRASH_RECOVERY_DAY1",
    "CHAOTIC_ROTATION",
)
TOP_BUCKETS = ("BULL_TREND", "SIDEWAYS_RANGE", "BEAR_DEFENSIVE")
ALIGNMENT_STATES = (
    "ALIGNED_BULL",
    "COUNTER_TREND_PULLBACK",
    "LATE_OVERHEAT_DIVERGENCE",
    "ALIGNED_BEAR",
    "TRANSITION_NEUTRAL",
    "UNKNOWN",
)
TRANSITION_STAGES = (
    "D1_BOUNCE_OBSERVATION",
    "D2_FOLLOWTHROUGH_CHECK",
    "D3_PLUS_CONFIRMED_SHIFT",
    "NONE",
)
THEME_STAGES = ("EMERGENCE", "DIFFUSION", "OVERHEAT", "EXHAUSTION", "UNKNOWN")

_REQUIRED_MACRO_SERIES = (
    "DGS10",
    "DGS2",
    "T10Y2Y",
    "DTWEXBGS",
    "VIXCLS",
    "BAMLC0A0CM",
    "CPIAUCSL",
    "UNRATE",
    "ECOS_BASE_RATE",
    "ECOS_KTB3Y",
    "ECOS_KTB10Y",
    "ECOS_USDKRW",
    "ECOS_CPI",
    "ECOS_M2",
)


def _now_kst() -> str:
    return datetime.now(SEOUL).isoformat()


def _val(macro_obs: dict[str, Any], series_id: str) -> float | None:
    entry = macro_obs.get(series_id)
    if isinstance(entry, dict) and entry.get("value") is not None:
        return float(entry["value"])
    return None


def _chg(macro_obs: dict[str, Any], series_id: str, which: str = "prior_60d") -> float | None:
    entry = macro_obs.get(series_id)
    if not isinstance(entry, dict) or entry.get("value") is None:
        return None
    prior = entry.get(which)
    if isinstance(prior, dict) and prior.get("value") is not None:
        return float(entry["value"]) - float(prior["value"])
    return None


def _pct_chg(macro_obs: dict[str, Any], series_id: str, which: str = "prior_365d") -> float | None:
    entry = macro_obs.get(series_id)
    if not isinstance(entry, dict) or entry.get("value") is None:
        return None
    prior = entry.get(which)
    if isinstance(prior, dict) and prior.get("value") not in (None, 0):
        return (float(entry["value"]) / float(prior["value"]) - 1.0) * 100.0
    return None


def _sma(closes: list[float], n: int) -> float | None:
    if len(closes) < n or n <= 0:
        return None
    return sum(closes[-n:]) / n


def _index_stats(bars: list[dict[str, Any]] | None) -> dict[str, Any]:
    if not bars:
        return {"present": False, "close": None, "ret_1d_pct": None, "ret_5d_pct": None, "above_sma20": None, "above_sma60": None}
    closes = [float(b["close"]) for b in bars if b.get("close") is not None and float(b["close"]) > 0]
    if not closes:
        return {"present": False, "close": None, "ret_1d_pct": None, "ret_5d_pct": None, "above_sma20": None, "above_sma60": None}
    last = closes[-1]
    sma20 = _sma(closes, 20)
    sma60 = _sma(closes, 60)
    ret_1d = ((last / closes[-2]) - 1.0) * 100.0 if len(closes) >= 2 else None
    ret_5d = ((last / closes[-6]) - 1.0) * 100.0 if len(closes) >= 6 else None
    return {
        "present": True,
        "day": bars[-1].get("day"),
        "close": round(last, 4),
        "ret_1d_pct": round(ret_1d, 3) if ret_1d is not None else None,
        "ret_5d_pct": round(ret_5d, 3) if ret_5d is not None else None,
        "sma20": round(sma20, 4) if sma20 is not None else None,
        "sma60": round(sma60, 4) if sma60 is not None else None,
        "above_sma20": (last >= sma20) if sma20 is not None else None,
        "above_sma60": (last >= sma60) if sma60 is not None else None,
        "sma20_ge_sma60": (sma20 >= sma60) if (sma20 is not None and sma60 is not None) else None,
    }


def evaluate_macro_7step_packet(macro_obs: dict[str, Any], *, data_cutoff: str) -> dict[str, Any]:
    """Build fixed 7-step top-down macro packet (`MNF-MKT-002`, `020~027`)."""
    missing = [f"macro:{sid}" for sid in _REQUIRED_MACRO_SERIES if _val(macro_obs, sid) is None]

    # Step 1: Growth direction (rate of change via UNRATE & credit spread)
    unrate = _val(macro_obs, "UNRATE")
    unrate_chg = _chg(macro_obs, "UNRATE", "prior_365d")
    if unrate is None:
        growth_state = "UNKNOWN"
    elif unrate_chg is not None and unrate_chg >= 0.5:
        growth_state = "DECELERATING"
    elif unrate <= 4.3:
        growth_state = "EXPANSIVE"
    else:
        growth_state = "MODERATING"

    # Step 2: Inflation driver & persistence (US CPI + Korea CPI YoY)
    us_cpi_yoy = _pct_chg(macro_obs, "CPIAUCSL", "prior_365d")
    kr_cpi_yoy = _pct_chg(macro_obs, "ECOS_CPI", "prior_365d")
    if us_cpi_yoy is None and kr_cpi_yoy is None:
        inflation_state = "UNKNOWN"
    else:
        ref = us_cpi_yoy if us_cpi_yoy is not None else kr_cpi_yoy
        if ref is not None and ref >= 3.5:
            inflation_state = "HOT"
        elif ref is not None and ref >= 2.0:
            inflation_state = "STICKY_MODERATE"
        else:
            inflation_state = "COOLING"

    # Step 3: Rates, curve & US-KR yield differential
    dgs10 = _val(macro_obs, "DGS10")
    dgs2 = _val(macro_obs, "DGS2")
    t10y2y = _val(macro_obs, "T10Y2Y")
    if t10y2y is None and dgs10 is not None and dgs2 is not None:
        t10y2y = round(dgs10 - dgs2, 4)
    ktb3y = _val(macro_obs, "ECOS_KTB3Y")
    ktb10y = _val(macro_obs, "ECOS_KTB10Y")
    bok_rate = _val(macro_obs, "ECOS_BASE_RATE")
    us_kr_10y_spread = round(dgs10 - ktb10y, 4) if (dgs10 is not None and ktb10y is not None) else None
    curve_state = "UNKNOWN" if t10y2y is None else ("INVERTED" if t10y2y < 0 else ("STEEP" if t10y2y >= 0.75 else "FLAT_POSITIVE"))

    # Step 4: Dollar / FX flow pressure
    dxy = _val(macro_obs, "DTWEXBGS")
    dxy_chg60 = _chg(macro_obs, "DTWEXBGS", "prior_60d")
    usdkrw = _val(macro_obs, "ECOS_USDKRW")
    usdkrw_chg60 = _chg(macro_obs, "ECOS_USDKRW", "prior_60d")
    if dxy_chg60 is None and usdkrw_chg60 is None:
        fx_pressure = "UNKNOWN"
    elif (dxy_chg60 is not None and dxy_chg60 > 3.0) or (usdkrw_chg60 is not None and usdkrw_chg60 > 40.0):
        fx_pressure = "USD_STRENGTH_HEADWIND"
    elif (dxy_chg60 is not None and dxy_chg60 < -2.0) or (usdkrw_chg60 is not None and usdkrw_chg60 < -30.0):
        fx_pressure = "KRW_TAILWIND"
    else:
        fx_pressure = "NEUTRAL"

    # Step 5: Liquidity & credit stress
    vix = _val(macro_obs, "VIXCLS")
    ig_oas = _val(macro_obs, "BAMLC0A0CM")
    sofr = _val(macro_obs, "SOFR") or _val(macro_obs, "FEDFUNDS")
    kr_m2_yoy = _pct_chg(macro_obs, "ECOS_M2", "prior_365d")
    stress_flags: list[str] = []
    if vix is not None and vix >= 28.0:
        stress_flags.append("high_vix")
    elif vix is not None and vix >= 20.0:
        stress_flags.append("elevated_vix")
    if ig_oas is not None and ig_oas >= 1.50:
        stress_flags.append("widened_credit_spread")
    if t10y2y is not None and t10y2y < 0:
        stress_flags.append("inverted_us_curve")
    if fx_pressure == "USD_STRENGTH_HEADWIND":
        stress_flags.append("fx_headwind")

    # Step 6: Favored style / sector hint (qualitative report aid)
    if "high_vix" in stress_flags or "widened_credit_spread" in stress_flags:
        favored_style = "DEFENSIVE_CASH_QUALITY"
    elif growth_state == "EXPANSIVE" and inflation_state in {"COOLING", "STICKY_MODERATE"}:
        favored_style = "GROWTH_CYCLICAL_LEADERS"
    elif inflation_state == "HOT":
        favored_style = "REAL_ASSETS_VALUE_PRICING_POWER"
    else:
        favored_style = "SELECTIVE_EARNINGS_QUALITY"

    # Step 7: MacroAssetCycleState
    core_present = any(x is not None for x in (vix, dgs10, unrate, us_cpi_yoy, ktb10y))
    if not core_present:
        macro_cycle = "UNKNOWN"
    elif ("high_vix" in stress_flags and "widened_credit_spread" in stress_flags) or (
        growth_state == "DECELERATING" and "elevated_vix" in stress_flags
    ):
        macro_cycle = "RECESSION_STRESS"
    elif inflation_state == "HOT" and (dgs10 is not None and dgs10 >= 4.25):
        macro_cycle = "LATE_CYCLE_OVERHEAT"
    elif growth_state == "DECELERATING" or "inverted_us_curve" in stress_flags:
        macro_cycle = "SLOWDOWN"
    else:
        macro_cycle = "EXPANSION"

    return {
        "data_cutoff": data_cutoff,
        "steps": {
            "1_growth_direction": {"state": growth_state, "unrate": unrate, "unrate_yoy_chg": round(unrate_chg, 3) if unrate_chg is not None else None},
            "2_inflation_driver": {
                "state": inflation_state,
                "us_cpi_yoy_pct": round(us_cpi_yoy, 2) if us_cpi_yoy is not None else None,
                "kr_cpi_yoy_pct": round(kr_cpi_yoy, 2) if kr_cpi_yoy is not None else None,
            },
            "3_rates_and_curve": {
                "curve_state": curve_state,
                "dgs10": dgs10,
                "dgs2": dgs2,
                "t10y2y": t10y2y,
                "ecos_base_rate": bok_rate,
                "ecos_ktb3y": ktb3y,
                "ecos_ktb10y": ktb10y,
                "us_kr_10y_spread_pp": us_kr_10y_spread,
            },
            "4_fx_and_flows": {
                "pressure": fx_pressure,
                "dtwexbgs": dxy,
                "dtwexbgs_60d_chg": round(dxy_chg60, 3) if dxy_chg60 is not None else None,
                "ecos_usdkrw": usdkrw,
                "ecos_usdkrw_60d_chg": round(usdkrw_chg60, 2) if usdkrw_chg60 is not None else None,
            },
            "5_liquidity_and_credit": {
                "vix": vix,
                "ig_oas": ig_oas,
                "sofr_or_fedfunds": sofr,
                "ecos_m2_yoy_pct": round(kr_m2_yoy, 2) if kr_m2_yoy is not None else None,
                "stress_flags": stress_flags,
            },
            "6_favored_style_sector": favored_style,
            "7_macro_cycle_state": macro_cycle,
        },
        "macro_cycle_state": macro_cycle,
        "stress_flags": stress_flags,
        "missing_fields": missing,
    }


def evaluate_korea_external_transmission(
    indices: dict[str, list[dict[str, Any]]],
    macro_obs: dict[str, Any],
    *,
    latest_breadth_ratio: float | None = None,
    top10_turnover_share: float | None = None,
) -> dict[str, Any]:
    """Evaluate US/semiconductor transmission and mega-cap index distortion (`MNF-MKT-026`)."""
    ks11 = _index_stats(indices.get("KS11"))
    kq11 = _index_stats(indices.get("KQ11"))
    us500 = _index_stats(indices.get("US500"))
    ixic = _index_stats(indices.get("IXIC"))
    soxx = _index_stats(indices.get("SOXX"))

    ks11_up = (ks11.get("ret_1d_pct") or 0.0) > 0.25
    index_illusion = bool(
        ks11_up and latest_breadth_ratio is not None and latest_breadth_ratio < 0.45
    )
    high_concentration = bool(top10_turnover_share is not None and top10_turnover_share >= 0.35)
    us_risk_off = bool(
        (us500.get("above_sma20") is False and ixic.get("above_sma20") is False)
        or (soxx.get("ret_5d_pct") is not None and soxx["ret_5d_pct"] <= -5.0)
    )
    return {
        "indices": {
            "KS11": ks11,
            "KQ11": kq11,
            "US500": us500,
            "IXIC": ixic,
            "SOXX": soxx,
        },
        "us_kr_10y_spread_pp": (
            round(_val(macro_obs, "DGS10") - _val(macro_obs, "ECOS_KTB10Y"), 4)
            if (_val(macro_obs, "DGS10") is not None and _val(macro_obs, "ECOS_KTB10Y") is not None)
            else None
        ),
        "us_risk_off": us_risk_off,
        "index_concentrated_illusion": index_illusion,
        "high_top10_turnover_concentration": high_concentration,
        "top10_turnover_share": round(top10_turnover_share, 4) if top10_turnover_share is not None else None,
    }


def _compute_leader_rotation_days(sector_leaders_history: list[dict[str, Any]]) -> int:
    """Count consecutive recent sessions where the #1 turnover sector changed (`MNF-MKT-014`)."""
    top_names: list[str] = []
    for entry in sector_leaders_history:
        tops = entry.get("top_sectors") or []
        if tops and isinstance(tops[0], dict) and tops[0].get("sector_name"):
            top_names.append(str(tops[0]["sector_name"]))
    if len(top_names) < 2:
        return 0
    switches = 0
    for i in range(len(top_names) - 1, 0, -1):
        if top_names[i] != top_names[i - 1]:
            switches += 1
        else:
            break
    return switches


def _evaluate_theme_stage(
    sector_leaders_history: list[dict[str, Any]],
    latest_breadth_ratio: float | None,
    turnover_ratio: float | None,
) -> str:
    if not sector_leaders_history:
        return "UNKNOWN"
    switches = _compute_leader_rotation_days(sector_leaders_history)
    if switches >= 2:
        return "EXHAUSTION"
    if turnover_ratio is not None and turnover_ratio >= 1.6 and (latest_breadth_ratio is not None and latest_breadth_ratio < 0.48):
        return "OVERHEAT"
    if turnover_ratio is not None and turnover_ratio >= 1.15 and (latest_breadth_ratio is not None and latest_breadth_ratio >= 0.55):
        return "DIFFUSION"
    return "EMERGENCE"


def evaluate_tactical_6axis_and_8class(
    market_data: dict[str, Any],
    *,
    state_history: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate 6 structure axes, 8-class regime, Chart-Last gate, and behavioral locks (`MNF-MKT-003~016`)."""
    hist = state_history if isinstance(state_history, dict) else {}
    indices = market_data.get("indices") or {}
    breadth_series = market_data.get("breadth_series") or []
    sector_hist = market_data.get("sector_leaders_history") or []

    ks11 = _index_stats(indices.get("KS11"))
    kq11 = _index_stats(indices.get("KQ11"))
    latest_b = breadth_series[-1] if breadth_series else {}
    latest_ratio = latest_b.get("breadth_ratio")
    top10_share = latest_b.get("top10_turnover_share")
    latest_to = float(latest_b["total_turnover_krw"]) if latest_b.get("total_turnover_krw") is not None else None
    hist_tos = [float(x["total_turnover_krw"]) for x in breadth_series[:-1] if x.get("total_turnover_krw")]
    avg_to = (sum(hist_tos) / len(hist_tos)) if hist_tos else None
    turnover_ratio = (latest_to / avg_to) if (latest_to is not None and avg_to and avg_to > 0) else None

    # 6 structure axes (MNF-MKT-004)
    axis1_index_rhythm = (
        "UP" if (ks11.get("above_sma20") is True and ks11.get("sma20_ge_sma60") is True)
        else "DOWN" if (ks11.get("above_sma20") is False and ks11.get("above_sma60") is False)
        else "MIXED"
    )
    axis2_breadth = (
        "UNKNOWN" if latest_ratio is None
        else "STRONG" if latest_ratio >= 0.58
        else "WEAK" if latest_ratio <= 0.40
        else "NEUTRAL"
    )
    rotation_days = int(hist.get("leader_sector_rotation_days", _compute_leader_rotation_days(sector_hist)))
    axis3_sector_persistence = "UNSTABLE" if rotation_days >= 2 else ("STABLE" if sector_hist else "UNKNOWN")
    axis4_leader_retention = (
        "HOLDING" if (axis3_sector_persistence == "STABLE" and (kq11.get("ret_1d_pct") or 0.0) >= 0.0)
        else "FADING" if (kq11.get("ret_1d_pct") or 0.0) <= -1.2
        else "NEUTRAL"
    )
    axis5_turnover = (
        "UNKNOWN" if turnover_ratio is None
        else "EXPANDING" if turnover_ratio >= 1.15
        else "DRYING" if turnover_ratio <= 0.80
        else "NORMAL"
    )
    breakout_fail_count = int(hist.get("breakout_fail_count", 0))
    consec_breakout_success = int(hist.get("consecutive_breakout_success_days", 0))
    opening_fade_repeats = int(hist.get("opening_fade_repeats", 0))
    breakout_lock_active = breakout_fail_count >= 2 and consec_breakout_success < 2
    leader_rotation_lock_active = rotation_days >= 2
    opening_fade_lock_active = opening_fade_repeats >= 2
    axis6_breakout_health = "LOCKED" if breakout_lock_active else ("HEALTHY" if consec_breakout_success >= 2 else "NEUTRAL")

    # Multi-day transition stage D1 -> D2 -> D3+ (MNF-MKT-011)
    bounce_days = int(hist.get("bounce_days_since_low", 0))
    if bounce_days == 0 and axis1_index_rhythm == "DOWN" and (ks11.get("ret_1d_pct") or 0.0) >= 1.5 and (latest_ratio or 0.0) >= 0.60:
        transition_stage = "D1_BOUNCE_OBSERVATION"
    elif bounce_days == 1:
        transition_stage = "D1_BOUNCE_OBSERVATION"
    elif bounce_days == 2:
        transition_stage = "D2_FOLLOWTHROUGH_CHECK"
    elif bounce_days >= 3:
        transition_stage = "D3_PLUS_CONFIRMED_SHIFT"
    else:
        transition_stage = "NONE"

    # 8-class regime taxonomy (MNF-MKT-005)
    index_up_1d = (ks11.get("ret_1d_pct") or 0.0) > 0.25
    if not ks11.get("present"):
        tactical_regime = "SIDEWAYS_CHOP"
    elif (ks11.get("ret_1d_pct") or 0.0) <= -3.0 and (latest_ratio is None or latest_ratio <= 0.25):
        tactical_regime = "CAPITULATION_BEAR"
    elif transition_stage == "D1_BOUNCE_OBSERVATION":
        tactical_regime = "POST_CRASH_RECOVERY_DAY1"
    elif leader_rotation_lock_active:
        tactical_regime = "CHAOTIC_ROTATION"
    elif axis1_index_rhythm == "UP" and axis2_breadth == "STRONG" and axis5_turnover == "EXPANDING" and not breakout_lock_active:
        tactical_regime = "STRONG_DIFFUSION_BULL"
    elif index_up_1d and latest_ratio is not None and latest_ratio < 0.45:
        tactical_regime = "INDEX_CONCENTRATED_ILLUSION"
    elif axis1_index_rhythm == "UP" and axis2_breadth != "WEAK":
        tactical_regime = "WEAK_BULL"
    elif axis1_index_rhythm == "DOWN":
        tactical_regime = "WEAK_CORRECTION_BEAR"
    else:
        tactical_regime = "SIDEWAYS_CHOP"

    if tactical_regime in {"STRONG_DIFFUSION_BULL", "WEAK_BULL"}:
        top_bucket = "BULL_TREND"
    elif tactical_regime in {"WEAK_CORRECTION_BEAR", "CAPITULATION_BEAR"}:
        top_bucket = "BEAR_DEFENSIVE"
    else:
        top_bucket = "SIDEWAYS_RANGE"

    # Chart-Last 5-step tactical gate (MNF-MKT-003)
    gate_steps = {
        "1_index_direction": axis1_index_rhythm == "UP" or (axis1_index_rhythm == "MIXED" and (ks11.get("above_sma20") is True)),
        "2_turnover_flow": axis5_turnover in {"EXPANDING", "NORMAL"},
        "3_sector_persistence": not leader_rotation_lock_active and axis3_sector_persistence == "STABLE",
        "4_leader_retention": axis4_leader_retention in {"HOLDING", "NEUTRAL"} and not breakout_lock_active,
    }
    chart_entry_gate_open = all(gate_steps.values()) and transition_stage != "D1_BOUNCE_OBSERVATION"
    gate_steps["5_chart_entry_allowed"] = chart_entry_gate_open

    locks: list[str] = []
    if breakout_lock_active:
        locks.append("BREAKOUT_2FAIL_LOCK")
    if leader_rotation_lock_active:
        locks.append("LEADER_ROTATION_2DAY_LOCK")
    if opening_fade_lock_active:
        locks.append("OPENING_FADE_30M_LOCK")
    if transition_stage == "D1_BOUNCE_OBSERVATION":
        locks.append("DAY1_BOUNCE_WAIT")

    theme_stage = _evaluate_theme_stage(sector_hist, latest_ratio, turnover_ratio)

    return {
        "tactical_regime": tactical_regime,
        "top_bucket": top_bucket,
        "transition_stage": transition_stage,
        "theme_stage": theme_stage,
        "six_axes": {
            "1_index_rhythm": axis1_index_rhythm,
            "2_breadth_feel": axis2_breadth,
            "3_sector_persistence": axis3_sector_persistence,
            "4_leader_retention": axis4_leader_retention,
            "5_turnover_flow": axis5_turnover,
            "6_breakout_health": axis6_breakout_health,
        },
        "chart_last_5step_gate": gate_steps,
        "chart_entry_gate_open": chart_entry_gate_open,
        "active_locks": locks,
        "metrics": {
            "latest_breadth_ratio": round(latest_ratio, 4) if latest_ratio is not None else None,
            "turnover_ratio_vs_20d": round(turnover_ratio, 3) if turnover_ratio is not None else None,
            "top10_turnover_share": round(top10_share, 4) if top10_share is not None else None,
            "leader_sector_rotation_days": rotation_days,
            "breakout_fail_count": breakout_fail_count,
            "consecutive_breakout_success_days": consec_breakout_success,
            "opening_fade_repeats": opening_fade_repeats,
        },
        "latest_top_sectors": (sector_hist[-1].get("top_sectors") if sector_hist else []),
    }


def _align_two_axes(macro_cycle: str, top_bucket: str, tactical_regime: str) -> str:
    if macro_cycle == "UNKNOWN":
        return "UNKNOWN"
    if macro_cycle == "EXPANSION" and top_bucket == "BULL_TREND":
        return "ALIGNED_BULL"
    if macro_cycle == "EXPANSION" and top_bucket == "BEAR_DEFENSIVE":
        return "COUNTER_TREND_PULLBACK"
    if macro_cycle == "LATE_CYCLE_OVERHEAT" and top_bucket == "BULL_TREND":
        return "LATE_OVERHEAT_DIVERGENCE"
    if macro_cycle in {"SLOWDOWN", "RECESSION_STRESS"} and top_bucket == "BEAR_DEFENSIVE":
        return "ALIGNED_BEAR"
    if tactical_regime == "CHAOTIC_ROTATION":
        return "TRANSITION_NEUTRAL"
    return "TRANSITION_NEUTRAL"


def analyze_market_regime(
    market_input: dict[str, Any],
    *,
    data_cutoff: str,
    as_of_kst: str | None = None,
    state_history: dict[str, Any] | None = None,
    registry: dict[str, Any] | None = None,
) -> AnalysisEnvelope:
    """Analyze 2-axis Macro × Tactical Market Regime and return immutable `AnalysisEnvelope`."""
    ts = as_of_kst or _now_kst()
    reg = registry if isinstance(registry, dict) else load_calibrated_registry()
    cal_ver = str(reg.get("version") or "v0-uncalibrated")

    indices = market_input.get("indices") or {}
    macro_obs = market_input.get("macro") or {}
    if not indices.get("KS11") and not indices.get("KQ11"):
        return make_unknown_envelope(
            "market_regime",
            as_of_kst=ts,
            data_cutoff=data_cutoff,
            missing_fields=("indices:KS11", "indices:KQ11"),
            rule_ids=("MNF-MKT-001", "MNF-MKT-004"),
            evidence={"source": market_input.get("source")},
            calibrated_version=cal_ver,
        )

    macro_pkt = evaluate_macro_7step_packet(macro_obs, data_cutoff=data_cutoff)
    tactical = evaluate_tactical_6axis_and_8class(market_input, state_history=state_history)
    latest_b = (market_input.get("breadth_series") or [{}])[-1]
    external = evaluate_korea_external_transmission(
        indices,
        macro_obs,
        latest_breadth_ratio=latest_b.get("breadth_ratio"),
        top10_turnover_share=latest_b.get("top10_turnover_share"),
    )

    alignment = _align_two_axes(
        macro_pkt["macro_cycle_state"],
        tactical["top_bucket"],
        tactical["tactical_regime"],
    )

    rule_ids = [
        "MNF-MKT-001",
        "MNF-MKT-002",
        "MNF-MKT-003",
        "MNF-MKT-004",
        "MNF-MKT-005",
        "MNF-MKT-011",
        "MNF-MKT-012",
        "MNF-MKT-014",
        "MNF-MKT-026",
    ]
    missing = list(macro_pkt["missing_fields"])
    if not market_input.get("breadth_series"):
        missing.append("breadth_series")
    if not market_input.get("sector_leaders_history"):
        missing.append("sector_leaders_history")

    hard_veto_reasons: list[str] = []
    if tactical["tactical_regime"] == "CAPITULATION_BEAR":
        hard_veto_reasons.append("capitulation_bear_defensive_halt")

    if hard_veto_reasons:
        verdict = "HARD_VETO"
        routing_tier = "BLOCK"
        exposure_guidance = "현금 최우선 · 신규 진입 차단"
    elif tactical["active_locks"] or tactical["top_bucket"] == "BEAR_DEFENSIVE" or tactical["tactical_regime"] == "INDEX_CONCENTRATED_ILLUSION":
        verdict = "WAIT"
        routing_tier = "REPORT_ONLY"
        exposure_guidance = "관망 또는 보수적 축소(0.25R 후보)"
    elif tactical["chart_entry_gate_open"] and tactical["top_bucket"] == "BULL_TREND":
        verdict = "PASS"
        routing_tier = "1.0R" if is_feature_promoted("market_regime.routing", registry=reg) else "REPORT_ONLY"
        exposure_guidance = "정상 스윙 허용 (OOS 승격 전 REPORT_ONLY)"
    else:
        verdict = "WATCH"
        routing_tier = "0.25R" if is_feature_promoted("market_regime.routing", registry=reg) else "REPORT_ONLY"
        exposure_guidance = "선별 관찰 (확인 대기)"

    evidence = {
        "macro_cycle_state": macro_pkt["macro_cycle_state"],
        "tactical_regime": tactical["tactical_regime"],
        "top_bucket": tactical["top_bucket"],
        "alignment_status": alignment,
        "transition_stage": tactical["transition_stage"],
        "theme_stage": tactical["theme_stage"],
        "chart_entry_gate_open": tactical["chart_entry_gate_open"],
        "active_locks": tactical["active_locks"],
        "suggested_exposure_guidance": exposure_guidance,
        "macro_7step": macro_pkt["steps"],
        "tactical_6axis": tactical["six_axes"],
        "chart_last_5step_gate": tactical["chart_last_5step_gate"],
        "tactical_metrics": tactical["metrics"],
        "latest_top_sectors": tactical["latest_top_sectors"],
        "korea_external_transmission": external,
        "oos_routing_promoted": is_feature_promoted("market_regime.routing", registry=reg),
    }

    return AnalysisEnvelope(
        module="market_regime",
        as_of_kst=ts,
        data_cutoff=data_cutoff,
        verdict=verdict,
        routing_tier=routing_tier,
        hard_veto_reasons=tuple(hard_veto_reasons),
        missing_fields=tuple(dict.fromkeys(missing)),
        rule_ids=tuple(rule_ids),
        evidence=evidence,
        calibrated_version=cal_ver,
        order_authorized=False,
    )


def analyze_market_regime_from_pit(
    data_cutoff: str,
    *,
    db_path: Path | None = None,
    state_history: dict[str, Any] | None = None,
    as_of_kst: str | None = None,
    registry: dict[str, Any] | None = None,
) -> AnalysisEnvelope:
    """Read strictly PIT data from SQLite read-only connection and run `analyze_market_regime`."""
    ts = as_of_kst or _now_kst()
    reg = registry if isinstance(registry, dict) else load_calibrated_registry()
    cal_ver = str(reg.get("version") or "v0-uncalibrated")
    conn = open_readonly(db_path)
    if conn is None:
        return make_unknown_envelope(
            "market_regime",
            as_of_kst=ts,
            data_cutoff=data_cutoff,
            missing_fields=("pit_db_missing",),
            rule_ids=("MNF-MKT-001",),
            calibrated_version=cal_ver,
        )
    try:
        data = load_market_inputs_as_of(conn, data_cutoff)
    finally:
        conn.close()
    return analyze_market_regime(
        data,
        data_cutoff=data_cutoff,
        as_of_kst=ts,
        state_history=state_history,
        registry=reg,
    )
