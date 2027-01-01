"""MNF 33 Trading Techniques, 7 Fakeout Signals, 3-Stage Volume, PBV SR/Air Pockets & MTF 3-Role.

Pure Python 3.12 stdlib (`order_authorized: False`). Every bar-based function slices
strictly `bars[:end + 1]`, uses completed ISO weeks for weekly MTF, and requires
`right_bars` closed bars before confirming swing pivots so mutating future bars
at index `> end` yields byte-identical results.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from runtime.analysis.params import (
    CALIBRATABLE_THRESHOLDS,
    get_promoted_strategy_policies,
    is_feature_promoted,
    load_calibrated_registry,
)
from runtime.analysis.pit_reader import (
    load_earnings_events_as_of,
    load_sector_rotation_context_as_of,
    load_symbol_bars_as_of,
    open_readonly,
)
from runtime.analysis.schema import AnalysisEnvelope, make_unknown_envelope

SEOUL = ZoneInfo("Asia/Seoul")


def _tech(
    tid: str,
    name: str,
    family: str,
    regime_fit: tuple[str, ...],
    horizon: str,
    trigger_type: str,
    dedup_key: str,
    executable: bool,
    rule_ids: tuple[str, ...],
    observe_only_on_daily: bool = False,
) -> dict[str, Any]:
    return {
        "id": tid,
        "name": name,
        "family": family,
        "regime_fit": regime_fit,
        "horizon": horizon,
        "trigger_type": trigger_type,
        "dedup_key": dedup_key,
        "executable": executable,
        "observe_only_on_daily": observe_only_on_daily,
        "rule_ids": rule_ids,
    }


# 1:1 catalog of MNF 매매기법 1–33편 + 3 swing complements (mnf-trading-techniques.md)
TECHNIQUE_CATALOG: dict[str, dict[str, Any]] = {
    "T01": _tech("T01", "매매기법의 정의", "framework", ("ALL",), "swing_daily", "contract", "fw_definition", False, ("MNF-TEC-001",)),
    "T02": _tech("T02", "셋업·트리거·손절·청산 분리", "framework", ("ALL",), "swing_daily", "contract", "fw_lifecycle", False, ("MNF-TEC-037", "MNF-TEC-038")),
    "T03": _tech("T03", "좋은 기법의 허가 조건", "framework", ("BULL_TREND", "SIDEWAYS_RANGE"), "swing_daily", "gate", "fw_permission", False, ("MNF-TEC-001", "MNF-TEC-046")),
    "T04": _tech("T04", "승률과 기대값(R)", "framework", ("ALL",), "swing_daily", "audit", "fw_expectancy", False, ("MNF-TEC-044",)),
    "T05": _tech("T05", "기법과 시장 환경 매핑", "framework", ("ALL",), "swing_daily", "gate", "fw_regime", False, ("MNF-MKT-031", "MNF-TEC-034")),
    "T06": _tech("T06", "실제 주문·수량·보호 규칙", "framework", ("ALL",), "swing_daily", "execution", "fw_order_rule", False, ("MNF-TEC-037", "MNF-TEC-041")),
    "T07": _tech("T07", "시간축 고정", "framework", ("ALL",), "swing_daily", "gate", "fw_timeframe", False, ("MNF-TEC-005", "MNF-TEC-038")),
    "T08": _tech("T08", "규칙 수 절제 및 ablation", "framework", ("ALL",), "swing_daily", "audit", "fw_ablation", False, ("MNF-TEC-045",)),
    "T09": _tech("T09", "기법 이식과 전제 검수", "framework", ("ALL",), "swing_daily", "audit", "fw_portability", False, ("MNF-TEC-047",)),
    "T10": _tech("T10", "한 장의 매매 계획", "framework", ("ALL",), "swing_daily", "contract", "fw_one_page", False, ("MNF-TEC-033", "MNF-TEC-036")),
    "T11": _tech("T11", "돌파의 정의", "breakout", ("BULL_TREND",), "swing_daily", "definition", "bo_definition", False, ("MNF-TEC-016",)),
    "T12": _tech("T12", "전고점 돌파", "breakout", ("BULL_TREND",), "swing_daily", "confirmed_breakout", "bo_prior_high", True, ("MNF-TEC-016",)),
    "T13": _tech("T13", "돌파의 거래량 판별", "breakout", ("BULL_TREND",), "swing_daily", "volume_filter", "vol_breakout", False, ("MNF-TEC-010", "MNF-TEC-022")),
    "T14": _tech("T14", "박스 상단 돌파", "breakout", ("BULL_TREND", "SIDEWAYS_RANGE"), "swing_daily", "confirmed_breakout", "bo_box_top", True, ("MNF-TEC-014", "MNF-TEC-016")),
    "T15": _tech("T15", "신고가 돌파", "breakout", ("BULL_TREND",), "swing_daily", "confirmed_breakout", "bo_new_high", True, ("MNF-TEC-016",)),
    "T16": _tech("T16", "시초가 회복·돌파", "breakout", ("BULL_TREND",), "intraday_observe", "intraday_open_reclaim", "bo_open_reclaim", True, ("MNF-TEC-023", "MNF-TEC-025"), observe_only_on_daily=True),
    "T17": _tech("T17", "첫 돌파와 재돌파", "breakout", ("BULL_TREND", "SIDEWAYS_RANGE"), "swing_daily", "rebreakout", "bo_rebreakout", True, ("MNF-TEC-016", "MNF-TEC-017")),
    "T18": _tech("T18", "돌파 후 리테스트", "breakout", ("BULL_TREND",), "swing_daily", "retest", "retest_prior_high", True, ("MNF-TEC-016",)),
    "T19": _tech("T19", "가짜 돌파(7대 신호)", "breakout", ("ALL",), "swing_daily", "veto", "bo_fakeout_7", False, ("MNF-TEC-017",)),
    "T20": _tech("T20", "돌파 10초 판정표", "breakout", ("BULL_TREND",), "swing_daily", "checklist", "bo_checklist_10s", False, ("MNF-TEC-036",)),
    "T21": _tech("T21", "눌림목의 정의", "pullback", ("BULL_TREND",), "swing_daily", "definition", "pb_definition", False, ("MNF-TEC-018",)),
    "T22": _tech("T22", "첫 유효한 조정", "pullback", ("BULL_TREND",), "swing_daily", "pullback_reclaim", "pb_first_valid", True, ("MNF-TEC-018", "MNF-TEC-019")),
    "T23": _tech("T23", "20일선 인근 조정", "pullback", ("BULL_TREND",), "swing_daily", "ma_pullback", "pb_sma20", True, ("MNF-TEC-013", "MNF-TEC-019")),
    # Shares dedup_key with T18 so prior-high breakout retest is never double-counted.
    "T24": _tech("T24", "전고점 눌림", "pullback", ("BULL_TREND",), "swing_daily", "retest", "retest_prior_high", True, ("MNF-TEC-018", "MNF-TEC-019")),
    "T25": _tech("T25", "눌림의 거래량 감소", "pullback", ("BULL_TREND",), "swing_daily", "volume_filter", "vol_pullback", False, ("MNF-TEC-010", "MNF-TEC-018")),
    "T26": _tech("T26", "장대양봉 뒤 눌림", "pullback", ("BULL_TREND",), "swing_daily", "candle_pullback", "pb_marubozu", True, ("MNF-TEC-008", "MNF-TEC-019")),
    "T27": _tech("T27", "눌림 재개 신호", "pullback", ("BULL_TREND",), "swing_daily", "resume_trigger", "pb_resume", True, ("MNF-TEC-035",)),
    "T28": _tech("T28", "눌림목 손절 기준", "pullback", ("ALL",), "swing_daily", "stop_policy", "pb_stop", False, ("MNF-TEC-038",)),
    "T29": _tech("T29", "눌림과 하락 전환 판별", "pullback", ("ALL",), "swing_daily", "veto", "pb_vs_downtrend", False, ("MNF-TEC-020", "MNF-TEC-022")),
    "T30": _tech("T30", "눌림목 12항목 판정표", "pullback", ("BULL_TREND",), "swing_daily", "checklist", "pb_checklist_12", False, ("MNF-TEC-036",)),
    "T31": _tech("T31", "추세 추종", "trend_structure", ("BULL_TREND",), "position_weekly", "trend_follow", "tr_follow", True, ("MNF-TEC-009", "MNF-TEC-031")),
    "T32": _tech("T32", "추세의 확인된 고저점(HH/HL)", "trend_structure", ("BULL_TREND",), "swing_daily", "pivot_structure", "tr_hh_hl", True, ("MNF-TEC-009",)),
    "T33": _tech("T33", "이동평균 정배열", "trend_structure", ("BULL_TREND",), "position_weekly", "ma_alignment", "tr_ma_align", True, ("MNF-TEC-013",)),
    "T34": _tech("T34", "신고가 지속 추세추종", "trend_structure", ("BULL_TREND",), "swing_daily", "new_high_hold", "tr_new_high_hold", True, ("MNF-TEC-016", "MNF-TEC-031")),
    "T35": _tech("T35", "추세 가속·과열 판별", "trend_structure", ("ALL",), "swing_daily", "veto", "tr_accel_overheat", False, ("MNF-TEC-020", "MNF-TEC-034")),
    "T36": _tech("T36", "피라미딩 추가매수", "framework", ("BULL_TREND",), "swing_daily", "position_management", "pm_pyramiding", False, ("MNF-TEC-034", "MNF-TEC-041")),
    "T37": _tech("T37", "추세 추종 손절 기준", "trend_structure", ("ALL",), "swing_daily", "stop_policy", "tr_stop_policy", False, ("MNF-TEC-038",)),
    "T38": _tech("T38", "트레일링 스톱 청산", "trend_structure", ("ALL",), "swing_daily", "exit_policy", "tr_trailing_stop", False, ("MNF-TEC-039",)),
}

COMPLEMENT_SWING_CATALOG: dict[str, dict[str, Any]] = {
    "SWING_BOX_BOTTOM": _tech("SWING_BOX_BOTTOM", "박스 내부 하단 반응", "pullback", ("SIDEWAYS_RANGE",), "swing_daily", "range_bounce", "sw_box_bottom", True, ("MNF-TEC-014",)),
    "SWING_TREND_REVERSAL": _tech("SWING_TREND_REVERSAL", "추세 전환 초입", "trend_structure", ("SIDEWAYS_RANGE", "BEAR_DEFENSIVE"), "swing_daily", "reversal", "sw_reversal", True, ("MNF-TEC-009", "MNF-TEC-021")),
    "SWING_SQUEEZE_BREAKOUT": _tech("SWING_SQUEEZE_BREAKOUT", "수렴 후 추세 재개", "breakout", ("BULL_TREND", "SIDEWAYS_RANGE"), "swing_daily", "squeeze_breakout", "sw_squeeze_bo", True, ("MNF-TEC-021",)),
    "SWING_EARNINGS_PULLBACK": _tech("SWING_EARNINGS_PULLBACK", "실적 공시 후 첫 조정(P05)", "pullback", ("BULL_TREND", "SIDEWAYS_RANGE"), "swing_daily", "earnings_pullback", "sw_earnings_pb", True, ("MNF-TEC-018", "MNF-FND-027")),
    "SWING_SECTOR_ROTATION": _tech("SWING_SECTOR_ROTATION", "업종 순환 후발 강세(P06)", "trend_structure", ("BULL_TREND", "SIDEWAYS_RANGE"), "swing_daily", "sector_rotation", "sw_sector_rot", True, ("MNF-MKT-014", "MNF-TEC-027")),
    "SWING_SMA60_SUPPORT": _tech("SWING_SMA60_SUPPORT", "60일선 지지형 진입", "pullback", ("BULL_TREND", "SIDEWAYS_RANGE"), "swing_daily", "ma60_pullback", "sw_sma60_sup", True, ("MNF-TEC-013", "MNF-TEC-019")),
    "SWING_PBV_BREAKOUT": _tech("SWING_PBV_BREAKOUT", "장기 매물대 소화 돌파", "breakout", ("BULL_TREND", "SIDEWAYS_RANGE"), "swing_daily", "pbv_breakout", "sw_pbv_bo", True, ("MNF-TEC-011", "MNF-TEC-016")),
    "SWING_VOLATILITY_BREAKOUT": _tech("SWING_VOLATILITY_BREAKOUT", "스윙 변동성 돌파", "breakout", ("BULL_TREND", "SIDEWAYS_RANGE"), "swing_daily", "volatility_breakout", "sw_vol_bo", True, ("MNF-TEC-016", "MNF-TEC-021")),
    "SWING_IB2_PIVOT": _tech("SWING_IB2_PIVOT", "확장봉·2연속 인사이드바(IB2) HH/HL 확인", "trend_structure", ("BULL_TREND",), "swing_daily", "ib2_pivot_confirm", "sw_ib2_pivot", True, ("MNF-TEC-009", "MNF-TEC-021")),
}

ALL_TECHNIQUE_IDS: tuple[str, ...] = tuple(f"T{i:02d}" for i in range(1, 39))
EXECUTABLE_TECHNIQUE_IDS: tuple[str, ...] = tuple(
    k for k, v in {**TECHNIQUE_CATALOG, **COMPLEMENT_SWING_CATALOG}.items() if v["executable"]
)


def _now_kst() -> str:
    return datetime.now(SEOUL).isoformat()


def _slice_bars(bars: list[dict[str, Any]], end: int | None) -> list[dict[str, Any]]:
    if not isinstance(bars, list) or not bars:
        raise ValueError("bars must be a non-empty list")
    cutoff = (len(bars) - 1) if end is None else end
    if type(cutoff) is not int or cutoff < 0 or cutoff >= len(bars):
        raise ValueError("end index out of range")
    out: list[dict[str, Any]] = []
    for row in bars[:cutoff + 1]:
        op = float(row["open"])
        hi = float(row["high"])
        lo = float(row["low"])
        cl = float(row["close"])
        vol = float(row.get("volume", 0.0))
        out.append({
            "date": str(row["date"]),
            "open": op,
            "high": hi,
            "low": lo,
            "close": cl,
            "volume": vol,
            "turnover_krw": float(row.get("turnover_krw", cl * vol)),
        })
    return out


def _sma(vals: list[float], n: int) -> float | None:
    if len(vals) < n or n <= 0:
        return None
    return sum(vals[-n:]) / n


def _close_pos(bar: dict[str, Any]) -> float:
    span = bar["high"] - bar["low"]
    if span <= 0:
        return 0.5
    return (bar["close"] - bar["low"]) / span


def _iso_week_key(day_iso: str) -> tuple[int, int]:
    iso = date.fromisoformat(day_iso).isocalendar()
    return (iso.year, iso.week)


def detect_confirmed_pivots(
    bars: list[dict[str, Any]],
    end: int | None = None,
    *,
    right_bars: int = 2,
    left_bars: int = 2,
) -> dict[str, Any]:
    """Causal swing pivot detector; only confirms pivots with `right_bars` closed bars (`T32`)."""
    sl = _slice_bars(bars, end)
    n = len(sl)
    r_b = max(1, int(right_bars))
    l_b = max(1, int(left_bars))
    highs: list[dict[str, Any]] = []
    lows: list[dict[str, Any]] = []
    for i in range(l_b, n - r_b):
        hi_i = sl[i]["high"]
        lo_i = sl[i]["low"]
        if all(hi_i > sl[j]["high"] for j in range(i - l_b, i)) and all(hi_i >= sl[j]["high"] for j in range(i + 1, i + r_b + 1)):
            highs.append({"idx": i, "date": sl[i]["date"], "confirmed_at": sl[i + r_b]["date"], "price": hi_i})
        if all(lo_i < sl[j]["low"] for j in range(i - l_b, i)) and all(lo_i <= sl[j]["low"] for j in range(i + 1, i + r_b + 1)):
            lows.append({"idx": i, "date": sl[i]["date"], "confirmed_at": sl[i + r_b]["date"], "price": lo_i})

    structure = "INDETERMINATE"
    if len(highs) >= 2 and len(lows) >= 2:
        hh = highs[-1]["price"] > highs[-2]["price"]
        lh = highs[-1]["price"] < highs[-2]["price"]
        hl = lows[-1]["price"] > lows[-2]["price"]
        ll = lows[-1]["price"] < lows[-2]["price"]
        if hh and hl:
            structure = "UPTREND_HH_HL"
        elif lh and ll:
            structure = "DOWNTREND_LH_LL"
        elif lh and hl:
            structure = "CONVERGING"
        elif hh and ll:
            structure = "EXPANDING"
    return {
        "structure": structure,
        "right_bars": r_b,
        "swing_highs": highs[-4:],
        "swing_lows": lows[-4:],
    }


def classify_volume_3stage(bars: list[dict[str, Any]], end: int | None = None) -> dict[str, Any]:
    """3-stage volume classifier: CONTRACTION / CONFIRMATION / EXHAUSTION_CLIMAX / NEUTRAL (`T13`, `T25`)."""
    sl = _slice_bars(bars, end)
    if len(sl) < 21:
        return {"stage": "NEUTRAL", "rel_vol_20d": None, "vol_5_20_ratio": None, "body_progress_pct": None}
    vols_prev20 = [b["volume"] for b in sl[-21:-1]]
    avg20 = sum(vols_prev20) / 20.0
    if avg20 <= 0:
        return {"stage": "NEUTRAL", "rel_vol_20d": None, "vol_5_20_ratio": None, "body_progress_pct": None}
    cur = sl[-1]
    rel_vol = cur["volume"] / avg20
    avg5 = sum(b["volume"] for b in sl[-5:]) / 5.0
    ratio_5_20 = avg5 / avg20
    body_pct = ((cur["close"] - cur["open"]) / cur["open"] * 100.0) if cur["open"] > 0 else 0.0
    exp_ratio = float(CALIBRATABLE_THRESHOLDS["technical.volume_expansion_ratio"]["candidate_value"])

    upper_wick = cur["high"] - max(cur["open"], cur["close"])
    rng = cur["high"] - cur["low"]
    weak_upper = rng > 0 and (upper_wick / rng) >= 0.45

    if rel_vol >= 2.8 and (weak_upper or abs(body_pct) < 1.0 or body_pct < -1.0):
        stage = "EXHAUSTION_CLIMAX"
    elif rel_vol >= exp_ratio and body_pct > 0.5 and _close_pos(cur) >= 0.55:
        stage = "CONFIRMATION"
    elif ratio_5_20 <= 0.78 and rel_vol <= 0.90:
        stage = "CONTRACTION"
    else:
        stage = "NEUTRAL"

    return {
        "stage": stage,
        "rel_vol_20d": round(rel_vol, 3),
        "vol_5_20_ratio": round(ratio_5_20, 3),
        "body_progress_pct": round(body_pct, 2),
    }


def compute_price_by_volume_zones(
    bars: list[dict[str, Any]],
    end: int | None = None,
    *,
    lookback: int = 120,
    bins: int = 24,
) -> dict[str, Any]:
    """Price-by-Volume support/resistance zones, POC, and air pockets (`MNF-TEC-011`)."""
    sl = _slice_bars(bars, end)
    win = sl[max(0, len(sl) - max(10, int(lookback))):]
    if len(win) < 5:
        return {"poc_price": None, "support_zones": [], "resistance_zones": [], "air_pockets": []}

    lo_min = min(b["low"] for b in win)
    hi_max = max(b["high"] for b in win)
    if hi_max <= lo_min:
        return {"poc_price": round(hi_max, 2), "support_zones": [], "resistance_zones": [], "air_pockets": []}

    n_bins = max(8, int(bins))
    step = (hi_max - lo_min) / n_bins
    hist = [0.0] * n_bins
    for b in win:
        typical = (b["high"] + b["low"] + b["close"]) / 3.0
        idx = int((typical - lo_min) / step)
        idx = max(0, min(n_bins - 1, idx))
        hist[idx] += b["volume"]

    tot_vol = sum(hist)
    if tot_vol <= 0:
        return {"poc_price": None, "support_zones": [], "resistance_zones": [], "air_pockets": []}

    poc_idx = max(range(n_bins), key=lambda i: hist[i])
    poc_px = lo_min + (poc_idx + 0.5) * step
    mean_bin_vol = tot_vol / n_bins
    cur_close = win[-1]["close"]

    dense = [i for i in range(n_bins) if hist[i] >= mean_bin_vol * 1.35]
    support_zones = [
        {"low": round(lo_min + i * step, 2), "high": round(lo_min + (i + 1) * step, 2), "vol_share_pct": round(hist[i] / tot_vol * 100.0, 2)}
        for i in dense if (lo_min + (i + 0.5) * step) <= cur_close
    ][-3:]
    resistance_zones = [
        {"low": round(lo_min + i * step, 2), "high": round(lo_min + (i + 1) * step, 2), "vol_share_pct": round(hist[i] / tot_vol * 100.0, 2)}
        for i in dense if (lo_min + (i + 0.5) * step) > cur_close
    ][:3]

    # Contiguous low-volume air pockets >= configured gap width %
    gap_pct_min = float(CALIBRATABLE_THRESHOLDS["technical.air_pocket_gap_pct"]["candidate_value"])
    air_pockets: list[dict[str, float]] = []
    run_start: int | None = None
    for i in range(n_bins + 1):
        is_thin = i < n_bins and hist[i] <= mean_bin_vol * 0.25
        if is_thin and run_start is None:
            run_start = i
        elif not is_thin and run_start is not None:
            z_lo = lo_min + run_start * step
            z_hi = lo_min + i * step
            width_pct = ((z_hi - z_lo) / z_lo * 100.0) if z_lo > 0 else 0.0
            if width_pct >= gap_pct_min:
                air_pockets.append({"low": round(z_lo, 2), "high": round(z_hi, 2), "width_pct": round(width_pct, 2)})
            run_start = None

    return {
        "poc_price": round(poc_px, 2),
        "support_zones": support_zones,
        "resistance_zones": resistance_zones,
        "air_pockets": air_pockets[:5],
    }


def detect_7_fakeout_signals(
    bars: list[dict[str, Any]],
    end: int | None = None,
    *,
    resistance_level: float | None = None,
    market_weak: bool = False,
) -> dict[str, Any]:
    """Evaluate all 7 MNF fakeout warning signals (`T19` / `MNF-TEC-017`)."""
    sl = _slice_bars(bars, end)
    cur = sl[-1]
    rng = cur["high"] - cur["low"]
    upper_wick = cur["high"] - max(cur["open"], cur["close"])
    vol20 = (sum(b["volume"] for b in sl[-21:-1]) / 20.0) if len(sl) >= 21 else None
    rel_vol = (cur["volume"] / vol20) if (vol20 and vol20 > 0) else 1.0

    ref_res = resistance_level
    if ref_res is None and len(sl) >= 22:
        ref_res = max(b["high"] for b in sl[-22:-2])

    # 1. Quick return below breakout level
    s1_quick_return = bool(ref_res is not None and cur["high"] > ref_res and cur["close"] < ref_res)
    # 2. Long upper wick & weak close
    s2_upper_wick = bool(rng > 0 and (upper_wick / rng) >= 0.45 and _close_pos(cur) <= 0.45)
    # 3. High volume price stall
    body_pct = ((cur["close"] - cur["open"]) / cur["open"] * 100.0) if cur["open"] > 0 else 0.0
    s3_high_vol_stall = bool(rel_vol >= 1.8 and body_pct <= 0.5)
    # 4. No follow-through advance after prior up-bar breakout attempt
    s4_no_followthrough = bool(
        len(sl) >= 2
        and sl[-2]["close"] > sl[-2]["open"]
        and (sl[-2]["close"] / sl[-2]["open"] - 1.0) >= 0.025
        and cur["close"] < sl[-2]["close"]
        and cur["high"] <= sl[-2]["high"] * 1.005
    )
    # 5. Retest support failure (fell back into prior resistance minus 1%)
    s5_retest_fail = bool(
        len(sl) >= 4
        and ref_res is not None
        and any(b["close"] > ref_res for b in sl[-4:-1])
        and cur["close"] < ref_res * 0.99
    )
    # 6. Lower-high / lower-low structural breach
    pivots = detect_confirmed_pivots(sl, len(sl) - 1) if len(sl) >= 8 else {"structure": "INDETERMINATE"}
    s6_lh_ll_breach = pivots["structure"] == "DOWNTREND_LH_LL"
    # 7. Market/sector retreat
    s7_market_retreat = bool(market_weak)

    signals = {
        "quick_return_below_level": s1_quick_return,
        "long_upper_wick_weak_close": s2_upper_wick,
        "high_volume_price_stall": s3_high_vol_stall,
        "no_followthrough_advance": s4_no_followthrough,
        "retest_support_failure": s5_retest_fail,
        "lower_high_low_breach": s6_lh_ll_breach,
        "market_sector_retreat": s7_market_retreat,
    }
    active = [k for k, v in signals.items() if v]
    count = len(active)
    return {
        "signals": signals,
        "active_signals": active,
        "count": count,
        "hard_fakeout_veto": count >= 3,
    }


def evaluate_mtf_3role(
    bars: list[dict[str, Any]],
    end: int | None = None,
    *,
    intraday_aligned: bool | None = None,
) -> dict[str, Any]:
    """Strictly causal 3-role MTF check using completed ISO weeks (`MNF-TEC-005~007`)."""
    sl = _slice_bars(bars, end)
    cur_week = _iso_week_key(sl[-1]["date"])
    week_closes: list[float] = []
    last_wk: tuple[int, int] | None = None
    last_cl: float | None = None
    for b in sl:
        wk = _iso_week_key(b["date"])
        if wk >= cur_week:
            break
        if last_wk is None or wk == last_wk:
            last_wk = wk
            last_cl = b["close"]
        else:
            if last_cl is not None:
                week_closes.append(last_cl)
            last_wk = wk
            last_cl = b["close"]
    if last_cl is not None:
        week_closes.append(last_cl)

    if len(week_closes) >= 20:
        wk_sma20 = sum(week_closes[-20:]) / 20.0
        wk_sma5 = sum(week_closes[-5:]) / 5.0
        if week_closes[-1] >= wk_sma20 and wk_sma5 >= wk_sma20 * 0.99:
            higher = "UP"
        elif week_closes[-1] < wk_sma20 and week_closes[-1] < wk_sma5:
            higher = "DOWN"
        else:
            higher = "SIDEWAYS"
    elif len(week_closes) >= 5:
        higher = "UP" if week_closes[-1] >= sum(week_closes[-5:]) / 5.0 else "DOWN"
    else:
        higher = "UNKNOWN"

    closes = [b["close"] for b in sl]
    sma20 = _sma(closes, 20)
    sma60 = _sma(closes, 60)
    piv = detect_confirmed_pivots(sl, len(sl) - 1)["structure"]
    if piv == "DOWNTREND_LH_LL" or (sma20 is not None and sma60 is not None and closes[-1] < sma20 and sma20 < sma60):
        middle = "DOWN"
    elif piv == "UPTREND_HH_HL" or (sma20 is not None and sma60 is not None and closes[-1] >= sma20 and sma20 >= sma60):
        middle = "UP"
    elif piv == "CONVERGING":
        middle = "CONVERGING"
    else:
        middle = "SIDEWAYS"

    cur = sl[-1]
    if intraday_aligned is not None:
        lower = "UP" if intraday_aligned else "DOWN"
    else:
        lower = "UP" if (cur["close"] >= cur["open"] and _close_pos(cur) >= 0.50) else "DOWN"

    conflict = (higher == "DOWN" and (middle == "UP" or lower == "UP")) or (
        higher == "UP" and middle == "DOWN" and lower == "UP"
    )
    if higher == "UNKNOWN":
        status = "UNCONFIRMED"
    elif conflict:
        status = "MTF_CONFLICT_WAIT"
    else:
        status = "ALIGNED"

    return {
        "status": status,
        "conflict": conflict,
        "higher_tf_weekly": higher,
        "middle_tf_daily": middle,
        "lower_tf_entry": lower,
        "completed_weeks_used": len(week_closes),
    }


def evaluate_breakout_10s_checklist(
    *,
    market_ok: bool,
    sector_ok: bool,
    symbol_ok: bool,
    structure_breakout: bool,
    volume_confirmed: bool,
    no_fakeout_veto: bool,
    entry_within_cap: bool,
    invalidation_defined: bool,
    sizing_within_budget: bool,
    mtf_aligned: bool,
) -> dict[str, Any]:
    """T20: 10-item breakout final confirmation checklist (`PASS`/`WAIT`/`BLOCK`)."""
    items = {
        "1_market_permission": bool(market_ok),
        "2_sector_permission": bool(sector_ok),
        "3_symbol_permission": bool(symbol_ok),
        "4_structure_breakout": bool(structure_breakout),
        "5_volume_confirmation": bool(volume_confirmed),
        "6_no_fakeout_veto": bool(no_fakeout_veto),
        "7_entry_within_cap": bool(entry_within_cap),
        "8_invalidation_defined": bool(invalidation_defined),
        "9_sizing_within_budget": bool(sizing_within_budget),
        "10_mtf_aligned": bool(mtf_aligned),
    }
    passed = sum(1 for v in items.values() if v)
    if not (items["1_market_permission"] and items["3_symbol_permission"] and items["6_no_fakeout_veto"]):
        verdict = "BLOCK"
    elif passed == 10:
        verdict = "PASS"
    else:
        verdict = "WAIT"
    return {"verdict": verdict, "passed_count": passed, "total": 10, "items": items}


def evaluate_pullback_12_checklist(
    *,
    market_ok: bool,
    uptrend_structure: bool,
    timeframe_locked: bool,
    support_zone_clear: bool,
    selling_volume_dried: bool,
    invalidation_defined: bool,
    resume_trigger_defined: bool,
    resume_confirmed: bool,
    rr_acceptable: bool,
    stop_structural: bool,
    sizing_recomputed: bool,
    no_mtf_conflict: bool,
) -> dict[str, Any]:
    """T30: 12-item pullback final confirmation checklist (`PASS`/`WAIT`/`BLOCK`)."""
    items = {
        "1_market_permission": bool(market_ok),
        "2_uptrend_structure": bool(uptrend_structure),
        "3_timeframe_locked": bool(timeframe_locked),
        "4_support_zone_clear": bool(support_zone_clear),
        "5_selling_volume_dried": bool(selling_volume_dried),
        "6_invalidation_defined": bool(invalidation_defined),
        "7_resume_trigger_defined": bool(resume_trigger_defined),
        "8_resume_confirmed": bool(resume_confirmed),
        "9_rr_acceptable": bool(rr_acceptable),
        "10_stop_structural": bool(stop_structural),
        "11_sizing_recomputed": bool(sizing_recomputed),
        "12_no_mtf_conflict": bool(no_mtf_conflict),
    }
    passed = sum(1 for v in items.values() if v)
    if not (items["1_market_permission"] and items["2_uptrend_structure"] and items["12_no_mtf_conflict"]):
        verdict = "BLOCK"
    elif passed == 12:
        verdict = "PASS"
    else:
        verdict = "WAIT"
    return {"verdict": verdict, "passed_count": passed, "total": 12, "items": items}


def detect_trend_overheat(bars: list[dict[str, Any]], end: int | None = None) -> dict[str, Any]:
    """T35: Classify trend acceleration vs. parabolic overheat causally on `bars[:end + 1]`."""
    sl = _slice_bars(bars, end)
    n = len(sl)
    closes = [b["close"] for b in sl]
    sma20 = _sma(closes, 20)
    ext_sma20_pct = ((closes[-1] / sma20 - 1.0) * 100.0) if (sma20 is not None and sma20 > 0) else None
    ret_5d_pct = ((closes[-1] / closes[-6] - 1.0) * 100.0) if (n >= 6 and closes[-6] > 0) else None
    vol3 = classify_volume_3stage(sl, n - 1)
    is_climax = vol3["stage"] == "EXHAUSTION_CLIMAX"

    parabolic = bool(
        (ext_sma20_pct is not None and ext_sma20_pct >= 25.0)
        or (ret_5d_pct is not None and ret_5d_pct >= 25.0 and is_climax)
    )
    extended_warn = (not parabolic) and bool(
        (ext_sma20_pct is not None and ext_sma20_pct >= 18.0)
        or (ret_5d_pct is not None and ret_5d_pct >= 20.0)
    )
    if parabolic:
        state = "PARABOLIC_OVERHEAT"
    elif extended_warn:
        state = "EXTENDED_WARN"
    else:
        state = "HEALTHY_ACCEL"

    return {
        "accel_state": state,
        "parabolic_overheat": parabolic,
        "extended_warn": extended_warn,
        "ext_sma20_pct": round(ext_sma20_pct, 2) if ext_sma20_pct is not None else None,
        "ret_5d_pct": round(ret_5d_pct, 2) if ret_5d_pct is not None else None,
        "volume_climax": is_climax,
    }


def evaluate_all_techniques(
    bars: list[dict[str, Any]],
    end: int | None = None,
    *,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate all 38 MNF techniques + 8 swing complements causally on `bars[:end + 1]`."""
    sl = _slice_bars(bars, end)
    ctx = context if isinstance(context, dict) else {}
    n = len(sl)
    cur = sl[-1]
    prev = sl[-2] if n >= 2 else cur
    closes = [b["close"] for b in sl]
    highs = [b["high"] for b in sl]
    lows = [b["low"] for b in sl]
    sma5 = _sma(closes, 5)
    sma20 = _sma(closes, 20)
    sma60 = _sma(closes, 60)
    c_pos = _close_pos(cur)

    piv = detect_confirmed_pivots(sl, n - 1)
    vol3 = classify_volume_3stage(sl, n - 1)
    pbv = compute_price_by_volume_zones(sl, n - 1)
    overheat = detect_trend_overheat(sl, n - 1)
    market_weak = bool(ctx.get("market_weak", False))
    res20 = max(highs[-21:-1]) if n >= 21 else None
    fakeout = detect_7_fakeout_signals(sl, n - 1, resistance_level=res20, market_weak=market_weak)
    mtf = evaluate_mtf_3role(sl, n - 1, intraday_aligned=ctx.get("intraday_aligned"))

    rel_vol = vol3["rel_vol_20d"] or 1.0
    up_close = cur["close"] > cur["open"] and c_pos >= 0.55

    # Individual causal executable signals
    t12 = bool(n >= 21 and res20 is not None and cur["close"] > res20 and prev["close"] <= res20 and rel_vol >= 1.2 and c_pos >= 0.55)
    box_hi = max(highs[-21:-1]) if n >= 21 else 0.0
    box_lo = min(lows[-21:-1]) if n >= 21 else 0.0
    box_pct = ((box_hi - box_lo) / box_lo * 100.0) if box_lo > 0 else 999.0
    t14 = bool(n >= 21 and box_pct <= 15.0 and cur["close"] > box_hi and prev["close"] <= box_hi and c_pos >= 0.55)
    hi_120 = max(highs[max(0, n - 121):-1]) if n >= 60 else None
    t15 = bool(hi_120 is not None and cur["close"] > hi_120 and prev["close"] <= hi_120 and rel_vol >= 1.15 and c_pos >= 0.55)
    # T16 is intraday-only; mark observe-only on daily bars
    t16 = False
    # T17: rebreakout after prior failed high touch within 3..15 bars
    had_prior_fail = bool(
        n >= 22 and res20 is not None and any(sl[j]["high"] >= res20 * 0.99 and sl[j]["close"] < res20 for j in range(max(0, n - 15), n - 2))
    )
    t17 = bool(had_prior_fail and cur["close"] > res20 and c_pos >= 0.55)
    # T18 & T24 share dedup_key = "retest_prior_high"
    prior_res = max(highs[-30:-6]) if n >= 30 else None
    retest_ok = bool(
        prior_res is not None
        and any(b["close"] > prior_res for b in sl[-6:-1])
        and abs(cur["low"] - prior_res) / prior_res <= 0.03
        and cur["close"] >= prior_res
        and up_close
    )
    t18 = retest_ok
    t24 = retest_ok
    # T22: first valid pullback after 20d uptrend
    t22 = bool(
        n >= 25
        and sma20 is not None
        and sma60 is not None
        and sma20 > sma60
        and any(sl[j]["close"] < sl[j]["open"] for j in range(n - 4, n - 1))
        and cur["close"] > prev["high"]
        and up_close
        and cur["low"] >= sma20 * 0.96
    )
    # T23: 20DMA pullback & reclaim
    t23 = bool(
        n >= 25
        and sma20 is not None
        and abs(cur["low"] - sma20) / sma20 <= 0.03
        and cur["close"] >= sma20
        and prev["close"] <= sma20 * 1.03
        and up_close
    )
    # T26: pullback after marubozu (>= +5% body in last 2..5 bars)
    has_marubozu = any(
        sl[j]["open"] > 0 and (sl[j]["close"] / sl[j]["open"] - 1.0) >= 0.05 and _close_pos(sl[j]) >= 0.70
        for j in range(max(0, n - 6), max(0, n - 1))
    )
    t26 = bool(has_marubozu and cur["close"] > prev["high"] and up_close and c_pos >= 0.55)
    # T27: resume trigger (bullish bar breaking prior bar high after contraction)
    t27 = bool(n >= 22 and vol3["vol_5_20_ratio"] is not None and vol3["vol_5_20_ratio"] <= 0.90 and cur["close"] > prev["high"] and up_close)
    # T31: trend following (above rising 20 & 60 SMA) — exact parity with vectorized matrix (& up_close)
    sma20_prev = _sma(closes[:-5], 20) if n >= 25 else None
    t31 = bool(sma20 is not None and sma60 is not None and sma20_prev is not None and cur["close"] > sma20 > sma60 and sma20 > sma20_prev and up_close)
    # T32: confirmed HH/HL (true continuous structure state matching MNF 32편)
    t32 = bool(piv["structure"] == "UPTREND_HH_HL" and up_close)
    # SWING_IB2_PIVOT: outside expansion bar at t-2 followed by 2 consecutive inside bars (t-1, t) confirming HH/HL
    sw_ib2_pivot = bool(
        len(piv["swing_highs"]) >= 2
        and len(piv["swing_lows"]) >= 2
        and piv["swing_highs"][-1]["idx"] == n - 3
        and piv["swing_lows"][-1]["idx"] == n - 3
        and piv["swing_highs"][-1]["price"] > piv["swing_highs"][-2]["price"]
        and piv["swing_lows"][-1]["price"] > piv["swing_lows"][-2]["price"]
        and up_close
    )
    # T33: MA alignment 5 > 20 > 60 — exact parity with vectorized matrix (& up_close)
    t33 = bool(sma5 is not None and sma20 is not None and sma60 is not None and sma5 > sma20 > sma60 and up_close)
    # T34: sustained 52-week near-high trend following (non-parabolic)
    hi_250 = max(highs[max(0, n - 251):-1]) if n >= 120 else None
    t34 = bool(
        n >= 120
        and hi_250 is not None
        and sma20 is not None
        and sma60 is not None
        and sma20_prev is not None
        and cur["close"] >= hi_250 * 0.95
        and cur["close"] > sma20 > sma60
        and sma20 > sma20_prev
        and up_close
        and vol3["rel_vol_20d"] is not None
        and rel_vol >= 1.0
        and not overheat["parabolic_overheat"]
    )

    # 8 swing complements
    sw_box_bottom = bool(
        n >= 21 and box_pct <= 16.0 and box_lo > 0 and abs(cur["low"] - box_lo) / box_lo <= 0.03 and cur["close"] > cur["open"] and c_pos >= 0.55
    )
    prev_below_20 = n >= 22 and sma20 is not None and any(b["close"] < sma20 for b in sl[-10:-1])
    sw_reversal = bool(
        n >= 25 and sma20 is not None and sma60 is not None and sma20 < sma60 and prev_below_20 and cur["close"] > sma20 and rel_vol >= 1.25 and up_close
    )
    range5 = (max(highs[-6:-1]) - min(lows[-6:-1])) / closes[-2] if (n >= 21 and closes[-2] > 0) else 9.0
    range20 = (max(highs[-21:-1]) - min(lows[-21:-1])) / closes[-2] if (n >= 21 and closes[-2] > 0) else 1.0
    sw_squeeze = bool(n >= 21 and range20 > 0 and (range5 / range20) <= 0.50 and cur["close"] > max(highs[-6:-1]) and up_close)

    # P05: Earnings post-filing first orderly pullback (strictly rcept_dt < bar_date)
    ev_ctx = ctx.get("earnings_context")
    sw_earnings_pb = False
    if isinstance(ev_ctx, dict) and ev_ctx.get("available") and ev_ctx.get("earnings_positive"):
        rdt = str(ev_ctx.get("rcept_dt") or "")
        e_idx = next((i for i, b in enumerate(sl) if b["date"] > rdt), None)
        if e_idx is not None and e_idx >= 1 and 2 <= (n - 1 - e_idx) <= 15:
            pre_close = closes[e_idx - 1]
            react_end = min(n - 1, e_idx + 3)
            init_react_ok = pre_close > 0 and react_end > e_idx and max(closes[e_idx:react_end]) >= pre_close * 1.03
            post_peak = max(highs[e_idx : n - 1])
            pullback_low = min(lows[e_idx:n])
            orderly = post_peak > 0 and ((post_peak - pullback_low) / post_peak) <= 0.12
            support_floor = min(pre_close, sma20 * 0.97) if sma20 is not None else pre_close
            support_held = cur["low"] >= support_floor
            sw_earnings_pb = bool(
                init_react_ok
                and orderly
                and support_held
                and cur["close"] > prev["high"]
                and up_close
                and vol3["rel_vol_20d"] is not None
                and rel_vol >= 1.15
            )

    # P06: Sector rotation laggard/follower strength
    sec_ctx = ctx.get("sector_context")
    sw_sector_rot = False
    if isinstance(sec_ctx, dict) and sec_ctx.get("available"):
        sw_sector_rot = bool(
            sec_ctx.get("sector_turnover_rank", 99) <= 3
            and float(sec_ctx.get("sector_ret_20d_pct", -999.0)) > 0.0
            and bool(sec_ctx.get("leader_persists", False))
            and float(sec_ctx.get("sector_breadth_above_sma20", 0.0)) >= 0.50
            and float(sec_ctx.get("symbol_rs_vs_ks11_20d_pct", -999.0)) > 0.0
            and sma20 is not None
            and cur["close"] >= sma20
            and (cur["close"] / sma20 - 1.0) <= 0.10
            and up_close
            and vol3["rel_vol_20d"] is not None
            and rel_vol >= 1.10
        )

    # Office-worker swing 19-3: 60DMA support bounce
    sma60_lag10 = _sma(closes[:-10], 60) if n >= 70 else None
    sw_sma60_sup = bool(
        n >= 70
        and sma60 is not None
        and sma60_lag10 is not None
        and sma20 is not None
        and sma60 > sma60_lag10
        and sma20 >= sma60 * 0.97
        and abs(cur["low"] - sma60) / sma60 <= 0.03
        and cur["close"] >= sma60
        and prev["close"] <= sma60 * 1.04
        and up_close
        and vol3["rel_vol_20d"] is not None
        and rel_vol >= 1.0
    )

    # Position 21-3: Long-term PBV supply zone absorption breakout (strictly t-1 zones!)
    sw_pbv_bo = False
    if n >= 65 and sma20 is not None and cur["close"] > sma20 and vol3["rel_vol_20d"] is not None and rel_vol >= 1.35 and up_close:
        prev_pbv = compute_price_by_volume_zones(sl, n - 2, lookback=120, bins=24)
        res_zones = prev_pbv.get("resistance_zones") or []
        ref_zone_hi = float(res_zones[0]["high"]) if res_zones else prev_pbv.get("poc_price")
        if ref_zone_hi is not None and ref_zone_hi > 0:
            sw_pbv_bo = bool(prev["close"] <= ref_zone_hi and cur["close"] > ref_zone_hi)

    # System 20-3: Swing daily volatility contraction-expansion breakout
    sw_vol_bo = False
    if n >= 22 and sma20 is not None and cur["close"] > sma20 and vol3["rel_vol_20d"] is not None and rel_vol >= 1.30 and up_close:
        trs_prev = [
            max(sl[j]["high"] - sl[j]["low"], abs(sl[j]["high"] - sl[j - 1]["close"]), abs(sl[j]["low"] - sl[j - 1]["close"]))
            for j in range(max(1, n - 21), n - 1)
        ]
        if len(trs_prev) >= 20:
            atr5 = sum(trs_prev[-5:]) / 5.0
            atr14 = sum(trs_prev[-14:]) / 14.0
            atr20 = sum(trs_prev[-20:]) / 20.0
            sw_vol_bo = bool(
                atr20 > 0
                and (atr5 / atr20) <= 0.80
                and cur["close"] > prev["close"] + 1.0 * atr14
                and cur["close"] > prev["high"]
            )

    raw_signals = {
        "T12": t12,
        "T14": t14,
        "T15": t15,
        "T16": t16,
        "T17": t17,
        "T18": t18,
        "T22": t22,
        "T23": t23,
        "T24": t24,
        "T26": t26,
        "T27": t27,
        "T31": t31,
        "T32": t32,
        "T33": t33,
        "T34": t34,
        "SWING_BOX_BOTTOM": sw_box_bottom,
        "SWING_TREND_REVERSAL": sw_reversal,
        "SWING_SQUEEZE_BREAKOUT": sw_squeeze,
        "SWING_EARNINGS_PULLBACK": sw_earnings_pb,
        "SWING_SECTOR_ROTATION": sw_sector_rot,
        "SWING_SMA60_SUPPORT": sw_sma60_sup,
        "SWING_PBV_BREAKOUT": sw_pbv_bo,
        "SWING_VOLATILITY_BREAKOUT": sw_vol_bo,
        "SWING_IB2_PIVOT": sw_ib2_pivot,
    }

    combined_catalog = {**TECHNIQUE_CATALOG, **COMPLEMENT_SWING_CATALOG}
    matched_raw_ids = [tid for tid, hit in raw_signals.items() if hit]
    seen_dedup: set[str] = set()
    canonical_matched_ids: list[str] = []
    for tid in matched_raw_ids:
        dk = combined_catalog[tid]["dedup_key"]
        if dk not in seen_dedup:
            seen_dedup.add(dk)
            canonical_matched_ids.append(tid)

    market_ok = not market_weak
    bo10 = evaluate_breakout_10s_checklist(
        market_ok=market_ok,
        sector_ok=bool(ctx.get("sector_ok", True)),
        symbol_ok=bool(ctx.get("symbol_ok", True)),
        structure_breakout=any(
            raw_signals[k]
            for k in ("T12", "T14", "T15", "T17", "T34", "SWING_SQUEEZE_BREAKOUT", "SWING_PBV_BREAKOUT", "SWING_VOLATILITY_BREAKOUT")
        ),
        volume_confirmed=vol3["stage"] == "CONFIRMATION",
        no_fakeout_veto=not fakeout["hard_fakeout_veto"],
        entry_within_cap=bool(ctx.get("entry_within_cap", True)),
        invalidation_defined=True,
        sizing_within_budget=bool(ctx.get("sizing_within_budget", True)),
        mtf_aligned=(mtf["status"] == "ALIGNED" and mtf["higher_tf_weekly"] == "UP"),
    )
    pb12 = evaluate_pullback_12_checklist(
        market_ok=market_ok,
        uptrend_structure=t31 or t32 or t33,
        timeframe_locked=True,
        support_zone_clear=bool(pbv["support_zones"] or (sma20 is not None and abs(cur["low"] - sma20) / sma20 <= 0.04)),
        selling_volume_dried=vol3["stage"] == "CONTRACTION" or (vol3["vol_5_20_ratio"] is not None and vol3["vol_5_20_ratio"] <= 0.85),
        invalidation_defined=True,
        resume_trigger_defined=True,
        resume_confirmed=any(raw_signals[k] for k in ("T22", "T23", "T24", "T26", "T27", "SWING_EARNINGS_PULLBACK", "SWING_SMA60_SUPPORT")),
        rr_acceptable=bool(ctx.get("rr_acceptable", True)),
        stop_structural=True,
        sizing_recomputed=bool(ctx.get("sizing_recomputed", True)),
        no_mtf_conflict=mtf["status"] != "MTF_CONFLICT_WAIT",
    )

    return {
        "as_of_date": cur["date"],
        "catalog_size": len(TECHNIQUE_CATALOG),
        "raw_signals": raw_signals,
        "matched_raw_ids": matched_raw_ids,
        "matched_dedup_keys": sorted(seen_dedup),
        "canonical_matched_ids": canonical_matched_ids,
        "pivots": piv,
        "volume_3stage": vol3,
        "pbv_zones": pbv,
        "trend_overheat": overheat,
        "fakeout_7": fakeout,
        "mtf_3role": mtf,
        "breakout_10s": bo10,
        "pullback_12": pb12,
        "order_authorized": False,
    }


