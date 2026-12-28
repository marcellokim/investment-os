"""Pure-stdlib KRX market micro-rules shared by sizing, IR compilation, and execution.

Never submits orders or accesses network endpoints (`order_authorized: False`).
"""

from __future__ import annotations

from datetime import datetime, time as clock_time
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
_VALID_INSTRUMENTS = frozenset({"stock", "etf", "etn"})
_VALID_ROUND_MODES = frozenset({"floor", "ceil"})
_VALID_SIDES = frozenset({"buy", "sell"})


def _require_positive_int(value: object, field: str) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _require_instrument(instrument_type: str) -> str:
    if instrument_type not in _VALID_INSTRUMENTS:
        raise ValueError(f"unsupported instrument_type: {instrument_type}")
    return instrument_type


def _to_decimal(value: object, field: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{field} cannot be boolean")
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"invalid decimal for {field}") from exc
    if not dec.is_finite():
        raise ValueError(f"{field} must be finite")
    return dec


def krx_tick_size(price_krw: int, *, instrument_type: str = "stock") -> int:
    """Return the KRX 2023+ unified tick size in KRW for the given price band."""
    px = _require_positive_int(price_krw, "price_krw")
    inst = _require_instrument(instrument_type)
    if inst in {"etf", "etn"}:
        # KRX ETF/ETN tick is 1 KRW below 2,000 KRW and 5 KRW at/above 2,000 KRW.
        return 1 if px < 2_000 else 5
    if px < 2_000:
        return 1
    if px < 5_000:
        return 5
    if px < 20_000:
        return 10
    if px < 50_000:
        return 50
    if px < 200_000:
        return 100
    if px < 500_000:
        return 500
    return 1_000


def is_valid_krx_tick(price_krw: int, *, instrument_type: str = "stock") -> bool:
    """Return True iff `price_krw` is a positive integer divisible by its KRX tick size."""
    if type(price_krw) is not int or price_krw <= 0:
        return False
    tick = krx_tick_size(price_krw, instrument_type=instrument_type)
    return price_krw % tick == 0


