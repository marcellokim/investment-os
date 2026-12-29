"""Daily OHLC execution assumptions used by the Lean backtest."""


def protection(bar, entry, rules, *, opening):
    loss, gain = rules["stop_loss"], rules["take_profit"]
    stop = entry * (1 - loss) if loss is not None else None
    target = entry * (1 + gain) if gain is not None else None
    if opening:
        if stop is not None and bar["open"] <= stop:
            return bar["open"], "stop_gap"
        if target is not None and bar["open"] >= target:
            return bar["open"], "target_gap"
    else:
        if stop is not None and bar["low"] <= stop:
            return stop, "stop"
        if target is not None and bar["high"] >= target:
            return target, "target"
    return None


def is_price_limit_locked(bar, prev_close, *, side):
    """Detect KRX +/-30% daily limit lock where execution cannot fill (`buy` upper / `sell` lower)."""
    if side not in ("buy", "sell"):
        raise ValueError("side must be 'buy' or 'sell'")
    if prev_close <= 0:
        raise ValueError("prev_close must be positive")
    high, low = bar["high"], bar["low"]
    if high != low:
        return False
    if side == "buy":
        return high >= prev_close * 1.295
    return low <= prev_close * 0.705
