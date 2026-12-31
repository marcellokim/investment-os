"""Approved/held-only WS 3-Screen Triangle Microstructure Reader (`MNF-TEC-023~025`, `029~031`).

Pure Python 3.12 stdlib (`order_authorized: False`).
Strictly prohibits intraday discovery of unapproved symbols: any symbol outside
`approved_or_held_symbols` is immediately blocked (`HARD_VETO` / `BLOCK`).
"""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo

from runtime.analysis.params import (
    CALIBRATABLE_THRESHOLDS,
    HARD_VETO_THRESHOLDS,
    is_feature_promoted,
    load_calibrated_registry,
)
from runtime.analysis.schema import AnalysisEnvelope, make_unknown_envelope

SEOUL = ZoneInfo("Asia/Seoul")
DEFAULT_SNAPSHOT_CANDIDATES: tuple[Path, ...] = (
    Path("/run/kis-market-ws/snapshot.json"),
    Path(__file__).resolve().parents[2] / ".local" / "ws" / "snapshot.json",
)


def _now_kst() -> str:
    return datetime.now(SEOUL).isoformat()


def _today_kst() -> str:
    return datetime.now(SEOUL).date().isoformat()


def classify_opening_behavior(
    opening_bar: dict[str, Any] | None,
    current_price_krw: float | int | None,
    *,
    vwap_krw: float | None = None,
    prev_close_krw: float | int | None = None,
) -> dict[str, Any]:
    """Classify opening settle vs. fake gap (`MNF-TEC-023~025`)."""
    if not isinstance(opening_bar, dict) or current_price_krw is None or float(current_price_krw) <= 0:
        return {"state": "UNKNOWN", "gap_pct": None, "opening_range_pct": None}

    op = float(opening_bar.get("open") or 0)
    hi = float(opening_bar.get("high") or 0)
    lo = float(opening_bar.get("low") or 0)
    cur = float(current_price_krw)
    if op <= 0 or hi <= 0 or lo <= 0:
        return {"state": "UNKNOWN", "gap_pct": None, "opening_range_pct": None}

    gap_pct = ((op / float(prev_close_krw) - 1.0) * 100.0) if (prev_close_krw and float(prev_close_krw) > 0) else None
    rng_pct = (hi - lo) / op * 100.0

    below_vwap = vwap_krw is not None and cur < float(vwap_krw)
    above_vwap = vwap_krw is None or cur >= float(vwap_krw)

    if ((gap_pct is not None and gap_pct >= 1.5) or (hi > op * 1.01)) and cur < op and (below_vwap or cur < lo):
        state = "FAKE_GAP_FADE"
    elif cur >= op and above_vwap and cur >= lo:
        state = "SETTLED_HOLD"
    elif rng_pct >= 4.0:
        state = "OPENING_VOLATILE"
    else:
        state = "DEVELOPING"

    return {
        "state": state,
        "gap_pct": round(gap_pct, 2) if gap_pct is not None else None,
        "opening_range_pct": round(rng_pct, 2),
        "current_vs_open_pct": round((cur / op - 1.0) * 100.0, 2),
    }


