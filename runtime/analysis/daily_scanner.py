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
from runtime.analysis.params import (
    evaluate_loss_streak_multiplier,
    evaluate_market_exposure_gear,
    evaluate_strategy_vetoes,
    get_management_policy,
    get_promoted_strategy_policies,
    load_calibrated_registry,
)
from runtime.analysis.pit_reader import (
    DEFAULT_PIT_DB,
    compute_daily_sector_rotation_map,
    latest_trading_day,
    load_bulk_sector_peer_medians_as_of,
    load_bulk_symbol_bars_as_of,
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


def compute_structural_levels(
    bars: list[dict[str, Any]],
    current_price: float | None = None,
    *,
    management_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute shared structural support/stop/entry-cap/target/gap/management levels."""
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

    out: dict[str, Any] = {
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

    mgmt = management_policy if isinstance(management_policy, dict) else get_management_policy()
    m1 = mgmt.get("entry_gap_filter") if isinstance(mgmt.get("entry_gap_filter"), dict) else {}
    if m1.get("enabled") and m1.get("max_gap_up_pct") is not None:
        g_up = float(m1["max_gap_up_pct"])
        out["max_entry_gap_pct"] = g_up
        out["cancel_above_open_krw"] = _round_to_tick(px * (1.0 + g_up / 100.0), up=True)
    m2 = mgmt.get("partial_tp1") if isinstance(mgmt.get("partial_tp1"), dict) else {}
    if m2.get("enabled") and m2.get("tp1_r") is not None:
        tp1_r = float(m2["tp1_r"])
        out["partial_tp1_r"] = tp1_r
        out["partial_tp1_krw"] = _round_to_tick(entry_cap_krw + tp1_r * risk_per_share, up=True)
        out["partial_tp1_fraction"] = float(m2.get("partial_frac", 0.5))
        out["move_stop_to_be_after_tp1"] = bool(m2.get("move_stop_to_be", True))
    m3 = mgmt.get("time_stop") if isinstance(mgmt.get("time_stop"), dict) else {}
    if m3.get("enabled") and m3.get("bars") is not None:
        out["time_stop_bars"] = int(m3["bars"])
    return out


def _evaluate_candidate_row(
    sym: str,
    eff_day: str,
    *,
    meta: dict[str, Any],
    price_row: dict[str, Any],
    db: Path,
    conn,
    tier: str,
    precomputed_sector_map: dict[str, Any] | None = None,
    strategy_override: dict[str, Any] | None = None,
    management_policy: dict[str, Any] | None = None,
    sizing_multiplier: float = 1.0,
    precomputed_peer_medians: dict[str, Any] | None = None,
    precomputed_bars: list[dict[str, Any]] | None = None,
    precomputed_index_bars: list[dict[str, Any]] | None = None,
    max_day_on_cutoff: str | None = None,
    cached_fnd: dict[str, Any] | None = None,
    cached_tec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if isinstance(cached_fnd, dict):
        fnd = cached_fnd
    else:
        try:
            fnd = analyze_symbol_fundamentals_from_pit(
                sym, eff_day, db_path=db, conn=conn,
                precomputed_peer_medians=precomputed_peer_medians,
                max_day_on_cutoff=max_day_on_cutoff,
            ).to_dict()
        except TypeError:
            fnd = analyze_symbol_fundamentals_from_pit(sym, eff_day, db_path=db).to_dict()
    if isinstance(cached_tec, dict):
        tec = cached_tec
    else:
        try:
            tec = analyze_symbol_technicals_from_pit(
                sym, eff_day, db_path=db, conn=conn,
                precomputed_sector_map=precomputed_sector_map,
                precomputed_bars=precomputed_bars,
                precomputed_index_bars=precomputed_index_bars,
            ).to_dict()
        except TypeError:
            try:
                tec = analyze_symbol_technicals_from_pit(
                    sym, eff_day, db_path=db, precomputed_sector_map=precomputed_sector_map
                ).to_dict()
            except TypeError:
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
    levels = compute_structural_levels(bars, close_krw, management_policy=management_policy)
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
    routing_ids = list(ev_t.get("routing_promoted_ids") or [])
    primary_strategy_id = ""
    active_strategy_ids: list[str] = list(routing_ids)
    routing_risk_cap_r: float | None = None
    if isinstance(strategy_override, dict):
        active_strategy_ids = list(strategy_override.get("active_strategy_ids") or routing_ids)
        primary_strategy_id = str(strategy_override.get("primary_strategy_id") or (active_strategy_ids[0] if active_strategy_ids else ""))
        routing_risk_cap_r = float(strategy_override.get("routing_risk_cap_r", 0.25))
        routing_ids = active_strategy_ids
    elif active_strategy_ids:
        primary_strategy_id = active_strategy_ids[0]
        matched_pols = ev_t.get("matched_strategy_policies") or []
        if matched_pols:
            routing_risk_cap_r = max(float(p.get("routing_risk_cap_r", 0.25)) for p in matched_pols)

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
        "routing_promoted_ids": routing_ids,
        "primary_strategy_id": primary_strategy_id,
        "active_strategy_ids": active_strategy_ids,
        "routing_risk_cap_r": routing_risk_cap_r,
        "effective_risk_r": (
            round(max(0.125, float(routing_risk_cap_r) * max(0.25, float(sizing_multiplier))), 3)
            if routing_risk_cap_r is not None
            else None
        ),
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
    consecutive_losses: int = 0,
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

        # 1b. Causal KS11 macro gates & daily breadth computed once
        ks11_close: float | None = None
        ks11_sma20: float | None = None
        ks11_sma60: float | None = None
        ks11_ret1d_pct: float | None = None
        ks11_sma60_ok = True
        ks11_regime_ok = True
        try:
            ks_rows = conn.execute(
                """SELECT close FROM index_ohlcv
                   WHERE index_code = 'KS11' AND day <= ? AND close > 0
                   ORDER BY day DESC LIMIT 60""",
                (eff_day,),
            ).fetchall()
            closes = [float(r["close"]) for r in ks_rows]
            if closes:
                ks11_close = round(closes[0], 2)
            if len(closes) >= 2 and closes[1] > 0:
                ks11_ret1d_pct = round((closes[0] / closes[1] - 1.0) * 100.0, 2)
            if len(closes) >= 20:
                ks11_sma20 = round(sum(closes[:20]) / 20.0, 2)
            if len(closes) >= 60:
                ks11_sma60 = round(sum(closes) / 60.0, 2)
                ks11_sma60_ok = ks11_close >= ks11_sma60
                ks11_regime_ok = not (ks11_sma20 is not None and ks11_close < ks11_sma20 and ks11_sma20 < ks11_sma60)
        except Exception:
            ks11_sma60_ok = True
            ks11_regime_ok = True
        ks11_bear_gate_active = not ks11_sma60_ok

        breadth_ratio: float | None = None
        try:
            b_row = conn.execute(
                """SELECT COUNT(*) AS tot,
                          SUM(CASE WHEN COALESCE(change_pct, 0) > 0 THEN 1 ELSE 0 END) AS adv
                   FROM daily_ohlcv
                   WHERE day = ? AND turnover_krw >= ? AND close > 0""",
                (eff_day, float(min_turnover_krw)),
            ).fetchone()
            if b_row and int(b_row["tot"] or 0) >= 20:
                breadth_ratio = round(int(b_row["adv"] or 0) / int(b_row["tot"]), 4)
        except Exception:
            breadth_ratio = None

        # Precompute sector rotation, ALL sector peer medians, and bulk bars ONCE (5x-10x faster)
        precomputed_sector_map = compute_daily_sector_rotation_map(conn, eff_day, lookback_days=25)
        precomputed_peer_medians = load_bulk_sector_peer_medians_as_of(conn, eff_day)
        reg = load_calibrated_registry()
        mgmt_pol = get_management_policy(reg)
        market_gear = evaluate_market_exposure_gear(
            ks11_close=ks11_close,
            ks11_sma20=ks11_sma20,
            ks11_sma60=ks11_sma60,
            ks11_ret1d_pct=ks11_ret1d_pct,
            breadth_ratio=breadth_ratio,
            management_policy=mgmt_pol,
        )
        loss_streak = evaluate_loss_streak_multiplier(consecutive_losses, management_policy=mgmt_pol)
        sizing_multiplier = round(
            (float(market_gear["multiplier"]) if market_gear["multiplier"] > 0 else 1.0)
            * float(loss_streak["multiplier"]),
            3,
        )
        management_context = {
            "market_gear": market_gear,
            "loss_streak": loss_streak,
            "sizing_multiplier": sizing_multiplier,
            "breadth_ratio": breadth_ratio,
            "ks11_ret1d_pct": ks11_ret1d_pct,
            "active_rules": list(mgmt_pol.get("active_rules") or []),
            "entry_gap_filter": dict(mgmt_pol.get("entry_gap_filter") or {}),
            "partial_tp1": dict(mgmt_pol.get("partial_tp1") or {}),
            "time_stop": dict(mgmt_pol.get("time_stop") or {}),
        }
        active_policies = get_promoted_strategy_policies(reg)
        policy_by_id = {p["strategy_id"]: p for p in active_policies}
        policy_order = {p["strategy_id"]: idx for idx, p in enumerate(active_policies)}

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

        liq_syms = [str(r["symbol"]) for r in liq_rows if str(r["symbol"]) not in held_set]
        bulk_bars_map, bulk_idx_bars = load_bulk_symbol_bars_as_of(conn, liq_syms, eff_day, lookback=260)
        fnd_cache: dict[str, dict[str, Any]] = {}
        tec_cache: dict[str, dict[str, Any]] = {}

        regime_deferred: list[dict[str, Any]] = []
        ml_vetoed: list[dict[str, Any]] = []
        overheat_vetoed: list[dict[str, Any]] = []
        strat_candidates: dict[str, list[tuple[float, float, str, dict[str, Any], dict[str, Any]]]] = {}
        ref_pool: list[dict[str, Any]] = []
        scanned = 0
        for r in liq_rows:
            sym = str(r["symbol"])
            if sym in held_set:
                continue
            scanned += 1
            # Tier 1 Global Hard Veto (unbypassable)
            try:
                fnd = analyze_symbol_fundamentals_from_pit(
                    sym, eff_day, db_path=db, conn=conn,
                    precomputed_peer_medians=precomputed_peer_medians,
                    max_day_on_cutoff=eff_day,
                ).to_dict()
            except TypeError:
                fnd = analyze_symbol_fundamentals_from_pit(sym, eff_day, db_path=db).to_dict()
            fnd_cache[sym] = fnd
            if fnd.get("verdict") == "HARD_VETO":
                continue
            try:
                tec = analyze_symbol_technicals_from_pit(
                    sym, eff_day, db_path=db, conn=conn,
                    precomputed_sector_map=precomputed_sector_map,
                    precomputed_bars=bulk_bars_map.get(sym),
                    precomputed_index_bars=bulk_idx_bars,
                ).to_dict()
            except TypeError:
                try:
                    tec = analyze_symbol_technicals_from_pit(
                        sym, eff_day, db_path=db, precomputed_sector_map=precomputed_sector_map
                    ).to_dict()
                except TypeError:
                    tec = analyze_symbol_technicals_from_pit(sym, eff_day, db_path=db).to_dict()
            tec_cache[sym] = tec
            if tec.get("verdict") == "HARD_VETO":
                continue
            ev_t = tec.get("evidence") or {}
            sym_name = str((meta_map.get(sym) or {}).get("name") or sym)
            ml_row = load_ml_score_as_of(conn, sym, eff_day)
            ml_pct = float(ml_row["percentile"]) if ml_row and ml_row.get("percentile") is not None else None
            t35_overheat = bool((ev_t.get("trend_overheat") or {}).get("parabolic_overheat"))

            # Resolve Tier 2 strategy-scoped policies (supports mocked tests supplying only routing_promoted_ids)
            matched_pols: list[dict[str, Any]] = list(ev_t.get("matched_strategy_policies") or [])
            if not matched_pols and ev_t.get("routing_promoted_ids"):
                for raw_sid in ev_t["routing_promoted_ids"]:
                    sid = str(raw_sid)
                    if sid in policy_by_id:
                        matched_pols.append(policy_by_id[sid])
                    else:
                        use_ml_veto = "ml_veto" in sid
                        matched_pols.append({
                            "strategy_id": sid,
                            "base_technique": sid.split("+", 1)[0],
                            "require_weekly_mtf_up": ("mtf" in sid),
                            "market_gate": "ks11_sma60" if "sma60" in sid else ("ks11_regime" if "ks11" in sid else "none"),
                            "ml_veto": {
                                "enabled": use_ml_veto,
                                "percentile_max": 25.0 if use_ml_veto else None,
                                "block_overheated_warn": use_ml_veto,
                            },
                            "t35_overheat_veto": {"enabled": "t35" in sid},
                            "authority": "routing_025r_10r",
                            "routing_risk_cap_r": 0.25 if "REVERSAL" in sid else 1.0,
                            "max_daily_candidates": 2 if "REVERSAL" in sid else 3,
                            "registry_feature_key": f"v26_10y.{sid}",
                        })

            if matched_pols:
                for pol in matched_pols:
                    v_res = evaluate_strategy_vetoes(
                        pol,
                        ks11_sma60_ok=ks11_sma60_ok,
                        ks11_regime_ok=ks11_regime_ok,
                        ml_row=ml_row,
                        t35_overheat=t35_overheat,
                    )
                    if v_res["passed"]:
                        strat_candidates.setdefault(pol["strategy_id"], []).append((
                            ml_pct if ml_pct is not None else -1.0,
                            float(r["turnover_krw"] or 0),
                            sym,
                            dict(r),
                            pol,
                        ))
                    elif v_res["blocked_by"] == "market_gate":
                        regime_deferred.append({
                            "symbol": sym,
                            "name": sym_name,
                            "strategy_id": pol["strategy_id"],
                            "reason": str(v_res["reason"]),
                        })
                    elif v_res["blocked_by"] == "ml_veto":
                        ml_vetoed.append({
                            "symbol": sym,
                            "name": sym_name,
                            "strategy_id": pol["strategy_id"],
                            "ml_percentile": round(ml_pct, 2) if ml_pct is not None else None,
                            "model_version": str(ml_row["model_version"]) if ml_row else "",
                            "reason": str(v_res["reason"]),
                        })
                    elif v_res["blocked_by"] == "t35_overheat":
                        overheat_vetoed.append({
                            "symbol": sym,
                            "name": sym_name,
                            "strategy_id": pol["strategy_id"],
                            "reason": str(v_res["reason"]),
                        })
            else:
                mtf_obj = ev_t.get("mtf_3role") or {}
                mtf_up = mtf_obj.get("status") == "ALIGNED" and mtf_obj.get("higher_tf_weekly") == "UP"
                canonical = ev_t.get("canonical_matched_ids") or []
                ml_pct_eff = ml_pct if ml_pct is not None else 50.0
                score = (2 if mtf_up else 0) + (1 if canonical else 0) + (0.5 if ml_pct_eff >= 70.0 else 0.0)
                ref_pool.append((score, ml_pct_eff, float(r["turnover_krw"] or 0), sym, dict(r)))

        # 2b. Per-strategy sorting, quota enforcement, and multi-strategy deduplication
        merged_promoted: dict[str, dict[str, Any]] = {}
        for sid, items in strat_candidates.items():
            items.sort(key=lambda t: (t[0], t[1]), reverse=True)
            quota = max(1, int(items[0][4].get("max_daily_candidates", max_promoted)))
            for ml_s, tov, sym, pr, pol in items[:quota]:
                entry = merged_promoted.get(sym)
                if entry is None:
                    merged_promoted[sym] = {
                        "price_row": pr,
                        "ml_score": ml_s,
                        "turnover_krw": tov,
                        "policies": [pol],
                    }
                else:
                    if sid not in [p["strategy_id"] for p in entry["policies"]]:
                        entry["policies"].append(pol)

        promoted_order = sorted(
            merged_promoted.items(),
            key=lambda kv: (
                max(float(p.get("routing_risk_cap_r", 0.25)) for p in kv[1]["policies"]),
                kv[1]["ml_score"],
                kv[1]["turnover_krw"],
            ),
            reverse=True,
        )[:max_promoted]

        promoted: list[dict[str, Any]] = []
        for sym, info in promoted_order:
            pols = sorted(
                info["policies"],
                key=lambda p: (-float(p.get("routing_risk_cap_r", 0.25)), policy_order.get(p["strategy_id"], 999)),
            )
            primary = pols[0]
            active_sids = [p["strategy_id"] for p in pols]
            max_cap_r = max(float(p.get("routing_risk_cap_r", 0.25)) for p in pols)
            promoted.append(_evaluate_candidate_row(
                sym, eff_day,
                meta=meta_map.get(sym, {"name": sym}),
                price_row=info["price_row"],
                db=db, conn=conn, tier="promoted",
                precomputed_sector_map=precomputed_sector_map,
                strategy_override={
                    "primary_strategy_id": primary["strategy_id"],
                    "active_strategy_ids": active_sids,
                    "routing_risk_cap_r": max_cap_r,
                },
                management_policy=mgmt_pol,
                sizing_multiplier=sizing_multiplier,
                precomputed_peer_medians=precomputed_peer_medians,
                precomputed_bars=bulk_bars_map.get(sym),
                precomputed_index_bars=bulk_idx_bars,
                max_day_on_cutoff=eff_day,
                cached_fnd=fnd_cache.get(sym),
                cached_tec=tec_cache.get(sym),
            ))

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
                    precomputed_sector_map=precomputed_sector_map,
                    precomputed_peer_medians=precomputed_peer_medians,
                    precomputed_bars=bulk_bars_map.get(sym),
                    precomputed_index_bars=bulk_idx_bars,
                    max_day_on_cutoff=eff_day,
                    cached_fnd=fnd_cache.get(sym),
                    cached_tec=tec_cache.get(sym),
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

        if promoted:
            banner = f"승격 후보 {len(promoted)}건 · 선별 검토"
            tone = "go"
        elif (not ks11_sma60_ok and regime_deferred) or (not ks11_sma60_ok and not ks11_regime_ok):
            banner = "하락장 방어 게이트 작동 (KOSPI < 60일선) · 신규 진입 보류"
            tone = "wait"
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
            "overheat_vetoed": overheat_vetoed,
            "overheat_vetoed_count": len(overheat_vetoed),
            "ks11_bear_gate": {
                "active": ks11_bear_gate_active,
                "close": ks11_close,
                "sma20": ks11_sma20,
                "sma60": ks11_sma60,
                "ret1d_pct": ks11_ret1d_pct,
                "breadth_ratio": breadth_ratio,
                "ks11_sma60_ok": ks11_sma60_ok,
                "ks11_regime_ok": ks11_regime_ok,
            },
            "management_context": management_context,
            "top_chart_symbols": chart_syms,
            "market_regime": mkt_env,
            "scanned_count": scanned,
            "as_of_kst": now(),
            "order_authorized": False,
        }
    finally:
        conn.close()