def evaluate_all_33_techniques(
    bars: list[dict[str, Any]],
    end: int | None = None,
    *,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Backward-compatible alias for `evaluate_all_techniques`."""
    return evaluate_all_techniques(bars, end=end, context=context)


def analyze_symbol_technicals(
    symbol: str,
    bars: list[dict[str, Any]],
    *,
    data_cutoff: str,
    end: int | None = None,
    context: dict[str, Any] | None = None,
    as_of_kst: str | None = None,
    registry: dict[str, Any] | None = None,
) -> AnalysisEnvelope:
    """Wrap causal 38-technique + 8 swing complement analysis into an immutable `AnalysisEnvelope`."""
    ts = as_of_kst or _now_kst()
    reg = registry if isinstance(registry, dict) else load_calibrated_registry()
    cal_ver = str(reg.get("version") or "v0-uncalibrated")

    if not bars or len(bars) < 25:
        return make_unknown_envelope(
            "technical",
            as_of_kst=ts,
            data_cutoff=data_cutoff,
            missing_fields=("bars_min_25",),
            rule_ids=("MNF-TEC-005", "MNF-TEC-016"),
            evidence={"symbol": symbol, "bars_count": len(bars) if bars else 0},
            calibrated_version=cal_ver,
        )

    res = evaluate_all_techniques(bars, end=end, context=context)
    canonical = res["canonical_matched_ids"]
    canonical_set = set(canonical)
    mtf_up_aligned = (
        res["mtf_3role"]["higher_tf_weekly"] == "UP"
        and res["mtf_3role"]["status"] == "ALIGNED"
    )
    policies = get_promoted_strategy_policies(reg)
    matched_strategy_policies: list[dict[str, Any]] = []
    routing_promoted_hits: list[str] = []
    promoted_hits: list[str] = []
    for pol in policies:
        if pol["base_technique"] in canonical_set and (not pol["require_weekly_mtf_up"] or mtf_up_aligned):
            matched_strategy_policies.append(pol)
            routing_promoted_hits.append(pol["strategy_id"])
            if pol["strategy_id"] not in promoted_hits:
                promoted_hits.append(pol["strategy_id"])
    # Preserve ranking-only technical.* promoted_matched_ids visibility
    for tid in canonical:
        base_key = f"technical.{tid}"
        mtf_key = f"technical.{tid}+weekly_mtf"
        if is_feature_promoted(base_key, registry=reg) and tid not in promoted_hits:
            promoted_hits.append(tid)
        elif mtf_up_aligned and is_feature_promoted(mtf_key, registry=reg):
            lbl = f"{tid}+weekly_mtf"
            if lbl not in promoted_hits:
                promoted_hits.append(lbl)

    hard_veto_reasons: list[str] = []
    if res["fakeout_7"]["hard_fakeout_veto"]:
        hard_veto_reasons.append("fakeout_multi_signal_block")

    missing_fields: list[str] = []
    if res["mtf_3role"]["status"] == "UNCONFIRMED":
        missing_fields.append("weekly_history_20w")

    if hard_veto_reasons:
        verdict = "HARD_VETO"
        routing_tier = "BLOCK"
    elif res["mtf_3role"]["status"] == "MTF_CONFLICT_WAIT":
        verdict = "WAIT"
        routing_tier = "REPORT_ONLY"
    elif canonical:
        verdict = "PASS"
        if routing_promoted_hits:
            max_cap = max(float(p.get("routing_risk_cap_r", 0.25)) for p in matched_strategy_policies)
            chk_ok = res["breakout_10s"]["verdict"] == "PASS" or res["pullback_12"]["verdict"] == "PASS"
            routing_tier = "1.0R" if (max_cap >= 1.0 and chk_ok) else "0.25R"
        else:
            routing_tier = "REPORT_ONLY"
    else:
        verdict = "WATCH"
        routing_tier = "REPORT_ONLY"

    rule_ids = [
        "MNF-TEC-005",
        "MNF-TEC-007",
        "MNF-TEC-009",
        "MNF-TEC-010",
        "MNF-TEC-011",
        "MNF-TEC-016",
        "MNF-TEC-017",
        "MNF-TEC-018",
        "MNF-TEC-036",
    ]
    if res["mtf_3role"]["status"] == "MTF_CONFLICT_WAIT":
        res["wait_reason"] = "MTF_CONFLICT_WAIT"

    return AnalysisEnvelope(
        module="technical",
        as_of_kst=ts,
        data_cutoff=data_cutoff,
        verdict=verdict,
        routing_tier=routing_tier,
        hard_veto_reasons=tuple(hard_veto_reasons),
        missing_fields=tuple(missing_fields),
        rule_ids=tuple(rule_ids),
        evidence={
            "symbol": symbol,
            "promoted_matched_ids": promoted_hits,
            "routing_promoted_ids": routing_promoted_hits,
            "matched_strategy_policies": matched_strategy_policies,
            **res,
        },
        calibrated_version=cal_ver,
        order_authorized=False,
    )


def analyze_symbol_technicals_from_pit(
    symbol: str,
    data_cutoff: str,
    *,
    db_path: Path | None = None,
    as_of_kst: str | None = None,
    registry: dict[str, Any] | None = None,
    precomputed_sector_map: dict[str, Any] | None = None,
    earnings_context: dict[str, Any] | None = None,
    sector_context: dict[str, Any] | None = None,
    conn=None,
    precomputed_bars: list[dict[str, Any]] | None = None,
    precomputed_index_bars: list[dict[str, Any]] | None = None,
) -> AnalysisEnvelope:
    """Read strictly PIT bars & optional earnings/sector contexts from SQLite read-only."""
    ts = as_of_kst or _now_kst()
    reg = registry if isinstance(registry, dict) else load_calibrated_registry()
    cal_ver = str(reg.get("version") or "v0-uncalibrated")
    owns_conn = conn is None
    eff_conn = conn if conn is not None else open_readonly(db_path)
    if eff_conn is None:
        return make_unknown_envelope(
            "technical",
            as_of_kst=ts,
            data_cutoff=data_cutoff,
            missing_fields=("pit_db_missing",),
            rule_ids=("MNF-TEC-005",),
            evidence={"symbol": symbol},
            calibrated_version=cal_ver,
        )
    try:
        if precomputed_bars is not None:
            loaded = {"bars": precomputed_bars, "index_bars": precomputed_index_bars or []}
        else:
            loaded = load_symbol_bars_as_of(eff_conn, symbol, data_cutoff, lookback=260)
        eff_earnings = (
            earnings_context
            if earnings_context is not None
            else load_earnings_events_as_of(eff_conn, symbol, data_cutoff, lookback_days=45)
        )
        eff_sector = (
            sector_context
            if sector_context is not None
            else load_sector_rotation_context_as_of(
                eff_conn, symbol, data_cutoff, lookback_days=25, precomputed_map=precomputed_sector_map
            )
        )
    finally:
        if owns_conn:
            eff_conn.close()

    # Infer market_weak strictly causally from KS11 20/60 SMA
    idx_bars = loaded.get("index_bars") or []
    market_weak = False
    if len(idx_bars) >= 60:
        ic = [b["close"] for b in idx_bars]
        market_weak = ic[-1] < (sum(ic[-20:]) / 20.0) and (sum(ic[-20:]) / 20.0) < (sum(ic[-60:]) / 60.0)

    return analyze_symbol_technicals(
        symbol,
        loaded.get("bars") or [],
        data_cutoff=data_cutoff,
        context={
            "market_weak": market_weak,
            "earnings_context": eff_earnings,
            "sector_context": eff_sector,
        },
        as_of_kst=ts,
        registry=reg,
    )
