"""Shared immutable output envelope for Investment OS MNF analysis modules.

Pure Python 3.12 stdlib. Enforces fail-closed invariants:
- `order_authorized` MUST always be `False`.
- `verdict == "HARD_VETO"` MUST always map to `routing_tier == "BLOCK"`.
- Missing or unverified facts MUST be recorded explicitly in `missing_fields`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import json
from typing import Any

VALID_MODULES = frozenset({"market_regime", "fundamental", "technical", "microstructure"})
VALID_VERDICTS = frozenset({"PASS", "WATCH", "HARD_VETO", "WAIT", "UNKNOWN"})
VALID_ROUTING_TIERS = frozenset({"1.0R", "0.25R", "BLOCK", "REPORT_ONLY"})


def _validate_iso_day(value: str, field_name: str) -> None:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a YYYY-MM-DD string")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a valid YYYY-MM-DD date") from exc
    if parsed.isoformat() != value:
        raise ValueError(f"{field_name} must be formatted as YYYY-MM-DD")


@dataclass(frozen=True)
class AnalysisEnvelope:
    """Immutable standardized envelope emitted by every `runtime/analysis` module."""

    module: str
    as_of_kst: str
    data_cutoff: str
    verdict: str
    routing_tier: str
    hard_veto_reasons: tuple[str, ...]
    missing_fields: tuple[str, ...]
    rule_ids: tuple[str, ...]
    evidence: dict[str, Any]
    calibrated_version: str
    order_authorized: bool = False

    def __post_init__(self) -> None:
        if self.module not in VALID_MODULES:
            raise ValueError(f"module must be one of {sorted(VALID_MODULES)}")
        if not isinstance(self.as_of_kst, str) or not self.as_of_kst.strip():
            raise ValueError("as_of_kst must be a non-empty ISO-8601 string")
        _validate_iso_day(self.data_cutoff, "data_cutoff")
        if self.verdict not in VALID_VERDICTS:
            raise ValueError(f"verdict must be one of {sorted(VALID_VERDICTS)}")
        if self.routing_tier not in VALID_ROUTING_TIERS:
            raise ValueError(f"routing_tier must be one of {sorted(VALID_ROUTING_TIERS)}")
        if self.order_authorized is not False:
            raise ValueError("order_authorized must always be False")
        if self.verdict == "HARD_VETO" and self.routing_tier != "BLOCK":
            raise ValueError("HARD_VETO verdict requires routing_tier == 'BLOCK'")
        if self.verdict == "HARD_VETO" and not self.hard_veto_reasons:
            raise ValueError("HARD_VETO verdict requires at least one hard_veto_reason")
        if not isinstance(self.evidence, dict):
            raise ValueError("evidence must be a dict")
        if not isinstance(self.calibrated_version, str) or not self.calibrated_version.strip():
            raise ValueError("calibrated_version must be a non-empty string")
        for attr in ("hard_veto_reasons", "missing_fields", "rule_ids"):
            val = getattr(self, attr)
            if not isinstance(val, tuple) or not all(isinstance(x, str) for x in val):
                raise ValueError(f"{attr} must be a tuple of strings")
        # Enforce strict JSON serializability (reject NaN / Infinity).
        json.dumps(self.to_dict(), allow_nan=False, ensure_ascii=False)

    def to_dict(self) -> dict[str, Any]:
        """Serialize envelope deterministically with tuples converted to lists."""
        return {
            "module": self.module,
            "as_of_kst": self.as_of_kst,
            "data_cutoff": self.data_cutoff,
            "verdict": self.verdict,
            "routing_tier": self.routing_tier,
            "hard_veto_reasons": list(self.hard_veto_reasons),
            "missing_fields": list(self.missing_fields),
            "rule_ids": list(self.rule_ids),
            "evidence": self.evidence,
            "calibrated_version": self.calibrated_version,
            "order_authorized": False,
        }


def make_unknown_envelope(
    module: str,
    *,
    as_of_kst: str,
    data_cutoff: str,
    missing_fields: tuple[str, ...] | list[str],
    rule_ids: tuple[str, ...] | list[str] = (),
    evidence: dict[str, Any] | None = None,
    calibrated_version: str = "v0-uncalibrated",
) -> AnalysisEnvelope:
    """Fail-closed helper returning an UNKNOWN / REPORT_ONLY envelope when inputs are missing."""
    missing = tuple(str(x) for x in missing_fields)
    if not missing:
        raise ValueError("make_unknown_envelope requires at least one missing field")
    return AnalysisEnvelope(
        module=module,
        as_of_kst=as_of_kst,
        data_cutoff=data_cutoff,
        verdict="UNKNOWN",
        routing_tier="REPORT_ONLY",
        hard_veto_reasons=(),
        missing_fields=missing,
        rule_ids=tuple(str(x) for x in rule_ids),
        evidence=dict(evidence or {}),
        calibrated_version=calibrated_version,
        order_authorized=False,
    )
