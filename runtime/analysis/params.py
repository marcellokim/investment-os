"""Fixed Hard Veto thresholds vs. OOS-calibratable parameters and registry loader.

Pure Python 3.12 stdlib. Hard Veto gates are explicitly fixed by CIO policy and
block immediately. Calibratable thresholds remain `REPORT_ONLY` unless promoted
in `calibrated_registry.json` after passing 5-year full-universe OOS ablation.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULT_REGISTRY_PATH = Path(__file__).resolve().with_name("calibrated_registry.json")
PROMOTED_AUTHORITIES = frozenset({"ranking", "routing_025r_10r"})

HARD_VETO_THRESHOLDS: dict[str, Any] = {
    "non_clean_audit_opinions": frozenset(
        {"한정", "부적정", "의견거절", "qualified", "adverse", "disclaimer"}
    ),
    "capital_impairment_ratio_min": 0.50,  # equity / paid_in_capital < 0.50 -> HARD_VETO
    "equity_zero_or_negative": True,       # equity <= 0 -> HARD_VETO (완전자본잠식)
    "consecutive_op_loss_quarters_with_neg_ocf": 4,
    "dilution_events_365d_max": 2,         # >= 2 events in 365 days -> HARD_VETO
    "dilution_events_730d_max": 3,         # >= 3 events in 730 days -> HARD_VETO
    "block_on_vi_active": True,
    "block_on_trading_halt": True,
    "max_spread_bps_hard_block": 80.0,
}

CALIBRATABLE_THRESHOLDS: dict[str, dict[str, Any]] = {
    "market_regime.breakout_fail_lock_count": {
        "candidate_value": 2,
        "default_authority": "REPORT_ONLY",
        "rule_id": "MNF-MKT-018",
    },
    "market_regime.leader_rotation_lock_days": {
        "candidate_value": 2,
        "default_authority": "REPORT_ONLY",
        "rule_id": "MNF-MKT-024",
    },
    "fundamental.ocf_to_op_min": {
        "candidate_value": 0.70,
        "default_authority": "REPORT_ONLY",
        "rule_id": "MNF-FND-014",
    },
    "fundamental.dcf_tv_share_warn_pct": {
        "candidate_value": 75.0,
        "default_authority": "REPORT_ONLY",
        "rule_id": "MNF-FND-022",
    },
    "technical.volume_expansion_ratio": {
        "candidate_value": 1.50,
        "default_authority": "REPORT_ONLY",
        "rule_id": "MNF-TEC-011",
    },
    "technical.air_pocket_gap_pct": {
        "candidate_value": 4.0,
        "default_authority": "REPORT_ONLY",
        "rule_id": "MNF-TEC-027",
    },
    "microstructure.spoof_wall_ratio_min": {
        "candidate_value": 4.0,
        "default_authority": "REPORT_ONLY",
        "rule_id": "MNF-TEC-041",
    },
}

_BOOTSTRAP_FALLBACK: dict[str, Any] = {
    "schema_version": "1.0",
    "version": "v0-uncalibrated",
    "status": "bootstrap_report_only",
    "features": {},
    "order_authorized": False,
}


def load_calibrated_registry(path: Path | None = None) -> dict[str, Any]:
    """Load and validate calibrated feature registry; fails closed to REPORT_ONLY."""
    target = Path(path) if path is not None else DEFAULT_REGISTRY_PATH
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {**_BOOTSTRAP_FALLBACK, "fallback_reason": "registry_missing_or_unreadable"}

    if not isinstance(raw, dict):
        return {**_BOOTSTRAP_FALLBACK, "fallback_reason": "registry_not_object"}
    if raw.get("order_authorized") is not False:
        return {**_BOOTSTRAP_FALLBACK, "fallback_reason": "registry_order_authorized_violation"}
    if not isinstance(raw.get("schema_version"), str) or not raw["schema_version"].strip():
        return {**_BOOTSTRAP_FALLBACK, "fallback_reason": "registry_missing_schema_version"}
    if not isinstance(raw.get("features"), dict):
        return {**_BOOTSTRAP_FALLBACK, "fallback_reason": "registry_missing_features_map"}

    return dict(raw)


def is_feature_promoted(feature_id: str, *, registry: dict[str, Any] | None = None) -> bool:
    """Return True only when feature passed OOS ablation and holds ranking/routing authority."""
    if not isinstance(feature_id, str) or not feature_id.strip():
        return False
    reg = registry if isinstance(registry, dict) else load_calibrated_registry()
    if reg.get("order_authorized") is not False:
        return False
    features = reg.get("features")
    if not isinstance(features, dict):
        return False
    entry = features.get(feature_id)
    if not isinstance(entry, dict):
        return False
    return entry.get("oos_passed") is True and entry.get("authority") in PROMOTED_AUTHORITIES


_VALID_MARKET_GATES = frozenset({"none", "ks11_regime", "ks11_sma60"})


def _normalize_policy(strategy_id: str, raw_pol: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(strategy_id, str) or not strategy_id.strip():
        return None
    if not isinstance(raw_pol, dict):
        return None
    base_tech = raw_pol.get("base_technique")
    if not isinstance(base_tech, str) or not base_tech.strip():
        return None
    authority = raw_pol.get("authority")
    if authority != "routing_025r_10r":
        return None
    market_gate = str(raw_pol.get("market_gate") or "ks11_sma60")
    if market_gate not in _VALID_MARKET_GATES:
        return None
    reg_key = raw_pol.get("registry_feature_key")
    if not isinstance(reg_key, str) or not reg_key.strip():
        return None

    ml_raw = raw_pol.get("ml_veto") if isinstance(raw_pol.get("ml_veto"), dict) else {}
    pmax_raw = ml_raw.get("percentile_max")
    pmax = float(pmax_raw) if isinstance(pmax_raw, (int, float)) and not isinstance(pmax_raw, bool) else None
    t35_raw = raw_pol.get("t35_overheat_veto") if isinstance(raw_pol.get("t35_overheat_veto"), dict) else {}

    try:
        cap_r = float(raw_pol.get("routing_risk_cap_r", 0.25))
    except (TypeError, ValueError):
        return None
    cap_r = max(0.25, min(1.0, cap_r))
    try:
        max_cand = int(raw_pol.get("max_daily_candidates", 2))
    except (TypeError, ValueError):
        return None
    if max_cand < 1:
        max_cand = 1

    return {
        "strategy_id": strategy_id.strip(),
        "base_technique": base_tech.strip(),
        "require_weekly_mtf_up": bool(raw_pol.get("require_weekly_mtf_up", True)),
        "market_gate": market_gate,
        "ml_veto": {
            "enabled": bool(ml_raw.get("enabled", False)),
            "percentile_max": pmax,
            "block_overheated_warn": bool(ml_raw.get("block_overheated_warn", ml_raw.get("enabled", False))),
        },
        "t35_overheat_veto": {
            "enabled": bool(t35_raw.get("enabled", False)),
        },
        "authority": "routing_025r_10r",
        "routing_risk_cap_r": cap_r,
        "max_daily_candidates": max_cand,
        "registry_feature_key": reg_key.strip(),
    }


def get_promoted_strategy_policies(registry: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Return validated promoted strategy policies from registry (fails closed to `[]`).

    If `strategy_policies` is absent (legacy/synthetic test registries), synthesizes
    backward-compatible policies from `features["technical.*"]` entries holding
    `routing_025r_10r` authority.
    """
    reg = registry if isinstance(registry, dict) else load_calibrated_registry()
    if reg.get("order_authorized") is not False:
        return []
    features = reg.get("features")
    if not isinstance(features, dict):
        return []

    raw_policies = reg.get("strategy_policies")
    out: list[dict[str, Any]] = []
    if isinstance(raw_policies, dict) and raw_policies:
        for sid, raw_pol in raw_policies.items():
            norm = _normalize_policy(str(sid), raw_pol)
            if norm is None:
                continue
            feat_entry = features.get(norm["registry_feature_key"])
            if (
                not isinstance(feat_entry, dict)
                or feat_entry.get("oos_passed") is not True
                or feat_entry.get("authority") != "routing_025r_10r"
            ):
                continue
            out.append(norm)
        return out

    # Backward-compatible synthesis when `strategy_policies` key is absent
    for fk, fv in features.items():
        if not isinstance(fk, str) or not fk.startswith("technical."):
            continue
        if not isinstance(fv, dict):
            continue
        if fv.get("oos_passed") is not True or fv.get("authority") != "routing_025r_10r":
            continue
        short_id = fk[len("technical.") :]
        if short_id.endswith("+weekly_mtf"):
            base_tech = short_id[: -len("+weekly_mtf")]
            req_mtf = True
        else:
            base_tech = short_id
            req_mtf = False
        if not base_tech:
            continue
        out.append({
            "strategy_id": short_id,
            "base_technique": base_tech,
            "require_weekly_mtf_up": req_mtf,
            "market_gate": "ks11_sma60",
            "ml_veto": {
                "enabled": False,
                "percentile_max": None,
                "block_overheated_warn": False,
            },
            "t35_overheat_veto": {"enabled": False},
            "authority": "routing_025r_10r",
            "routing_risk_cap_r": 1.0,
            "max_daily_candidates": 5,
            "registry_feature_key": fk,
        })
    return out


