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
