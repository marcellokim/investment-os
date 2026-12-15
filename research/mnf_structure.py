"""Look-ahead-free confirmed daily chart structure observer for MNF Stage-1."""

from __future__ import annotations

from decimal import Context, Decimal, localcontext


def _fmt(value: Decimal | None, places: int = 4) -> str | None:
    if value is None:
        return None
    return f"{value:.{places}f}"


def _sma(closes: list[Decimal], window: int) -> Decimal | None:
    if len(closes) < window:
        return None
    return sum(closes[-window:]) / Decimal(window)


def _slope(closes: list[Decimal], window: int, lag: int = 5) -> str | None:
    if len(closes) < window + lag:
        return None
    curr = sum(closes[-window:]) / Decimal(window)
    prev = sum(closes[-window - lag : -lag]) / Decimal(window)
    if prev <= 0:
        return None
    diff_ratio = (curr - prev) / prev
    if diff_ratio > Decimal("0.001"):
        return "rising"
    if diff_ratio < Decimal("-0.001"):
        return "falling"
    return "flat"


def analyze_daily_structure(
    stock_csv: bytes,
    end: int,
    *,
    turnover_by_day: dict[str, int] | None = None,
    pivot_k: int = 2,
) -> dict:
    """Compute strictly backward-looking MNF price structure, SMA alignment, volume, and ATR compression."""
    if type(end) is not int or end < 0:
        raise ValueError("end index must be a nonnegative integer")
    if type(pivot_k) is not int or not 1 <= pivot_k <= 5:
        raise ValueError("pivot_k must be an integer in [1, 5]")

    lines = bytes(stock_csv).splitlines()
    if end >= len(lines):
        raise ValueError("end index exceeds available rows")

    # Strictly ignore rows after `end` to guarantee zero look-ahead.
    sliced = lines[: end + 1]
    days: list[str] = []
    opens: list[Decimal] = []
    highs: list[Decimal] = []
    lows: list[Decimal] = []
    closes: list[Decimal] = []
    vols: list[Decimal] = []

    for line in sliced:
        parts = line.decode("ascii").split(",")
        if len(parts) != 6:
            raise ValueError("invalid daily CSV row width")
        days.append(parts[0])
        o, h, low, c, v = (Decimal(parts[i]) for i in range(1, 6))
        opens.append(o)
        highs.append(h)
        lows.append(low)
        closes.append(c)
        vols.append(v)

    with localcontext(Context(prec=38)):
        n_bars = len(closes)
        latest_h, latest_l, latest_c, latest_v = highs[-1], lows[-1], closes[-1], vols[-1]

        # Right-k-bar confirmed swing highs & lows (only indices i <= end - k).
        swing_highs: list[dict] = []
        swing_lows: list[dict] = []
        for idx in range(pivot_k, n_bars - pivot_k):
            left_h = highs[idx - pivot_k : idx]
            right_h = highs[idx + 1 : idx + pivot_k + 1]
            if all(highs[idx] > x for x in left_h) and all(highs[idx] >= x for x in right_h) and any(
                highs[idx] > x for x in right_h
            ):
                swing_highs.append({"date": days[idx], "price": str(highs[idx])})
            left_l = lows[idx - pivot_k : idx]
            right_l = lows[idx + 1 : idx + pivot_k + 1]
            if all(lows[idx] < x for x in left_l) and all(lows[idx] <= x for x in right_l) and any(
                lows[idx] < x for x in right_l
            ):
                swing_lows.append({"date": days[idx], "price": str(lows[idx])})

        pivot_structure = "insufficient_bars"
        if len(swing_highs) >= 2 and len(swing_lows) >= 2:
            h1, h2 = Decimal(swing_highs[-2]["price"]), Decimal(swing_highs[-1]["price"])
            l1, l2 = Decimal(swing_lows[-2]["price"]), Decimal(swing_lows[-1]["price"])
            if h2 > h1 and l2 > l1:
                pivot_structure = "HH_HL"
            elif h2 < h1 and l2 < l1:
                pivot_structure = "LH_LL"
            else:
                pivot_structure = "mixed"

        sma5 = _sma(closes, 5)
        sma20 = _sma(closes, 20)
        sma60 = _sma(closes, 60)
        sma20_slope = _slope(closes, 20)
        sma60_slope = _slope(closes, 60)

        if sma60 is None:
            sma_alignment = "insufficient_for_60"
        elif sma5 is not None and sma20 is not None and sma5 > sma20 > sma60:
            sma_alignment = "bullish_aligned"
        elif sma5 is not None and sma20 is not None and sma5 < sma20 < sma60:
            sma_alignment = "bearish_aligned"
        else:
            sma_alignment = "mixed"

        close_vs_sma20 = ((latest_c / sma20 - 1) * 100) if sma20 is not None else None
        close_vs_sma60 = ((latest_c / sma60 - 1) * 100) if sma60 is not None else None

        close_pos: Decimal | None = None
        if latest_h > latest_l:
            close_pos = (latest_c - latest_l) / (latest_h - latest_l)
            if close_pos >= Decimal("0.70"):
                close_quality = "strong_close"
            elif close_pos >= Decimal("0.40"):
                close_quality = "mid_close"
            else:
                close_quality = "weak_close"
        else:
            close_quality = "flat_bar"

        tr_values: list[Decimal] = []
        for idx in range(1, n_bars):
            tr = max(
                highs[idx] - lows[idx],
                abs(highs[idx] - closes[idx - 1]),
                abs(lows[idx] - closes[idx - 1]),
            )
            tr_values.append(tr)
        atr_14 = (sum(tr_values[-14:]) / Decimal(14)) if len(tr_values) >= 14 else None
        atr_14_pct = (atr_14 / latest_c * 100) if atr_14 is not None else None
        atr_comp: Decimal | None = None
        if len(tr_values) >= 20:
            atr5 = sum(tr_values[-5:]) / Decimal(5)
            atr20 = sum(tr_values[-20:]) / Decimal(20)
            if atr20 > 0:
                atr_comp = atr5 / atr20

        up_vol = Decimal(0)
        down_vol = Decimal(0)
        vol_start = max(1, n_bars - 20)
        for idx in range(vol_start, n_bars):
            if closes[idx] > closes[idx - 1]:
                up_vol += vols[idx]
            elif closes[idx] < closes[idx - 1]:
                down_vol += vols[idx]
        up_down_vol_ratio = (up_vol / down_vol) if down_vol > 0 else None

        rel_vol: Decimal | None = None
        upper_exhaustion = False
        box_compression = False
        sweep_recovery = False
        weak_bounce = False
        avg_turnover_20d: Decimal | None = None
        turnover_basis = "unavailable"

        if n_bars >= 21:
            prior_vols = vols[-21:-1]
            if all(v > 0 for v in prior_vols):
                prior_avg_vol = sum(prior_vols) / Decimal(20)
                if prior_avg_vol > 0:
                    rel_vol = latest_v / prior_avg_vol
            prior_20_high = max(highs[-21:-1])
            prior_20_low = min(lows[-21:-1])

            if (
                rel_vol is not None
                and rel_vol >= Decimal("1.8")
                and latest_h >= prior_20_high * Decimal("0.97")
                and close_pos is not None
                and close_pos <= Decimal("0.35")
            ):
                upper_exhaustion = True

            higher_lows_5d = min(lows[-5:]) > min(lows[-20:-5])
            if atr_comp is not None and atr_comp <= Decimal("0.70") and higher_lows_5d:
                box_compression = True

            if latest_l < prior_20_low and latest_c > prior_20_low and close_pos is not None and close_pos >= Decimal("0.60"):
                sweep_recovery = True

            if (
                sma20 is not None
                and latest_c > closes[-2]
                and latest_c < sma20
                and rel_vol is not None
                and rel_vol < Decimal("0.75")
            ):
                weak_bounce = True

            prior_days = days[-21:-1]
            if (
                isinstance(turnover_by_day, dict)
                and all(isinstance(turnover_by_day.get(d), int) and turnover_by_day[d] >= 0 for d in prior_days)
            ):
                avg_turnover_20d = Decimal(sum(turnover_by_day[d] for d in prior_days)) / Decimal(20)
                turnover_basis = "provider_acml_tr_pbmn"
            elif all(v > 0 for v in prior_vols):
                avg_turnover_20d = sum(closes[-21 + i] * vols[-21 + i] for i in range(20)) / Decimal(20)
                turnover_basis = "adjusted_close_x_volume_proxy"

        return {
            "bars_analyzed": n_bars,
            "pivot_k": pivot_k,
            "confirmed_swing_highs": swing_highs[-2:],
            "confirmed_swing_lows": swing_lows[-2:],
            "pivot_structure": pivot_structure,
            "sma_5": _fmt(sma5),
            "sma_20": _fmt(sma20),
            "sma_60": _fmt(sma60),
            "sma_20_slope": sma20_slope,
            "sma_60_slope": sma60_slope,
            "sma_alignment": sma_alignment,
            "close_vs_sma20_pct": _fmt(close_vs_sma20, 2),
            "close_vs_sma60_pct": _fmt(close_vs_sma60, 2),
            "close_position_in_range": _fmt(close_pos),
            "close_quality": close_quality,
            "up_down_volume_ratio_20d": _fmt(up_down_vol_ratio),
            "atr_14": _fmt(atr_14),
            "atr_14_pct": _fmt(atr_14_pct, 2),
            "atr_compression_ratio": _fmt(atr_comp),
            "upper_exhaustion_warning": upper_exhaustion,
            "box_compression_signal": box_compression,
            "sweep_recovery_signal": sweep_recovery,
            "weak_bounce_warning": weak_bounce,
            "avg_turnover_krw_20d": _fmt(avg_turnover_20d),
            "turnover_basis": turnover_basis,
        }
