"""Unified multi-regime strategy library (Playbook 02 §3 v0.1-v1.0).

Pure Decimal deterministic signal & allocation primitives.
Always returns advisory/target structures only (`order_authorized: False`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Context, Decimal, InvalidOperation, localcontext

DEFAULT_CASH_FLOOR_BY_GRADE = {
    "A": Decimal("0.00"),
    "B": Decimal("0.30"),
    "C": Decimal("1.00"),
    "D": Decimal("1.00"),
}


def _to_dec(value: object, field: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{field} cannot be boolean")
    try:
        val = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"invalid decimal for {field}") from exc
    if not val.is_finite():
        raise ValueError(f"{field} must be finite")
    return val


def _dec_series(values: Sequence[object], field: str, *, positive_only: bool = True) -> list[Decimal]:
    out = [_to_dec(v, field) for v in values]
    if positive_only and any(v <= 0 for v in out):
        raise ValueError(f"{field} values must be positive")
    return out


def _fmt(val: Decimal | None, places: str = "0.0001") -> str | None:
    if val is None:
        return None
    return format(val.quantize(Decimal(places)), "f")


def evaluate_trend_regime(
    closes: Sequence[object],
    *,
    ma_period: int = 120,
    slope_lag: int = 5,
    prior_regime: str = "neutral",
) -> dict:
    """Evaluate 120-day (configurable) SMA regime with strict warm-up and equality-hold policy."""
    if type(ma_period) is not int or ma_period < 2:
        raise ValueError("ma_period must be an integer >= 2")
    if type(slope_lag) is not int or slope_lag < 1:
        raise ValueError("slope_lag must be an integer >= 1")
    series = _dec_series(closes, "closes")
    if len(series) < ma_period:
        return {
            "regime": "warmup",
            "ma_period": ma_period,
            "bars": len(series),
            "sma": None,
            "close_vs_sma_pct": None,
            "slope": None,
            "target_exposure": "0.00",
            "order_authorized": False,
        }

    with localcontext(Context(prec=38)):
        latest = series[-1]
        sma = sum(series[-ma_period:]) / Decimal(ma_period)
        diff_pct = (latest / sma - Decimal(1)) * Decimal(100)
        slope = None
        if len(series) >= ma_period + slope_lag:
            prev_sma = sum(series[-ma_period - slope_lag : -slope_lag]) / Decimal(ma_period)
            ratio = (sma - prev_sma) / prev_sma
            if ratio > Decimal("0.001"):
                slope = "rising"
            elif ratio < Decimal("-0.001"):
                slope = "falling"
            else:
                slope = "flat"
        if latest > sma:
            regime = "uptrend"
            target_exposure = "1.00"
        elif latest < sma:
            regime = "downtrend"
            target_exposure = "0.00"
        else:
            regime = prior_regime
            target_exposure = "1.00" if prior_regime == "uptrend" else "0.00"

    return {
        "regime": regime,
        "ma_period": ma_period,
        "bars": len(series),
        "latest_close": format(latest.normalize(), "f"),
        "sma": _fmt(sma, "0.01"),
        "close_vs_sma_pct": _fmt(diff_pct, "0.01"),
        "slope": slope,
        "target_exposure": target_exposure,
        "order_authorized": False,
    }


def rank_relative_strength(
    symbol_closes: Mapping[str, Sequence[object]],
    benchmark_closes: Sequence[object],
    *,
    lookback: int = 20,
    top_k: int = 3,
) -> dict:
    """Rank symbols deterministically by excess return vs benchmark over `lookback` bars."""
    if type(lookback) is not int or lookback < 1:
        raise ValueError("lookback must be an integer >= 1")
    if type(top_k) is not int or top_k < 1:
        raise ValueError("top_k must be an integer >= 1")
    bench = _dec_series(benchmark_closes, "benchmark_closes")
    if len(bench) < lookback + 1:
        return {
            "status": "warmup",
            "lookback": lookback,
            "benchmark_return_pct": None,
            "rankings": [],
            "selected": [],
            "order_authorized": False,
        }

    with localcontext(Context(prec=38)):
        bench_ret = (bench[-1] / bench[-lookback - 1] - Decimal(1)) * Decimal(100)
        scored: list[tuple[Decimal, str, dict]] = []
        insufficient: list[str] = []
        for sym in sorted(symbol_closes):
            vals = _dec_series(symbol_closes[sym], f"closes[{sym}]")
            if len(vals) < lookback + 1:
                insufficient.append(sym)
                continue
            sym_ret = (vals[-1] / vals[-lookback - 1] - Decimal(1)) * Decimal(100)
            excess = sym_ret - bench_ret
            scored.append((excess, sym, {
                "symbol": sym,
                "return_pct": _fmt(sym_ret, "0.01"),
                "excess_return_pct": _fmt(excess, "0.01"),
            }))
        scored.sort(key=lambda item: (-item[0], item[1]))
        rankings = [{**row, "rank": idx + 1} for idx, (_, _, row) in enumerate(scored)]
        selected = [row["symbol"] for row in rankings[:top_k] if Decimal(row["excess_return_pct"]) > 0]

    return {
        "status": "ok",
        "lookback": lookback,
        "benchmark_return_pct": _fmt(bench_ret, "0.01"),
        "rankings": rankings,
        "selected": selected,
        "insufficient_history": insufficient,
        "order_authorized": False,
    }


def evaluate_mean_reversion(
    closes: Sequence[object],
    *,
    rsi_period: int = 14,
    oversold: Decimal = Decimal("25"),
    overbought: Decimal = Decimal("70"),
    bars_since_trend_exit: int | None = None,
    trend_exit_cooldown_bars: int = 5,
) -> dict:
    """Compute Wilder/SMA-style RSI-14 with hard anti-whipsaw block after trend exit (02 §3)."""
    if type(rsi_period) is not int or rsi_period < 2:
        raise ValueError("rsi_period must be an integer >= 2")
    if type(trend_exit_cooldown_bars) is not int or trend_exit_cooldown_bars < 0:
        raise ValueError("trend_exit_cooldown_bars must be nonnegative")
    ov_sold = _to_dec(oversold, "oversold")
    ov_bought = _to_dec(overbought, "overbought")
    if not Decimal(0) < ov_sold < ov_bought < Decimal(100):
        raise ValueError("require 0 < oversold < overbought < 100")
    series = _dec_series(closes, "closes")
    if len(series) < rsi_period + 1:
        return {
            "rsi": None,
            "signal": "warmup",
            "eligible": False,
            "order_authorized": False,
        }

    with localcontext(Context(prec=38)):
        recent = series[-(rsi_period + 1) :]
        gains = Decimal(0)
        losses = Decimal(0)
        for idx in range(1, len(recent)):
            delta = recent[idx] - recent[idx - 1]
            if delta > 0:
                gains += delta
            elif delta < 0:
                losses += -delta
        avg_gain = gains / Decimal(rsi_period)
        avg_loss = losses / Decimal(rsi_period)
        if avg_loss == 0:
            rsi = Decimal(100) if avg_gain > 0 else Decimal(50)
        elif avg_gain == 0:
            rsi = Decimal(0)
        else:
            rs = avg_gain / avg_loss
            rsi = Decimal(100) - (Decimal(100) / (Decimal(1) + rs))

    if bars_since_trend_exit is not None and bars_since_trend_exit <= trend_exit_cooldown_bars:
        return {
            "rsi": _fmt(rsi, "0.01"),
            "signal": "blocked_after_trend_exit",
            "eligible": False,
            "bars_since_trend_exit": bars_since_trend_exit,
            "order_authorized": False,
        }
    if rsi <= ov_sold:
        signal = "oversold_candidate"
        eligible = True
    elif rsi >= ov_bought:
        signal = "overbought"
        eligible = False
    else:
        signal = "neutral"
        eligible = False
    return {
        "rsi": _fmt(rsi, "0.01"),
        "signal": signal,
        "eligible": eligible,
        "order_authorized": False,
    }


def compute_volatility_target_weight(
    daily_returns: Sequence[object],
    *,
    target_annual_vol: object = Decimal("0.15"),
    max_weight: object = Decimal("0.25"),
    min_weight: object = Decimal("0.00"),
    min_obs: int = 20,
) -> dict:
    """Scale target portfolio weight inversely with realized annualized volatility."""
    tvol = _to_dec(target_annual_vol, "target_annual_vol")
    max_w = _to_dec(max_weight, "max_weight")
    min_w = _to_dec(min_weight, "min_weight")
    if tvol <= 0 or not Decimal(0) <= min_w <= max_w <= Decimal(1):
        raise ValueError("invalid volatility targeting weight/vol bounds")
    rets = [_to_dec(r, "daily_returns") for r in daily_returns]
    if len(rets) < min_obs or len(rets) < 2:
        return {
            "status": "insufficient_data",
            "realized_annual_vol": None,
            "target_weight": _fmt(min_w, "0.0000"),
            "order_authorized": False,
        }

    window = rets[-min_obs:]
    with localcontext(Context(prec=38)):
        n = Decimal(len(window))
        mean = sum(window) / n
        var = sum((r - mean) * (r - mean) for r in window) / (n - Decimal(1))
        if var <= 0:
            return {
                "status": "zero_volatility",
                "realized_annual_vol": "0.0000",
                "target_weight": _fmt(max_w, "0.0000"),
                "order_authorized": False,
            }
        annual_vol = var.sqrt() * Decimal(252).sqrt()
        raw_weight = tvol / annual_vol
        weight = max(min_w, min(max_w, raw_weight))

    return {
        "status": "ok",
        "realized_annual_vol": _fmt(annual_vol, "0.0000"),
        "uncapped_weight": _fmt(raw_weight, "0.0000"),
        "target_weight": _fmt(weight, "0.0000"),
        "order_authorized": False,
    }


def compute_trailing_stop(
    prior_stop: object,
    peak_price: object,
    atr_14: object | None = None,
    *,
    atr_mult: object = Decimal("2.5"),
    pct_trail: object | None = None,
    structure_support: object | None = None,
) -> dict:
    """Compute next trailing stop preserving monotonic non-loosening ratchet invariant."""
    prev_stop = _to_dec(prior_stop, "prior_stop")
    peak = _to_dec(peak_price, "peak_price")
    if prev_stop <= 0 or peak <= 0:
        raise ValueError("prior_stop and peak_price must be positive")
    mult = _to_dec(atr_mult, "atr_mult")
    if mult <= 0:
        raise ValueError("atr_mult must be positive")

    candidates = [prev_stop]
    if atr_14 is not None:
        atr_val = _to_dec(atr_14, "atr_14")
        if atr_val <= 0:
            raise ValueError("atr_14 must be positive")
        cand = peak - atr_val * mult
        if cand > 0:
            candidates.append(cand)
    if pct_trail is not None:
        pct_val = _to_dec(pct_trail, "pct_trail")
        if not Decimal(0) < pct_val < Decimal(1):
            raise ValueError("pct_trail must lie in (0, 1)")
        candidates.append(peak * (Decimal(1) - pct_val))
    if structure_support is not None:
        sup = _to_dec(structure_support, "structure_support")
        if sup > 0:
            candidates.append(sup)

    next_stop = max(candidates)
    return {
        "prior_stop": format(prev_stop.normalize(), "f"),
        "next_stop": _fmt(next_stop, "0.01"),
        "ratcheted_up": next_stop > prev_stop,
        "order_authorized": False,
    }


def evaluate_pyramid_add(
    position: Mapping[str, object],
    current_price: object,
    new_stop: object,
    *,
    portfolio_open_risk_krw: object,
    max_portfolio_open_risk_krw: object,
    max_position_value_krw: object,
    cost_per_unit: object = Decimal(0),
    max_tranches: int = 3,
) -> dict:
    """Authorize at most one pyramid add-on ONLY while profitable and within Open R / value caps."""
    if type(max_tranches) is not int or max_tranches < 1:
        raise ValueError("max_tranches must be a positive integer")
    state = str(position.get("state") or "maintain")
    qty_held = int(position["quantity"])
    avg_entry = _to_dec(position["avg_entry"], "avg_entry")
    prior_stop = _to_dec(position["prior_stop"], "prior_stop")
    tranches_used = int(position.get("tranches_used", 1))

    cur_px = _to_dec(current_price, "current_price")
    nxt_stop = _to_dec(new_stop, "new_stop")
    open_r = _to_dec(portfolio_open_risk_krw, "portfolio_open_risk_krw")
    max_open_r = _to_dec(max_portfolio_open_risk_krw, "max_portfolio_open_risk_krw")
    max_pos_val = _to_dec(max_position_value_krw, "max_position_value_krw")
    fee = _to_dec(cost_per_unit, "cost_per_unit")

    def _blocked(reason: str) -> dict:
        return {"eligible": False, "reason": reason, "add_quantity": 0, "order_authorized": False}

    if state in {"watch", "reduce", "exit"}:
        return _blocked(f"position_state_blocks_add:{state}")
    if tranches_used >= max_tranches:
        return _blocked("max_tranches_reached")
    if cur_px <= avg_entry:
        return _blocked("must_be_in_profit_never_average_down")
    if nxt_stop < prior_stop:
        return _blocked("new_stop_loosens_prior_stop")
    if nxt_stop >= cur_px:
        return _blocked("new_stop_at_or_above_current_price")

    with localcontext(Context(prec=38)):
        unit_r = cur_px - nxt_stop + fee
        rem_open_r = max_open_r - open_r
        rem_value = max_pos_val - (cur_px * Decimal(qty_held))
        if rem_open_r <= 0 or rem_value <= 0:
            return _blocked("portfolio_or_position_cap_exhausted")
        by_r = int(rem_open_r // unit_r)
        by_val = int(rem_value // cur_px)
        add_qty = min(by_r, by_val)
        if add_qty <= 0:
            return _blocked("zero_add_capacity")
        added_r = unit_r * Decimal(add_qty)

    return {
        "eligible": True,
        "reason": "ok",
        "add_quantity": add_qty,
        "new_total_quantity": qty_held + add_qty,
        "added_open_risk_krw": _fmt(added_r, "0.01"),
        "next_stop": _fmt(nxt_stop, "0.01"),
        "order_authorized": False,
    }


def resolve_portfolio_allocation(
    signals: Sequence[Mapping[str, object]],
    *,
    emergency_halt: bool = False,
    regime_grade: str = "B",
    holdings: Sequence[Mapping[str, object]] = (),
    max_gross_exposure: object = Decimal("1.00"),
    cash_floor_by_grade: Mapping[str, object] | None = None,
) -> dict:
    """Resolve strategy conflicts cleanly under 03 §7.3 strict hierarchy and TAA cash floors."""
    if type(emergency_halt) is not bool:
        raise ValueError("emergency_halt must be a boolean")
    floors = dict(DEFAULT_CASH_FLOOR_BY_GRADE)
    if cash_floor_by_grade is not None:
        for grade, val in cash_floor_by_grade.items():
            floors[str(grade)] = _to_dec(val, f"cash_floor[{grade}]")
    if regime_grade not in floors:
        raise ValueError(f"unknown regime_grade: {regime_grade}")

    max_gross = _to_dec(max_gross_exposure, "max_gross_exposure")
    cash_floor = floors[regime_grade]
    allowable_gross = max(Decimal(0), min(max_gross, Decimal(1) - cash_floor))

    exits: set[str] = set()
    actions: list[dict] = []
    suppressed: list[dict] = []
    entries: list[dict] = []

    held_weight = sum((_to_dec(row.get("weight", "0"), "holding.weight") for row in holdings), Decimal(0))

    # Pass 1: emergency halt & exits always take top priority.
    for sig in signals:
        kind = str(sig.get("kind") or "")
        sym = str(sig.get("symbol") or "")
        if kind in {"protection_exit", "trend_exit"}:
            exits.add(sym)
            actions.append({**dict(sig), "priority": 2, "accepted": True})

    # Pass 2: evaluate holding management and suppress conflicting entries.
    for sig in signals:
        kind = str(sig.get("kind") or "")
        sym = str(sig.get("symbol") or "")
        if kind in {"protection_exit", "trend_exit"}:
            continue
        if emergency_halt:
            suppressed.append({**dict(sig), "reason": "emergency_halt"})
            continue
        if kind == "holding_management":
            actions.append({**dict(sig), "priority": 3, "accepted": True})
            continue
        if kind in {"new_entry", "mean_reversion_entry", "pyramid_add"}:
            if sym in exits:
                suppressed.append({**dict(sig), "reason": "conflict_suppressed_by_exit"})
                continue
            entries.append(dict(sig))
        else:
            suppressed.append({**dict(sig), "reason": f"unknown_signal_kind:{kind}"})

    with localcontext(Context(prec=38)):
        remaining_budget = max(Decimal(0), allowable_gross - held_weight)
        requested_entry_weight = sum((_to_dec(e.get("weight", "0"), "entry.weight") for e in entries), Decimal(0))
        scale = Decimal(1)
        if remaining_budget == 0:
            scale = Decimal(0)
        elif requested_entry_weight > remaining_budget and requested_entry_weight > 0:
            scale = remaining_budget / requested_entry_weight

        accepted_entry_weight = Decimal(0)
        for entry in entries:
            w = _to_dec(entry.get("weight", "0"), "entry.weight") * scale
            if w <= 0:
                suppressed.append({**entry, "reason": "taa_cash_floor_or_exposure_cap"})
                continue
            accepted_entry_weight += w
            actions.append({
                **entry,
                "priority": 4,
                "accepted": True,
                "allocated_weight": _fmt(w, "0.0000"),
            })

        total_exposure = min(Decimal(1), max(Decimal(0), held_weight + accepted_entry_weight))
        target_cash_weight = max(Decimal(0), Decimal(1) - total_exposure)

    return {
        "emergency_halt": emergency_halt,
        "regime_grade": regime_grade,
        "cash_floor": _fmt(cash_floor, "0.0000"),
        "allowable_gross_exposure": _fmt(allowable_gross, "0.0000"),
        "gross_exposure": _fmt(total_exposure, "0.0000"),
        "target_cash_weight": _fmt(target_cash_weight, "0.0000"),
        "actions": actions,
        "suppressed": suppressed,
        "order_authorized": False,
    }