def detect_spoof_walls(
    orderbooks: list[dict[str, Any]],
    trades: list[dict[str, Any]],
) -> dict[str, Any]:
    """Detect spoof/cancelled walls, best spread (bps), and top-5 bid/ask ratio (`MNF-TEC-029`)."""
    if not orderbooks:
        return {
            "spoof_wall_detected": False,
            "spoof_events": [],
            "spread_bps": None,
            "bid_ask_ratio": None,
            "orderbook_bias": "UNKNOWN",
        }

    latest = orderbooks[-1]
    asks = latest.get("asks") or []
    bids = latest.get("bids") or []
    spread_bps = None
    if asks and bids and float(asks[0][0]) > 0 and float(bids[0][0]) > 0:
        ask1, bid1 = float(asks[0][0]), float(bids[0][0])
        mid = (ask1 + bid1) / 2.0
        spread_bps = round((ask1 - bid1) / mid * 10000.0, 2) if mid > 0 else None

    tot_ask = float(latest.get("total_ask_qty") or sum(float(q) for _, q in asks))
    tot_bid = float(latest.get("total_bid_qty") or sum(float(q) for _, q in bids))
    bid_ask_ratio = round(tot_bid / tot_ask, 3) if tot_ask > 0 else None

    wall_mult = float(CALIBRATABLE_THRESHOLDS["microstructure.spoof_wall_ratio_min"]["candidate_value"])
    trade_vol_by_px: dict[int, float] = {}
    for t in trades:
        if isinstance(t, dict) and t.get("price_krw") is not None:
            px = int(t["price_krw"])
            trade_vol_by_px[px] = trade_vol_by_px.get(px, 0.0) + float(t.get("volume") or 0)

    spoof_events: list[dict[str, Any]] = []
    for i in range(len(orderbooks) - 1):
        prev_ob = orderbooks[i]
        next_ob = orderbooks[i + 1]
        for side in ("asks", "bids"):
            prev_levels = prev_ob.get(side) or []
            next_map = {int(p): float(q) for p, q in (next_ob.get(side) or [])}
            qtys = [float(q) for _, q in prev_levels if float(q) > 0]
            if len(qtys) < 2:
                continue
            med_q = float(median(qtys))
            if med_q <= 0:
                continue
            for p_raw, q_raw in prev_levels:
                px = int(p_raw)
                qty = float(q_raw)
                if qty < med_q * wall_mult:
                    continue
                next_q = next_map.get(px, 0.0)
                dropped = qty - next_q
                if dropped >= qty * 0.60:
                    traded_at_px = trade_vol_by_px.get(px, 0.0)
                    if traded_at_px < dropped * 0.25:
                        spoof_events.append({
                            "side": side,
                            "price_krw": px,
                            "prev_qty": int(qty),
                            "next_qty": int(next_q),
                            "traded_vol": int(traded_at_px),
                        })

    spoof_detected = bool(spoof_events)
    if spoof_detected:
        ob_bias = "SPOOF_TAINTED"
    elif bid_ask_ratio is None:
        ob_bias = "UNKNOWN"
    elif bid_ask_ratio >= 1.25:
        ob_bias = "BULLISH"
    elif bid_ask_ratio <= 0.80:
        ob_bias = "BEARISH"
    else:
        ob_bias = "NEUTRAL"

    return {
        "spoof_wall_detected": spoof_detected,
        "spoof_events": spoof_events[:10],
        "spread_bps": spread_bps,
        "bid_ask_ratio": bid_ask_ratio,
        "orderbook_bias": ob_bias,
    }


def evaluate_tape_quality(
    trades: list[dict[str, Any]],
    *,
    latest_orderbook: dict[str, Any] | None = None,
    vwap_krw: float | None = None,
) -> dict[str, Any]:
    """Evaluate trade tape buy-initiative, concentration, and absorption (`MNF-TEC-030`)."""
    if not trades:
        return {"tape_bias": "UNKNOWN", "buy_share": None, "price_progress_pct": None, "trades_count": 0}

    best_ask = None
    best_bid = None
    if isinstance(latest_orderbook, dict):
        asks = latest_orderbook.get("asks") or []
        bids = latest_orderbook.get("bids") or []
        if asks:
            best_ask = float(asks[0][0])
        if bids:
            best_bid = float(bids[0][0])

    buy_vol = 0.0
    sell_vol = 0.0
    tot_vol = 0.0
    prev_px: float | None = None
    for t in trades:
        px = float(t.get("price_krw") or 0)
        vol = float(t.get("volume") or 0)
        if px <= 0 or vol <= 0:
            continue
        tot_vol += vol
        if best_ask is not None and px >= best_ask:
            buy_vol += vol
        elif best_bid is not None and px <= best_bid:
            sell_vol += vol
        elif prev_px is not None:
            if px > prev_px:
                buy_vol += vol
            elif px < prev_px:
                sell_vol += vol
        prev_px = px

    buy_share = (buy_vol / (buy_vol + sell_vol)) if (buy_vol + sell_vol) > 0 else 0.5
    p_first = float(trades[0].get("price_krw") or 0)
    p_last = float(trades[-1].get("price_krw") or 0)
    progress_pct = ((p_last / p_first - 1.0) * 100.0) if p_first > 0 else 0.0

    # Heavy buying prints failing to advance price signals absorption/supply wall
    if len(trades) >= 10 and buy_share >= 0.65 and progress_pct <= 0.05:
        tape_bias = "ABSORPTION"
    elif buy_share >= 0.60 and (vwap_krw is None or p_last >= float(vwap_krw)):
        tape_bias = "BULLISH"
    elif buy_share <= 0.40 and (vwap_krw is None or p_last <= float(vwap_krw)):
        tape_bias = "BEARISH"
    else:
        tape_bias = "NEUTRAL"

    return {
        "tape_bias": tape_bias,
        "buy_share": round(buy_share, 3),
        "price_progress_pct": round(progress_pct, 3),
        "total_volume": int(tot_vol),
        "trades_count": len(trades),
    }


