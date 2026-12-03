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