def round_krx_tick(
    price_krw: int | Decimal | str,
    *,
    mode: str = "floor",
    instrument_type: str = "stock",
) -> int:
    """Round a positive KRW price conservatively to a valid KRX tick boundary."""
    if mode not in _VALID_ROUND_MODES:
        raise ValueError("mode must be 'floor' or 'ceil'")
    inst = _require_instrument(instrument_type)
    dec = _to_decimal(price_krw, "price_krw")
    if dec <= 0:
        raise ValueError("price_krw must be positive")

    if mode == "floor":
        base = int(dec.to_integral_value(rounding=ROUND_FLOOR))
        if base <= 0:
            raise ValueError("price_krw floors below minimum KRX tick")
        tick = krx_tick_size(base, instrument_type=inst)
        candidate = (base // tick) * tick
        if candidate <= 0:
            raise ValueError("price_krw floors below minimum KRX tick")
        return candidate

    base = int(dec.to_integral_value(rounding=ROUND_CEILING))
    tick = krx_tick_size(base, instrument_type=inst)
    candidate = ((base + tick - 1) // tick) * tick
    # Re-check bracket transition (e.g., 1999 -> 2000, 4999 -> 5000, 19995 -> 20000).
    new_tick = krx_tick_size(candidate, instrument_type=inst)
    if candidate % new_tick != 0:
        candidate = ((candidate + new_tick - 1) // new_tick) * new_tick
    return candidate


def krx_price_limits(prev_close_krw: int, *, instrument_type: str = "stock") -> dict:
    """Compute KRX +/-30% daily price limits aligned conservatively to valid ticks."""
    prev_px = _require_positive_int(prev_close_krw, "prev_close_krw")
    inst = _require_instrument(instrument_type)
    raw_limit = Decimal(prev_px) * Decimal("0.30")
    tick_base = krx_tick_size(prev_px, instrument_type=inst)
    step = int((raw_limit // Decimal(tick_base)) * Decimal(tick_base))
    upper = round_krx_tick(prev_px + step, mode="floor", instrument_type=inst)
    raw_lower = max(tick_base, prev_px - step)
    lower = round_krx_tick(raw_lower, mode="ceil", instrument_type=inst)
    return {
        "prev_close_krw": prev_px,
        "instrument_type": inst,
        "upper_limit_krw": upper,
        "lower_limit_krw": lower,
        "order_authorized": False,
    }


def estimate_krx_roundtrip_cost_krw(
    price_krw: int,
    *,
    side_fee_bps: Decimal | str | int = Decimal("1.5"),
    sell_tax_bps: Decimal | str | int = Decimal("15.0"),
) -> int:
    """Conservative ceiling integer KRW per-share round-trip fee + securities transaction tax."""
    px = _require_positive_int(price_krw, "price_krw")
    fee_bps = _to_decimal(side_fee_bps, "side_fee_bps")
    tax_bps = _to_decimal(sell_tax_bps, "sell_tax_bps")
    if fee_bps < 0 or tax_bps < 0:
        raise ValueError("fee and tax bps must be nonnegative")
    total_bps = fee_bps * Decimal(2) + tax_bps
    cost = Decimal(px) * total_bps / Decimal(10_000)
    return int(cost.to_integral_value(rounding=ROUND_CEILING))


def estimate_orderbook_slippage_krw(
    orderbook: dict | None,
    quantity: int,
    *,
    side: str = "buy",
    ref_price_krw: int,
    fallback_bps: Decimal | str | int = Decimal("10.0"),
) -> dict:
    """Estimate conservative per-share slippage in integer KRW from top-5 orderbook depth."""
    qty = _require_positive_int(quantity, "quantity")
    ref_px = _require_positive_int(ref_price_krw, "ref_price_krw")
    if side not in _VALID_SIDES:
        raise ValueError("side must be 'buy' or 'sell'")
    fb_bps = _to_decimal(fallback_bps, "fallback_bps")
    if fb_bps < 0:
        raise ValueError("fallback_bps must be nonnegative")

    if orderbook is None:
        slip = int((Decimal(ref_px) * fb_bps / Decimal(10_000)).to_integral_value(rounding=ROUND_CEILING))
        return {
            "basis": "fallback_bps",
            "side": side,
            "requested_qty": qty,
            "max_fillable_qty": None,
            "depth_sufficient": None,
            "vwap_fill_price_krw": None,
            "worst_level_price_krw": None,
            "slippage_per_share_krw": slip,
            "order_authorized": False,
        }

    if not isinstance(orderbook, dict):
        raise ValueError("orderbook must be a mapping or None")
    key = "asks" if side == "buy" else "bids"
    levels = orderbook.get(key)
    if not isinstance(levels, list) or not levels:
        slip = int((Decimal(ref_px) * fb_bps / Decimal(10_000)).to_integral_value(rounding=ROUND_CEILING))
        return {
            "basis": "empty_book_fallback",
            "side": side,
            "requested_qty": qty,
            "max_fillable_qty": 0,
            "depth_sufficient": False,
            "vwap_fill_price_krw": None,
            "worst_level_price_krw": None,
            "slippage_per_share_krw": slip,
            "order_authorized": False,
        }

    parsed: list[tuple[int, int]] = []
    for row in levels:
        if not isinstance(row, dict):
            raise ValueError("orderbook level must be a mapping with price and qty")
        px = _require_positive_int(row.get("price"), "level.price")
        lv_qty = row.get("qty")
        if type(lv_qty) is not int or lv_qty < 0:
            raise ValueError("level.qty must be a nonnegative integer")
        if lv_qty > 0:
            parsed.append((px, lv_qty))

    parsed.sort(key=lambda item: item[0] if side == "buy" else -item[0])
    total_avail = sum(lv_qty for _, lv_qty in parsed)
    remaining = qty
    notional = Decimal(0)
    filled = 0
    worst_px = parsed[0][0] if parsed else ref_px
    for px, lv_qty in parsed:
        take = min(remaining, lv_qty)
        notional += Decimal(px) * Decimal(take)
        filled += take
        remaining -= take
        worst_px = px
        if remaining == 0:
            break

    if filled == 0:
        slip = int((Decimal(ref_px) * fb_bps / Decimal(10_000)).to_integral_value(rounding=ROUND_CEILING))
        return {
            "basis": "empty_book_fallback",
            "side": side,
            "requested_qty": qty,
            "max_fillable_qty": 0,
            "depth_sufficient": False,
            "vwap_fill_price_krw": None,
            "worst_level_price_krw": None,
            "slippage_per_share_krw": slip,
            "order_authorized": False,
        }

    vwap = notional / Decimal(filled)
    raw_slip = (vwap - Decimal(ref_px)) if side == "buy" else (Decimal(ref_px) - vwap)
    slip_int = int(max(Decimal(0), raw_slip).to_integral_value(rounding=ROUND_CEILING))
    return {
        "basis": "orderbook_depth",
        "side": side,
        "requested_qty": qty,
        "max_fillable_qty": total_avail,
        "depth_sufficient": total_avail >= qty,
        "vwap_fill_price_krw": int(vwap.to_integral_value(rounding=ROUND_CEILING if side == "buy" else ROUND_FLOOR)),
        "worst_level_price_krw": worst_px,
        "slippage_per_share_krw": slip_int,
        "order_authorized": False,
    }


def classify_krx_session_phase(ts_kst: datetime) -> str:
    """Classify a timezone-aware timestamp into its KRX trading session phase."""
    if not isinstance(ts_kst, datetime) or ts_kst.utcoffset() is None:
        raise ValueError("ts_kst must be a timezone-aware datetime")
    local = ts_kst.astimezone(KST)
    if local.weekday() >= 5:
        return "closed"
    t = local.timetz().replace(tzinfo=None)
    if t < clock_time(8, 30):
        return "pre_market"
    if t < clock_time(9, 0):
        return "open_auction"
    if t < clock_time(15, 20):
        return "regular"
    if t < clock_time(15, 30):
        return "close_auction"
    if t < clock_time(18, 0):
        return "after_hours"
    return "closed"
