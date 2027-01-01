"""Strict promotion-only daily universe scanner with zero-day reference separation.

Pure Python 3.12 stdlib + `runtime.*` only (enforced by L6 AST gate).
Scans the PIT SQLite DB for:
1. `holdings`: Gate D held symbols (always analyzed first)
2. `promoted`: strictly `routing_promoted_ids` non-empty (e.g. `T32+weekly_mtf`) AND no Hard Veto
3. `reference_only`: populated ONLY when `len(promoted) == 0` (2-3 market-feel leaders, never draftable)

Never authorizes orders (`order_authorized: False`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from runtime.analysis.fundamental import analyze_symbol_fundamentals_from_pit
from runtime.analysis.market_regime import analyze_market_regime_from_pit
from runtime.analysis.pit_reader import (
    DEFAULT_PIT_DB,
    latest_trading_day,
    load_investor_flow_as_of,
    load_ml_score_as_of,
    open_readonly,
)
from runtime.analysis.technical import analyze_symbol_technicals_from_pit
from runtime.core.common import now


def _krx_tick_size(price: float) -> int:
    if price < 2_000:
        return 1
    if price < 5_000:
        return 5
    if price < 20_000:
        return 10
    if price < 50_000:
        return 50
    if price < 200_000:
        return 100
    if price < 500_000:
        return 500
    return 1_000


def _round_to_tick(price: float, *, up: bool = False) -> int:
    p = max(1.0, float(price))
    tick = _krx_tick_size(p)
    q = p / tick
    if up:
        import math
        return max(tick, int(math.ceil(q)) * tick)
    return max(tick, int(q) * tick)


def compute_structural_levels(bars: list[dict[str, Any]], current_price: float | None = None) -> dict[str, Any]:
    """Compute shared structural support/stop/entry-cap/target levels for charts and 0.5R drafts."""
    if not bars:
        return {}
    recent = bars[-20:]
    short_recent = bars[-7:]
    last_bar = bars[-1]
    px = float(current_price if current_price and current_price > 0 else last_bar.get("close") or 0)
    if px <= 0:
        return {}
    short_lows = [float(b["low"]) for b in short_recent if float(b.get("low") or 0) > 0]
    all_highs = [float(b["high"]) for b in recent if float(b.get("high") or 0) > 0]
    swing_low = min(short_lows) if short_lows else px * 0.95
    resistance_raw = max(all_highs) if all_highs else px * 1.05

    # 14-day ATR (pure stdlib)
    trs: list[float] = []
    for i in range(max(1, len(bars) - 14), len(bars)):
        hi = float(bars[i].get("high") or px)
        lo = float(bars[i].get("low") or px)
        prev_c = float(bars[i - 1].get("close") or px)
        trs.append(max(hi - lo, abs(hi - prev_c), abs(lo - prev_c)))
    atr14 = (sum(trs) / len(trs)) if trs else (px * 0.03)
    atr_stop = px - 1.5 * atr14

    # Tighter structural stop between recent 7-bar swing low and 1.5*ATR14,
    # bounded strictly to [-6.0%, -3.0%] for realistic swing sizing.
    stop_raw = max(swing_low, atr_stop)
    stop_raw = min(stop_raw, px * 0.97)
    stop_raw = max(stop_raw, px * 0.94)
    stop_krw = _round_to_tick(stop_raw, up=False)
    if stop_krw >= _round_to_tick(px, up=False):
        stop_krw = _round_to_tick(px * 0.95, up=False)
    entry_cap_krw = _round_to_tick(px * 1.01, up=True)
    risk_per_share = max(1, entry_cap_krw - stop_krw)
    target_1_krw = _round_to_tick(entry_cap_krw + 2.5 * risk_per_share, up=True)
    stop_pct = round((stop_krw / px - 1.0) * 100.0, 2)
    target_pct = round((target_1_krw / px - 1.0) * 100.0, 2)
    return {
        "current_price_krw": _round_to_tick(px, up=False),
        "support_krw": _round_to_tick(swing_low, up=False),
        "resistance_krw": _round_to_tick(resistance_raw, up=True),
        "protect_stop_krw": stop_krw,
        "entry_cap_krw": entry_cap_krw,
        "target_1_krw": target_1_krw,
        "risk_per_share_krw": risk_per_share,
        "stop_pct": stop_pct,
        "target_pct": target_pct,
        "atr14_krw": int(round(atr14)),
    }


def _evaluate_candidate_row(
    sym: str,
    eff_day: str,
    *,
    meta: dict[str, Any],
    price_row: dict[str, Any],
    db: Path,
    conn,
    tier: str,
) -> dict[str, Any]:
    fnd = analyze_symbol_fundamentals_from_pit(sym, eff_day, db_path=db).to_dict()
    tec = analyze_symbol_technicals_from_pit(sym, eff_day, db_path=db).to_dict()
    bar_rows = conn.execute(
        """SELECT day, open, high, low, close, volume
           FROM daily_ohlcv
           WHERE symbol = ? AND day <= ?
           ORDER BY day DESC LIMIT 25""",
        (sym, eff_day),
    ).fetchall()
    bars = [dict(r) for r in reversed(bar_rows)]
    close_krw = float(price_row.get("close") or (bars[-1]["close"] if bars else 0) or 0)
    prev_close = float(bars[-2]["close"]) if len(bars) >= 2 and float(bars[-2]["close"] or 0) > 0 else 0.0
    chg_pct = round((close_krw / prev_close - 1.0) * 100.0, 2) if prev_close > 0 else 0.0
    levels = compute_structural_levels(bars, close_krw)
    ev_t = tec.get("evidence") or {}
    mtf_obj = ev_t.get("mtf_3role") or {}
    if mtf_obj.get("status") == "ALIGNED" and mtf_obj.get("higher_tf_weekly") == "UP":
        mtf_status = "ALIGNED_UP"
    elif mtf_obj.get("status") == "ALIGNED" and mtf_obj.get("higher_tf_weekly") == "DOWN":
        mtf_status = "ALIGNED_DOWN"
    else:
        mtf_status = str(mtf_obj.get("status") or "UNCONFIRMED")
    ml_row = load_ml_score_as_of(conn, sym, eff_day)
    ml_rank = (
        {
            "score": float(ml_row["score"]),
            "percentile": float(ml_row["percentile"]),
            "decile": int(ml_row["decile"]),
            "overheated_warn": bool(ml_row["overheated_warn"]),
            "model_version": str(ml_row["model_version"]),
            "day": str(ml_row["day"]),
        }
        if ml_row
        else None
    )
    flow_rows = load_investor_flow_as_of(conn, sym, eff_day, lookback=20)
    if flow_rows:
        f5 = sum(int(r["foreign_net_krw"] or 0) for r in flow_rows[-5:])
        i5 = sum(int(r["inst_net_krw"] or 0) for r in flow_rows[-5:])
        f20 = sum(int(r["foreign_net_krw"] or 0) for r in flow_rows)
        i20 = sum(int(r["inst_net_krw"] or 0) for r in flow_rows)
        inv_flow = {
            "days": len(flow_rows),
            "last_day": str(flow_rows[-1]["day"]),
            "foreign_5d_krw": f5,
            "inst_5d_krw": i5,
            "foreign_20d_krw": f20,
            "inst_20d_krw": i20,
            "combined_5d_net_buy": (f5 + i5) > 0,
        }
    else:
        inv_flow = None
    return {
        "symbol": sym,
        "name": str(meta.get("name") or sym),
        "market": str(meta.get("market") or ""),
        "sector_name": str(meta.get("sector_name") or ""),
        "close_krw": int(round(close_krw)),
        "change_pct": chg_pct,
        "turnover_krw": int(float(price_row.get("turnover_krw") or 0)),
        "tier": tier,
        "badge": "승격 후보" if tier == "promoted" else ("내 보유" if tier == "holding" else "참고 · 관찰 전용"),
        "fundamental": fnd,
        "technical": tec,
        "routing_promoted_ids": list(ev_t.get("routing_promoted_ids") or []),
        "canonical_matched_ids": list(ev_t.get("canonical_matched_ids") or []),
        "mtf_status": mtf_status,
        "structural_levels": levels,
        "ml_rank": ml_rank,
        "investor_flow": inv_flow,
        "hard_veto": fnd.get("verdict") == "HARD_VETO" or tec.get("verdict") == "HARD_VETO",
    }


def scan_daily_universe(
    cutoff_day: str,
    *,
    held_symbols: list[str] | tuple[str, ...] | None = None,
    pit_db_path: Path | None = None,
    max_promoted: int = 5,
    max_reference: int = 3,
    liquid_limit: int = 120,
    min_turnover_krw: int = 10_000_000_000,
) -> dict[str, Any]:
    """Scan PIT universe into holdings, strict promoted candidates, and zero-day references."""
    db = Path(pit_db_path) if pit_db_path is not None else DEFAULT_PIT_DB
    conn = open_readonly(db)
    if conn is None:
        return {
            "status": "unavailable",
            "reason": "pit_db_missing",
            "cutoff_day": cutoff_day,
            "market_banner": "시장 데이터 미수집 (PIT DB 없음)",
            "market_tone": "warn",
            "holdings": [],
            "promoted": [],
            "reference_only": [],
            "top_chart_symbols": [],
            "market_regime": None,
            "scanned_count": 0,
            "as_of_kst": now(),
            "order_authorized": False,
        }

    try:
        eff_day = latest_trading_day(conn, on_or_before=cutoff_day) or cutoff_day
        mkt_env = analyze_market_regime_from_pit(eff_day, db_path=db).to_dict()

        held_list = [str(s).strip() for s in (held_symbols or ()) if str(s).strip()]
        held_set = set(held_list)

        meta_rows = conn.execute(
            "SELECT symbol, name, market, sector_name, is_delisted, ever_managed FROM symbols_meta"
        ).fetchall()
        meta_map = {str(r["symbol"]): dict(r) for r in meta_rows}

        # 1. Holdings (always analyzed first regardless of turnover)
        holdings: list[dict[str, Any]] = []
        for sym in held_list:
            pr = conn.execute(
                "SELECT symbol, close, turnover_krw FROM daily_ohlcv WHERE symbol = ? AND day <= ? ORDER BY day DESC LIMIT 1",
                (sym, eff_day),
            ).fetchone()
            holdings.append(_evaluate_candidate_row(
                sym, eff_day,
                meta=meta_map.get(sym, {"name": sym}),
                price_row=dict(pr) if pr else {},
                db=db, conn=conn, tier="holding",
            ))

        # 1b. Causal KS11 >= SMA60 macro bear gate (10y v2.5 proven: +7.78% CAGR, 35.69% MDD, 7/9 pos years)
        ks11_bear_gate_active = False
        ks11_close: float | None = None
        ks11_sma60: float | None = None
        try:
            ks_rows = conn.execute(
                """SELECT close FROM index_ohlcv
                   WHERE index_code = 'KS11' AND day <= ? AND close > 0
                   ORDER BY day DESC LIMIT 60""",
                (eff_day,),
            ).fetchall()
            if len(ks_rows) >= 60:
                closes = [float(r["close"]) for r in ks_rows]
                ks11_close = round(closes[0], 2)
                ks11_sma60 = round(sum(closes) / len(closes), 2)
                ks11_bear_gate_active = ks11_close < ks11_sma60
        except Exception:
            ks11_bear_gate_active = False

        # 2. Liquid universe scan (non-delisted, non-managed, >= 100억 turnover)
        liq_rows = conn.execute(
            """SELECT d.symbol, d.close, d.turnover_krw
               FROM daily_ohlcv d
               JOIN symbols_meta m ON m.symbol = d.symbol
               WHERE d.day = ?
                 AND d.turnover_krw >= ?
                 AND COALESCE(m.is_delisted, 0) = 0
                 AND COALESCE(m.ever_managed, 0) = 0
               ORDER BY d.turnover_krw DESC
               LIMIT ?""",
            (eff_day, float(min_turnover_krw), int(max(1, liquid_limit))),
        ).fetchall()

        promoted: list[dict[str, Any]] = []
        regime_deferred: list[dict[str, Any]] = []
        ml_vetoed: list[dict[str, Any]] = []
        ref_pool: list[dict[str, Any]] = []
        scanned = 0
        for r in liq_rows:
            sym = str(r["symbol"])
            if sym in held_set:
                continue
            scanned += 1
            fnd = analyze_symbol_fundamentals_from_pit(sym, eff_day, db_path=db).to_dict()
            if fnd.get("verdict") == "HARD_VETO":
                continue
            tec = analyze_symbol_technicals_from_pit(sym, eff_day, db_path=db).to_dict()
            if tec.get("verdict") == "HARD_VETO":
                continue
            ev_t = tec.get("evidence") or {}
            is_promoted = bool(ev_t.get("routing_promoted_ids"))
            ml_row = load_ml_score_as_of(conn, sym, eff_day)
            ml_pct = float(ml_row["percentile"]) if ml_row else None
            ml_veto = bool(ml_row) and (bool(ml_row["overheated_warn"]) or (ml_pct is not None and ml_pct <= 25.0))
            if is_promoted and ml_veto:
                ml_vetoed.append({
                    "symbol": sym,
                    "name": str((meta_map.get(sym) or {}).get("name") or sym),
                    "ml_percentile": round(ml_pct, 2) if ml_pct is not None else None,
                    "model_version": str(ml_row["model_version"]) if ml_row else "",
                })
                continue
            if is_promoted and ks11_bear_gate_active:
                regime_deferred.append({
                    "symbol": sym,
                    "name": str((meta_map.get(sym) or {}).get("name") or sym),
                    "reason": "ks11_below_sma60",
                })
                continue
            if is_promoted and len(promoted) < max_promoted:
                promoted.append(_evaluate_candidate_row(
                    sym, eff_day,
                    meta=meta_map.get(sym, {"name": sym}),
                    price_row=dict(r),
                    db=db, conn=conn, tier="promoted",
                ))
            elif not is_promoted:
                mtf_obj = ev_t.get("mtf_3role") or {}
                mtf_up = mtf_obj.get("status") == "ALIGNED" and mtf_obj.get("higher_tf_weekly") == "UP"
                canonical = ev_t.get("canonical_matched_ids") or []
                ml_pct_eff = ml_pct if ml_pct is not None else 50.0
                score = (2 if mtf_up else 0) + (1 if canonical else 0) + (0.5 if ml_pct_eff >= 70.0 else 0.0)
                ref_pool.append((score, ml_pct_eff, float(r["turnover_krw"] or 0), sym, dict(r)))

        # Sort promoted candidates by causal ML ranker percentile desc, then turnover desc
        if promoted:
            promoted.sort(
                key=lambda item: (
                    float((item.get("ml_rank") or {}).get("percentile", -1.0)),
                    float(item.get("turnover_krw") or 0),
                ),
                reverse=True,
            )

        # 3. Reference-only ONLY when zero promoted candidates exist
        reference_only: list[dict[str, Any]] = []
        if not promoted and ref_pool:
            ref_pool.sort(key=lambda t: (-t[0], -t[1], -t[2]))
            for _score, _ml_pct, _tov, sym, pr in ref_pool[:max_reference]:
                reference_only.append(_evaluate_candidate_row(
                    sym, eff_day,
                    meta=meta_map.get(sym, {"name": sym}),
                    price_row=pr,
                    db=db, conn=conn, tier="reference_only",
                ))

        # 4. Top chart symbols (max 3): holdings first, then promoted (or reference when 0 promoted)
        chart_syms: list[str] = []
        for grp in (holdings, promoted if promoted else reference_only):
            for item in grp:
                if item["symbol"] not in chart_syms:
                    chart_syms.append(item["symbol"])
                if len(chart_syms) >= 3:
                    break
            if len(chart_syms) >= 3:
                break

        if ks11_bear_gate_active:
            banner = "하락장 방어 게이트 작동 (KOSPI < 60일선) · 신규 진입 보류"
            tone = "wait"
        elif promoted:
            banner = f"승격 후보 {len(promoted)}건 · 선별 검토"
            tone = "go"
        else:
            banner = "오늘 승격 후보 없음 · 현금 관망 권장"
            tone = "wait"

        return {
            "status": "ok",
            "cutoff_day": eff_day,
            "market_banner": banner,
            "market_tone": tone,
            "holdings": holdings,
            "promoted": promoted,
            "reference_only": reference_only,
            "regime_deferred": regime_deferred,
            "ml_vetoed": ml_vetoed,
            "ml_vetoed_count": len(ml_vetoed),
            "ks11_bear_gate": {
                "active": ks11_bear_gate_active,
                "close": ks11_close,
                "sma60": ks11_sma60,
            },
            "top_chart_symbols": chart_syms,
            "market_regime": mkt_env,
            "scanned_count": scanned,
            "as_of_kst": now(),
            "order_authorized": False,
        }
    finally:
        conn.close()
