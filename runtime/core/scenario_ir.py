"""Executable Scenario IR — single source of truth compiling to 4 targets.

Targets:
1. `compile_to_quant`: Qlib/LEAN-compatible batch spec & deterministic config.
2. `compile_to_live_detector`: causal incremental detector using the exact same patterns & gates.
3. `compile_to_execution_plan`: G06 safe-integer KRW sizing + KRX tick + Mandate/Reservation request.
4. `compile_to_attribution`: clause-level outcome attribution -> Lessons Learned & backlog candidates.

Pure Python standard library (`order_authorized: False`).
"""

from __future__ import annotations

from decimal import Context, Decimal, ROUND_CEILING, ROUND_FLOOR, localcontext
import hashlib
import json
from typing import Any, Callable

from runtime.core import krx_market_rules
from runtime.core import mnf_gate_engine
from runtime.core import mnf_patterns

SCHEMA_VERSION = "1.0"
SCHEMA_VERSION_V1_1 = "1.1"
SUPPORTED_SCHEMA_VERSIONS = frozenset({SCHEMA_VERSION, SCHEMA_VERSION_V1_1})
_VALID_TECHNIQUE_IDS = frozenset(
    {f"T{i:02d}" for i in range(1, 39)}
    | {
        "SWING_BOX_BOTTOM",
        "SWING_TREND_REVERSAL",
        "SWING_SQUEEZE_BREAKOUT",
        "SWING_EARNINGS_PULLBACK",
        "SWING_SECTOR_ROTATION",
        "SWING_SMA60_SUPPORT",
        "SWING_PBV_BREAKOUT",
        "SWING_VOLATILITY_BREAKOUT",
        "SWING_IB2_PIVOT",
    }
)

AGGRESSIVE_FOCUSED_PROFILE: dict[str, Any] = {
    "profile_id": "aggressive_focused_swing_v1",
    "account_scope": "swing_account_only",
    "risk_per_trade_pct": "1.50",
    "exploratory_multiplier": "0.25",
    "exploratory_risk_pct": "0.375",
    "max_exploratory_open_r": "1.0",
    "max_exploratory_total_pct": "1.50",
    "max_portfolio_open_r": "6.0",
    "max_single_position_pct": "25.0",
    "max_sector_exposure_pct": "45.0",
    "max_gross_exposure_pct": "100.0",
    "daily_loss_limit_r": "3.0",
    "weekly_loss_limit_r": "6.0",
    "consecutive_loss_halving": 4,
    "max_drawdown_pct": "15.0",
}

DEFAULT_ALLOCATION_PRIORITY: dict[str, str] = {
    "simultaneous_batch": "batch_score",
    "staggered_intraday": "intraday_fcfs",
    "tie_or_qualitative": "cio_selection_required",
}

DEFAULT_EVENT_GAP_POLICY: dict[str, Any] = {
    "mode": "cio_two_options",
    "auto_liquidate": False,
    "options": ["reduce_to_1r_gap_cap", "hold_full"],
}


def _canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def ir_digest(ir_doc: dict[str, Any]) -> str:
    """Compute immutable SHA-256 digest of a canonical IR body (excluding ir_sha256 itself)."""
    body = {k: v for k, v in ir_doc.items() if k not in {"ir_sha256", "order_authorized"}}
    return hashlib.sha256(_canonical_json(body).encode("utf-8")).hexdigest()