def evaluate_ws_triangle(
    symbol: str,
    *,
    approved_or_held_symbols: list[str] | tuple[str, ...] | set[str],
    trades: list[dict[str, Any]],
    orderbooks: list[dict[str, Any]],
    vwap_krw: float | None = None,
    opening_bar: dict[str, Any] | None = None,
    prev_close_krw: float | int | None = None,
    chart_bias: str = "NEUTRAL",
    data_cutoff: str | None = None,
    as_of_kst: str | None = None,
    registry: dict[str, Any] | None = None,
) -> AnalysisEnvelope:
    """Evaluate 3-screen triangle (Chart × Tape × Orderbook) strictly for approved/held symbols."""
    ts = as_of_kst or _now_kst()
    cutoff = data_cutoff or _today_kst()
    reg = registry if isinstance(registry, dict) else load_calibrated_registry()
    cal_ver = str(reg.get("version") or "v0-uncalibrated")

    allowed_set = {str(s).strip() for s in approved_or_held_symbols if s}
    if symbol not in allowed_set:
        return AnalysisEnvelope(
            module="microstructure",
            as_of_kst=ts,
            data_cutoff=cutoff,
            verdict="HARD_VETO",
            routing_tier="BLOCK",
            hard_veto_reasons=("intraday_discovery_forbidden_unapproved_symbol",),
            missing_fields=(),
            rule_ids=("MNF-TEC-031", "MNF-TEC-032"),
            evidence={"symbol": symbol, "approved_or_held": False},
            calibrated_version=cal_ver,
            order_authorized=False,
        )

    c_bias = str(chart_bias or "NEUTRAL").upper()
    if c_bias not in {"UP", "DOWN", "NEUTRAL"}:
        c_bias = "NEUTRAL"

    cur_px = float(trades[-1]["price_krw"]) if trades and trades[-1].get("price_krw") else None
    opening = classify_opening_behavior(opening_bar, cur_px, vwap_krw=vwap_krw, prev_close_krw=prev_close_krw)
    ob_info = detect_spoof_walls(orderbooks, trades)
    tape = evaluate_tape_quality(trades, latest_orderbook=orderbooks[-1] if orderbooks else None, vwap_krw=vwap_krw)

    missing: list[str] = []
    if not trades:
        missing.append("ws_trades")
    if not orderbooks:
        missing.append("ws_orderbooks")
    if opening["state"] == "UNKNOWN":
        missing.append("opening_bar_0900_0905")

    hard_veto: list[str] = []
    if any(bool(t.get("halted")) for t in trades[-3:]):
        hard_veto.append("symbol_halted_in_tape")
    max_spread = float(HARD_VETO_THRESHOLDS["max_spread_bps_hard_block"])
    if ob_info["spread_bps"] is not None and ob_info["spread_bps"] > max_spread:
        hard_veto.append(f"spread_exceeds_hard_block:{ob_info['spread_bps']:.1f}bps")

    # 3-screen conflict check
    ob_bias = ob_info["orderbook_bias"]
    tp_bias = tape["tape_bias"]
    mismatch = (
        ob_info["spoof_wall_detected"]
        or opening["state"] == "FAKE_GAP_FADE"
        or (c_bias == "UP" and (tp_bias in {"BEARISH", "ABSORPTION"} or ob_bias == "BEARISH"))
        or (c_bias == "DOWN" and (tp_bias == "BULLISH" or ob_bias == "BULLISH"))
        or (tp_bias == "BULLISH" and ob_bias == "BEARISH")
        or (tp_bias == "BEARISH" and ob_bias == "BULLISH")
    )
    aligned = (
        not mismatch
        and c_bias == "UP"
        and tp_bias == "BULLISH"
        and ob_bias in {"BULLISH", "NEUTRAL"}
    )

    if hard_veto:
        verdict = "HARD_VETO"
        routing_tier = "BLOCK"
        tri_status = "HARD_BLOCKED"
    elif not trades and not orderbooks:
        verdict = "UNKNOWN"
        routing_tier = "REPORT_ONLY"
        tri_status = "NO_LIVE_WS_DATA"
    elif mismatch:
        verdict = "WAIT"
        routing_tier = "REPORT_ONLY"
        tri_status = "TRIANGLE_MISMATCH_WAIT"
    elif aligned:
        verdict = "PASS"
        routing_tier = "1.0R" if is_feature_promoted("microstructure.triangle", registry=reg) else "REPORT_ONLY"
        tri_status = "TRIANGLE_ALIGNED"
    else:
        verdict = "WATCH"
        routing_tier = "REPORT_ONLY"
        tri_status = "TRIANGLE_PARTIAL"

    return AnalysisEnvelope(
        module="microstructure",
        as_of_kst=ts,
        data_cutoff=cutoff,
        verdict=verdict,
        routing_tier=routing_tier,
        hard_veto_reasons=tuple(hard_veto),
        missing_fields=tuple(missing),
        rule_ids=("MNF-TEC-023", "MNF-TEC-025", "MNF-TEC-029", "MNF-TEC-030", "MNF-TEC-031"),
        evidence={
            "symbol": symbol,
            "approved_or_held": True,
            "triangle_status": tri_status,
            "screen1_chart_bias": c_bias,
            "screen2_tape": tape,
            "screen3_orderbook": ob_info,
            "opening_behavior": opening,
            "vwap_krw": vwap_krw,
            "last_price_krw": cur_px,
        },
        calibrated_version=cal_ver,
        order_authorized=False,
    )