def evaluate_strategy_vetoes(
    policy: dict[str, Any],
    *,
    ks11_sma60_ok: bool | None,
    ks11_regime_ok: bool | None,
    ml_row: dict[str, Any] | None,
    t35_overheat: bool = False,
) -> dict[str, Any]:
    """Evaluate Tier-2 strategy-scoped vetoes (market gate, ML veto, T35 overheat)."""
    market_gate = str(policy.get("market_gate") or "none")
    if market_gate == "ks11_sma60" and ks11_sma60_ok is False:
        return {"passed": False, "blocked_by": "market_gate", "reason": "ks11_below_sma60"}
    if market_gate == "ks11_regime" and ks11_regime_ok is False:
        return {"passed": False, "blocked_by": "market_gate", "reason": "ks11_bear_death_cross"}

    ml_cfg = policy.get("ml_veto") if isinstance(policy.get("ml_veto"), dict) else {}
    if ml_cfg.get("enabled") is True and isinstance(ml_row, dict):
        raw_pct = ml_row.get("percentile")
        pct = float(raw_pct) if raw_pct is not None else None
        pmax_raw = ml_cfg.get("percentile_max")
        pmax = float(pmax_raw) if pmax_raw is not None else None
        hit_over = bool(ml_cfg.get("block_overheated_warn", True)) and bool(ml_row.get("overheated_warn"))
        hit_pct = pmax is not None and pct is not None and pct <= pmax
        if hit_over or hit_pct:
            label = int(round(pmax)) if pmax is not None else 25
            return {"passed": False, "blocked_by": "ml_veto", "reason": f"ml_bot{label}_veto"}

    t35_cfg = policy.get("t35_overheat_veto") if isinstance(policy.get("t35_overheat_veto"), dict) else {}
    if t35_cfg.get("enabled") is True and bool(t35_overheat):
        return {"passed": False, "blocked_by": "t35_overheat", "reason": "t35_parabolic_overheat"}

    return {"passed": True, "blocked_by": None, "reason": None}
