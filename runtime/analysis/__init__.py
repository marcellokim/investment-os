"""Common contracts and calibration registry for MNF analysis modules (pure stdlib)."""

from runtime.analysis.params import (
    CALIBRATABLE_THRESHOLDS,
    DEFAULT_REGISTRY_PATH,
    HARD_VETO_THRESHOLDS,
    evaluate_strategy_vetoes,
    get_promoted_strategy_policies,
    is_feature_promoted,
    load_calibrated_registry,
)
from runtime.analysis.schema import (
    VALID_MODULES,
    VALID_ROUTING_TIERS,
    VALID_VERDICTS,
    AnalysisEnvelope,
    make_unknown_envelope,
)

__all__ = [
    "AnalysisEnvelope",
    "CALIBRATABLE_THRESHOLDS",
    "DEFAULT_REGISTRY_PATH",
    "HARD_VETO_THRESHOLDS",
    "VALID_MODULES",
    "VALID_ROUTING_TIERS",
    "VALID_VERDICTS",
    "evaluate_strategy_vetoes",
    "get_promoted_strategy_policies",
    "is_feature_promoted",
    "load_calibrated_registry",
    "make_unknown_envelope",
]