def validate_ir(ir_doc: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize an Executable Scenario IR document."""
    if not isinstance(ir_doc, dict):
        raise ValueError("IR document must be a dict")
    schema_ver = ir_doc.get("schema_version")
    if schema_ver not in SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(f"schema_version must be one of {sorted(SUPPORTED_SCHEMA_VERSIONS)}")
    for req in ("scenario_id", "hypothesis", "invalidation_clause", "expires_at"):
        val = ir_doc.get(req)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"IR missing non-empty string field: {req}")

    patterns = ir_doc.get("patterns")
    if patterns is None:
        patterns = list(mnf_patterns.PATTERN_IDS)
    if not isinstance(patterns, list) or not patterns or any(p not in mnf_patterns.PATTERN_IDS for p in patterns):
        raise ValueError("patterns must be a non-empty subset of P01..P08")

    enabled = ir_doc.get("enabled_patterns")
    if enabled is None:
        enabled = list(patterns)
    if not isinstance(enabled, list) or any(p not in patterns for p in enabled):
        raise ValueError("enabled_patterns must be a subset of patterns")

    gate_mode = ir_doc.get("gate_mode", "innovative_v2")
    if gate_mode not in {"canonical_v1", "innovative_v2"}:
        raise ValueError("gate_mode must be 'canonical_v1' or 'innovative_v2'")

    risk_profile = {**AGGRESSIVE_FOCUSED_PROFILE, **(ir_doc.get("risk_profile") or {})}
    stop_policy = {**mnf_patterns.DEFAULT_HYBRID_STOP_POLICY, **(ir_doc.get("stop_policy") or {})}
    alloc_policy = {**DEFAULT_ALLOCATION_PRIORITY, **(ir_doc.get("allocation_priority") or {})}
    event_policy = {**DEFAULT_EVENT_GAP_POLICY, **(ir_doc.get("event_gap_policy") or {})}

    raw_th = ir_doc.get("pattern_thresholds") or {}
    if not isinstance(raw_th, dict):
        raise ValueError("pattern_thresholds must be a dict")
    thresholds: dict[str, dict[str, Any]] = {}
    for pid in patterns:
        thresholds[pid] = {**mnf_patterns.DEFAULT_PATTERN_THRESHOLDS[pid], **(raw_th.get(pid) or {})}

    clauses = ir_doc.get("clauses")
    if clauses is None:
        clauses = {
            "market_gate": "G01 market/strategy/schedule",
            "pattern": ",".join(enabled),
            "mtf": "weekly_bias->daily_structure->intraday_timing",
            "sizing": "G06 safe-integer KRW + tick + cost + slippage",
            "stop_mode": stop_policy["mode"],
            "event_gap": event_policy["mode"],
        }
    elif not isinstance(clauses, dict):
        raise ValueError("clauses must be a dict")

    normalized: dict[str, Any] = {
        "schema_version": schema_ver,
        "scenario_id": ir_doc["scenario_id"].strip(),
        "version": str(ir_doc.get("version", "1.0.0")),
        "hypothesis": ir_doc["hypothesis"].strip(),
        "invalidation_clause": ir_doc["invalidation_clause"].strip(),
        "expires_at": ir_doc["expires_at"].strip(),
        "gate_mode": gate_mode,
        "patterns": list(dict.fromkeys(patterns)),
        "enabled_patterns": list(dict.fromkeys(enabled)),
        "pattern_thresholds": thresholds,
        "risk_profile": risk_profile,
        "stop_policy": stop_policy,
        "allocation_priority": alloc_policy,
        "event_gap_policy": event_policy,
        "clauses": dict(clauses),
    }
    # v1.1 additive analysis fields (omitted when schema_version == "1.0" and not supplied)
    if schema_ver == SCHEMA_VERSION_V1_1 or any(
        k in ir_doc for k in ("techniques", "require_mtf_aligned", "max_fakeout_signals", "fundamental_hard_gate")
    ):
        raw_techs = ir_doc.get("techniques")
        if raw_techs is not None:
            if not isinstance(raw_techs, list) or not raw_techs or any(t not in _VALID_TECHNIQUE_IDS for t in raw_techs):
                raise ValueError("techniques must be a non-empty subset of T01..T33 or swing complements")
            normalized["techniques"] = list(dict.fromkeys(raw_techs))
        else:
            normalized["techniques"] = []
        req_mtf = ir_doc.get("require_mtf_aligned", True)
        if type(req_mtf) is not bool:
            raise ValueError("require_mtf_aligned must be boolean")
        normalized["require_mtf_aligned"] = req_mtf
        max_fk = ir_doc.get("max_fakeout_signals", 2)
        if type(max_fk) is not int or not 0 <= max_fk <= 7:
            raise ValueError("max_fakeout_signals must be int 0..7")
        normalized["max_fakeout_signals"] = max_fk
        fnd_hg = ir_doc.get("fundamental_hard_gate", True)
        if type(fnd_hg) is not bool:
            raise ValueError("fundamental_hard_gate must be boolean")
        normalized["fundamental_hard_gate"] = fnd_hg
    normalized["ir_sha256"] = ir_digest(normalized)
    normalized["order_authorized"] = False
    return normalized


def compile_to_quant(ir_doc: dict[str, Any]) -> dict[str, Any]:
    """Target 1: Compile IR into a Qlib/LEAN-compatible quantitative backtest specification."""
    ir = validate_ir(ir_doc)
    out = {
        "target": "quant_compiler",
        "ir_sha256": ir["ir_sha256"],
        "scenario_id": ir["scenario_id"],
        "version": ir["version"],
        "execution": {
            "signal_bar_close_same_bar_fill": False,
            "fill_at": "next_open",
            "enforce_krx_ticks": True,
            "enforce_price_limits": True,
        },
        "patterns": {
            "enabled": list(ir["enabled_patterns"]),
            "thresholds": ir["pattern_thresholds"],
        },
        "risk_profile": ir["risk_profile"],
        "stop_policy": ir["stop_policy"],
        "ablation": {
            "start_date_offsets": [0, 5, 10, 15, 20],
            "check_ex_top2_outliers": True,
        },
        "order_authorized": False,
    }
    if "techniques" in ir:
        out["analysis_guards"] = {
            "techniques": list(ir["techniques"]),
            "require_mtf_aligned": ir["require_mtf_aligned"],
            "max_fakeout_signals": ir["max_fakeout_signals"],
            "fundamental_hard_gate": ir["fundamental_hard_gate"],
        }
    return out


def compile_to_live_detector(
    ir_doc: dict[str, Any],
    *,
    rules_spec: dict[str, Any] | None = None,
) -> Callable[..., dict[str, Any]]:
    """Target 2: Compile IR into a causal detector shared verbatim by batch & live replay."""
    ir = validate_ir(ir_doc)
    rules = mnf_gate_engine.load_canonical_rules() if rules_spec is None else rules_spec

    def _detect(
        bars: list[dict[str, Any]],
        *,
        end: int | None = None,
        context: dict[str, Any] | None = None,
        gate_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        pat_eval = mnf_patterns.evaluate_all_patterns(
            bars,
            end=end,
            enabled_patterns=ir["enabled_patterns"],
            context=context,
            thresholds_by_pattern=ir["pattern_thresholds"],
        )
        matched = pat_eval["matched_patterns"]
        primary_pat = matched[0] if matched else None
        gate_result = None
        if gate_payload is not None:
            merged = dict(gate_payload)
            if primary_pat is not None:
                merged.setdefault("pattern_id", primary_pat)
                merged.setdefault("enabled", True)
                for pkey, pval in pat_eval["patterns"][primary_pat]["predicates"].items():
                    merged.setdefault(pkey, pval)
            gate_result = mnf_gate_engine.evaluate_route_detailed(
                rules,
                merged.get("route", "new_risk"),
                merged,
                mode=ir["gate_mode"],
            )
        return {
            "target": "live_detector",
            "ir_sha256": ir["ir_sha256"],
            "scenario_id": ir["scenario_id"],
            "matched_patterns": matched,
            "primary_pattern": primary_pat,
            "patterns": pat_eval["patterns"],
            "gate_result": gate_result,
            "order_authorized": False,
        }

    return _detect


def compile_to_execution_plan(
    ir_doc: dict[str, Any],
    *,
    symbol: str,
    entry_krw: int,
    invalidation_krw: int,
    target_krw: int,
    stress_exit_krw: int,
    equity_krw: int,
    existing_exposure_krw: int = 0,
    existing_open_risk_krw: int = 0,
    existing_sector_exposure_krw: int = 0,
    existing_exploratory_open_risk_krw: int = 0,
    orderbook: dict[str, Any] | None = None,
    avg_daily_turnover_krw: int | None = None,
    max_adv_participation_pct: Decimal | str = Decimal("5.0"),
    vol_target_cap_qty: int | None = None,
    exploratory: bool = False,
    instrument_type: str = "stock",
    side_fee_bps: Decimal | str = Decimal("1.5"),
    sell_tax_bps: Decimal | str = Decimal("15.0"),
    fallback_slippage_bps: Decimal | str = Decimal("10.0"),
) -> dict[str, Any]:
    """Target 3: Compile IR into a KRX-tick-aligned, G06 safe-integer execution plan."""
    ir = validate_ir(ir_doc)
    if type(equity_krw) is not int or equity_krw <= 0:
        raise ValueError("equity_krw must be a positive integer")
    for name, val in (
        ("entry_krw", entry_krw),
        ("invalidation_krw", invalidation_krw),
        ("target_krw", target_krw),
        ("stress_exit_krw", stress_exit_krw),
    ):
        if type(val) is not int or val <= 0:
            raise ValueError(f"{name} must be a positive integer")

    entry_tick = krx_market_rules.round_krx_tick(entry_krw, mode="floor", instrument_type=instrument_type)
    inval_tick = krx_market_rules.round_krx_tick(invalidation_krw, mode="floor", instrument_type=instrument_type)
    target_tick = krx_market_rules.round_krx_tick(target_krw, mode="floor", instrument_type=instrument_type)
    stress_tick = krx_market_rules.round_krx_tick(stress_exit_krw, mode="floor", instrument_type=instrument_type)
    if not (stress_tick <= inval_tick < entry_tick < target_tick):
        raise ValueError("invalid price order after KRX tick alignment: require stress <= invalidation < entry < target")

    prof = ir["risk_profile"]
    with localcontext(Context(prec=38)):
        eq = Decimal(equity_krw)
        base_1r = int((eq * Decimal(str(prof["risk_per_trade_pct"])) / Decimal(100)).to_integral_value(rounding=ROUND_FLOOR))
        exp_mult = Decimal(str(prof["exploratory_multiplier"]))
        max_open_r = int((Decimal(base_1r) * Decimal(str(prof["max_portfolio_open_r"]))).to_integral_value(rounding=ROUND_FLOOR))
        max_exp_r = int((eq * Decimal(str(prof["max_exploratory_total_pct"])) / Decimal(100)).to_integral_value(rounding=ROUND_FLOOR))
        max_pos_val = int((eq * Decimal(str(prof["max_single_position_pct"])) / Decimal(100)).to_integral_value(rounding=ROUND_FLOOR))
        max_sector_val = int((eq * Decimal(str(prof["max_sector_exposure_pct"])) / Decimal(100)).to_integral_value(rounding=ROUND_FLOOR))
        max_gross_val = int((eq * Decimal(str(prof["max_gross_exposure_pct"])) / Decimal(100)).to_integral_value(rounding=ROUND_FLOOR))

        eff_budget = int((Decimal(base_1r) * exp_mult).to_integral_value(rounding=ROUND_FLOOR)) if exploratory else base_1r
        rem_open_r = max(0, max_open_r - existing_open_risk_krw)
        if exploratory:
            rem_exp_r = max(0, max_exp_r - existing_exploratory_open_risk_krw)
            eff_budget = min(eff_budget, rem_exp_r)
        eff_budget = min(eff_budget, rem_open_r)

        cost_per_share = krx_market_rules.estimate_krx_roundtrip_cost_krw(
            entry_tick, side_fee_bps=side_fee_bps, sell_tax_bps=sell_tax_bps
        )
        initial_slip_info = krx_market_rules.estimate_orderbook_slippage_krw(
            orderbook, 1, side="buy", ref_price_krw=entry_tick, fallback_bps=fallback_slippage_bps
        )
        unit_risk = entry_tick - inval_tick + cost_per_share + initial_slip_info["slippage_per_share_krw"]
        if unit_risk <= 0:
            raise ValueError("unit_risk must be positive")

        exposure_cap_qty = min(
            max_pos_val // entry_tick,
            max(0, max_sector_val - existing_sector_exposure_krw) // entry_tick,
            max(0, max_gross_val - existing_exposure_krw) // entry_tick,
        )
        if avg_daily_turnover_krw is not None:
            adv_cap_val = int((Decimal(avg_daily_turnover_krw) * Decimal(str(max_adv_participation_pct)) / Decimal(100)).to_integral_value(rounding=ROUND_FLOOR))
            liquidity_cap_qty = adv_cap_val // entry_tick
        else:
            liquidity_cap_qty = exposure_cap_qty

        qty_candidates = {
            "g06_risk": eff_budget // unit_risk,
            "exposure_cap": exposure_cap_qty,
            "liquidity_cap": liquidity_cap_qty,
        }
        if vol_target_cap_qty is not None:
            if type(vol_target_cap_qty) is not int or vol_target_cap_qty < 0:
                raise ValueError("vol_target_cap_qty must be a nonnegative integer")
            qty_candidates["vol_target_cap"] = vol_target_cap_qty

        qty = min(qty_candidates.values())
        final_slip = (
            krx_market_rules.estimate_orderbook_slippage_krw(
                orderbook, qty, side="buy", ref_price_krw=entry_tick, fallback_bps=fallback_slippage_bps
            )
            if qty > 0
            else initial_slip_info
        )
        if qty > 0 and final_slip["depth_sufficient"] is False:
            qty = min(qty, int(final_slip["max_fillable_qty"] or 0))
            qty_candidates["orderbook_depth_cap"] = qty

        # Recompute unit risk with actual depth slippage so risk budget is never breached.
        final_unit_risk = entry_tick - inval_tick + cost_per_share + final_slip["slippage_per_share_krw"]
        if qty > 0 and qty * final_unit_risk > eff_budget:
            qty = eff_budget // final_unit_risk
            qty_candidates["g06_risk_after_depth"] = qty

        # Validate conservative risk integer ceiling for reporting
        planned_open_risk_krw = qty * final_unit_risk
        planned_exposure_krw = qty * entry_tick
        r_mult = (
            Decimal(target_tick - entry_tick - cost_per_share) / Decimal(final_unit_risk)
            if final_unit_risk > 0
            else Decimal(0)
        )
        binding = [k for k, v in qty_candidates.items() if v == qty]

    return {
        "target": "execution_plan",
        "ir_sha256": ir["ir_sha256"],
        "scenario_id": ir["scenario_id"],
        "symbol": symbol,
        "instrument_type": instrument_type,
        "exploratory": exploratory,
        "status": "sized" if qty > 0 else "no_capacity",
        "quantity": qty,
        "prices_krw": {
            "entry": entry_tick,
            "invalidation": inval_tick,
            "target": target_tick,
            "stress_exit": stress_tick,
        },
        "cost_per_share_krw": cost_per_share,
        "slippage": final_slip,
        "unit_risk_krw": final_unit_risk,
        "planned_open_risk_krw": planned_open_risk_krw,
        "planned_exposure_krw": planned_exposure_krw,
        "effective_risk_budget_krw": eff_budget,
        "r_multiple": f"{r_mult:.2f}",
        "limits_qty": qty_candidates,
        "binding_limits": binding,
        "stop_policy": ir["stop_policy"],
        "event_gap_policy": ir["event_gap_policy"],
        "mandate_request": {
            "strategy_id": ir["scenario_id"],
            "ir_sha256": ir["ir_sha256"],
            "allowed_patterns": list(ir["enabled_patterns"]),
            "equity_krw": equity_krw,
            "max_open_risk_krw": max_open_r,
            "max_exploratory_open_risk_krw": max_exp_r,
            "max_total_exposure_krw": max_gross_val,
            "expires_at": ir["expires_at"],
        },
        "order_authorized": False,
    }


def compile_to_attribution(
    ir_doc: dict[str, Any],
    trade_record: dict[str, Any],
) -> dict[str, Any]:
    """Target 4: Attribute trade outcome to IR clauses and emit lesson/backlog candidates."""
    ir = validate_ir(ir_doc)
    if not isinstance(trade_record, dict):
        raise ValueError("trade_record must be a dict")
    r_raw = trade_record.get("realized_r")
    realized_r = Decimal(str(r_raw)) if r_raw is not None else None
    adherence = str(trade_record.get("adherence", "unknown"))
    exploratory = bool(trade_record.get("exploratory", False))
    regime_mismatch = bool(trade_record.get("regime_mismatch", False))
    rule_gap = bool(trade_record.get("rule_gap", False))
    data_issue = bool(trade_record.get("data_issue", False))

    if adherence == "deviation":
        bucket = "execution_error"
        root_cause = "X"
        clause_id = "sizing" if trade_record.get("size_violation") else "stop_mode"
    elif rule_gap or data_issue:
        bucket = "rule_gap"
        root_cause = "D" if data_issue else "E"
        clause_id = "mtf" if data_issue else "pattern"
    elif regime_mismatch:
        bucket = "regime_mismatch"
        root_cause = "M"
        clause_id = "market_gate"
    else:
        bucket = "normal_loss" if (realized_r is not None and realized_r <= 0) else "thesis_realized"
        root_cause = "S"
        clause_id = "pattern"

    disposition = "spawn_dev_backlog" if bucket in {"rule_gap"} else (
        "propose_prohibition" if bucket == "execution_error" else "keep_as_note"
    )
    lesson_candidate = {
        "ir_sha256": ir["ir_sha256"],
        "scenario_id": ir["scenario_id"],
        "root_cause_tag": root_cause,
        "clause_id": clause_id,
        "bucket": bucket,
        "exploratory": exploratory,
        "realized_r": f"{realized_r:.2f}" if realized_r is not None else None,
        "traceability": {
            "trade_id": trade_record.get("trade_id"),
            "symbol": trade_record.get("symbol"),
            "entry_day": trade_record.get("entry_day"),
            "exit_day": trade_record.get("exit_day"),
        },
        "applicability": trade_record.get("market_grade", "unspecified"),
        "disposition": disposition,
    }
    backlog_candidate = None
    if disposition == "spawn_dev_backlog":
        backlog_candidate = {
            "category": "data_gap" if data_issue else "rule_gap",
            "source_stage": "stage4_attribution",
            "evidence_refs": [ir["ir_sha256"], str(trade_record.get("trade_id", ""))],
            "problem_statement": str(trade_record.get("summary") or f"{clause_id} gap observed in {ir['scenario_id']}"),
            "priority": "high" if exploratory else "normal",
            "status": "proposed",
        }
    return {
        "target": "attribution",
        "ir_sha256": ir["ir_sha256"],
        "scenario_id": ir["scenario_id"],
        "bucket": bucket,
        "attributed_clause": clause_id,
        "clause_text": ir["clauses"].get(clause_id),
        "lesson_candidate": lesson_candidate,
        "backlog_candidate": backlog_candidate,
        "order_authorized": False,
    }