def inspect_ws_triangle_from_snapshot(
    symbol: str,
    *,
    approved_or_held_symbols: list[str] | tuple[str, ...] | set[str],
    snapshot_path: Path | None = None,
    chart_bias: str = "NEUTRAL",
    data_cutoff: str | None = None,
    as_of_kst: str | None = None,
    registry: dict[str, Any] | None = None,
) -> AnalysisEnvelope:
    """Read local WS daemon snapshot and run `evaluate_ws_triangle` (fail-closed)."""
    ts = as_of_kst or _now_kst()
    cutoff = data_cutoff or _today_kst()
    reg = registry if isinstance(registry, dict) else load_calibrated_registry()
    cal_ver = str(reg.get("version") or "v0-uncalibrated")

    # Enforce approved/held guard BEFORE touching disk
    allowed_set = {str(s).strip() for s in approved_or_held_symbols if s}
    if symbol not in allowed_set:
        return evaluate_ws_triangle(
            symbol,
            approved_or_held_symbols=allowed_set,
            trades=[],
            orderbooks=[],
            chart_bias=chart_bias,
            data_cutoff=cutoff,
            as_of_kst=ts,
            registry=reg,
        )

    candidates = [Path(snapshot_path)] if snapshot_path is not None else list(DEFAULT_SNAPSHOT_CANDIDATES)
    snap: dict[str, Any] | None = None
    for cand in candidates:
        if cand.is_file():
            try:
                loaded = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and loaded.get("order_authorized") is False:
                    snap = loaded
                    break
            except (OSError, ValueError):
                continue

    if snap is None:
        return make_unknown_envelope(
            "microstructure",
            as_of_kst=ts,
            data_cutoff=cutoff,
            missing_fields=("ws_snapshot_missing",),
            rule_ids=("MNF-TEC-031",),
            evidence={"symbol": symbol},
            calibrated_version=cal_ver,
        )

    sym_data = (snap.get("symbols") or {}).get(symbol)
    if not isinstance(sym_data, dict):
        return make_unknown_envelope(
            "microstructure",
            as_of_kst=ts,
            data_cutoff=cutoff,
            missing_fields=(f"ws_symbol_missing:{symbol}",),
            rule_ids=("MNF-TEC-031",),
            evidence={"symbol": symbol, "snapshot_state": snap.get("state")},
            calibrated_version=cal_ver,
        )

    ring = sym_data.get("ring_buffer") or {}
    return evaluate_ws_triangle(
        symbol,
        approved_or_held_symbols=allowed_set,
        trades=list(ring.get("recent_trades") or []),
        orderbooks=list(ring.get("recent_orderbooks") or []),
        vwap_krw=ring.get("vwap_krw"),
        opening_bar=ring.get("opening_bar_0900_0905"),
        chart_bias=chart_bias,
        data_cutoff=cutoff,
        as_of_kst=ts,
        registry=reg,
    )
