"""Verification suite for the imported MNF v1.0.0 developer specification package."""

from __future__ import annotations

import json
import pathlib
import unittest
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SPEC_DIR = REPO_ROOT / "research/investor-methods/mnf-spec-v1"
RULES_PATH = SPEC_DIR / "MNF_rules.json"
SOURCES_PATH = SPEC_DIR / "MNF_sources.jsonl"
METHODOLOGY_PATH = SPEC_DIR / "MNF_methodology.md"


def _check_bool_field(val: Any) -> str:
    """Classify a three-valued boolean field according to MNF_rules.json."""
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    return "invalid"


def _eval_require_all(gate: dict[str, Any], payload: dict[str, Any]) -> str | None:
    has_null = False
    has_false = False
    for field in gate["required"]:
        if field not in payload:
            has_null = True
            continue
        cls = _check_bool_field(payload[field])
        if cls == "invalid":
            return "REJECT_INPUT"
        if cls == "false":
            has_false = True
        elif cls == "null":
            has_null = True
    if has_false:
        return gate["on_false"]
    if has_null:
        return gate["on_unknown"]
    return None


def _eval_pattern_require_all(
    gate: dict[str, Any], patterns_by_id: dict[str, dict[str, Any]], payload: dict[str, Any]
) -> str | None:
    pid = payload.get("pattern_id")
    if not isinstance(pid, str) or pid not in patterns_by_id:
        return gate["on_unknown"]

    enabled_cls = _check_bool_field(payload.get("enabled"))
    if enabled_cls == "invalid":
        return "REJECT_INPUT"
    if enabled_cls == "false":
        return gate["on_disabled"]
    if enabled_cls == "null":
        return gate["on_unknown"]

    pattern = patterns_by_id[pid]
    return _eval_require_all(
        {
            "required": pattern["required"],
            "on_false": gate["on_false"],
            "on_unknown": gate["on_unknown"],
        },
        payload,
    )


def _eval_position_size(gate: dict[str, Any], payload: dict[str, Any]) -> Any:
    fields = (
        "entry",
        "invalidation",
        "estimated_cost",
        "modeled_slippage",
        "risk_budget",
        "exposure_cap_qty",
        "liquidity_cap_qty",
    )
    vals: dict[str, int] = {}
    for name in fields:
        if name not in payload or payload[name] is None:
            return gate["on_missing"]
        raw = payload[name]
        if isinstance(raw, bool) or not isinstance(raw, int):
            return gate["on_invalid"]
        vals[name] = raw

    if (
        vals["entry"] <= vals["invalidation"]
        or vals["invalidation"] <= 0
        or vals["estimated_cost"] < 0
        or vals["modeled_slippage"] < 0
        or vals["risk_budget"] < 0
        or vals["exposure_cap_qty"] < 0
        or vals["liquidity_cap_qty"] < 0
    ):
        return gate["on_invalid"]

    unit_risk = (
        vals["entry"]
        - vals["invalidation"]
        + vals["estimated_cost"]
        + vals["modeled_slippage"]
    )
    if unit_risk <= 0:
        return gate["on_invalid"]

    risk_qty = vals["risk_budget"] // unit_risk
    qty = min(risk_qty, vals["exposure_cap_qty"], vals["liquidity_cap_qty"])
    if qty <= 0:
        return gate["on_zero"]
    return [gate["on_positive"], qty]


def evaluate_route(rules_spec: dict[str, Any], route_name: str, payload: dict[str, Any]) -> Any:
    """Reference evaluator matching MNF_rules.json contract semantics."""
    if route_name not in rules_spec["routes"]:
        return "REJECT_INPUT"

    fresh_cls = _check_bool_field(payload.get("fresh"))
    if fresh_cls == "invalid":
        return "REJECT_INPUT"
    if fresh_cls != "true":
        return (
            rules_spec["defaults"]["missing_or_stale_holding"]
            if route_name == "existing_position"
            else rules_spec["defaults"]["missing_or_stale_decision"]
        )

    patterns_by_id = {p["id"]: p for p in rules_spec["patterns"]}

    for gate in rules_spec["routes"][route_name]:
        kind = gate["kind"]
        if kind == "trigger":
            field = gate["field"]
            cls = _check_bool_field(payload.get(field))
            if cls == "invalid":
                return "REJECT_INPUT"
            if cls == "true":
                return gate["on_true"]
            if cls == "null":
                return gate["on_unknown"]
        elif kind == "require_all":
            res = _eval_require_all(gate, payload)
            if res is not None:
                return res
        elif kind == "pattern_require_all":
            res = _eval_pattern_require_all(gate, patterns_by_id, payload)
            if res is not None:
                return res
        elif kind == "position_size":
            return _eval_position_size(gate, payload)
        elif kind == "delegate":
            return evaluate_route(rules_spec, gate["route"], payload)
        else:
            raise AssertionError(f"Unknown gate kind: {kind}")

    if route_name == "existing_position":
        return rules_spec["defaults"]["existing_position"]
    raise AssertionError(f"Route {route_name} terminated without result")


class MnfSpecV1Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rules_spec = json.loads(RULES_PATH.read_text(encoding="utf-8"))
        cls.sources = [
            json.loads(line)
            for line in SOURCES_PATH.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        cls.source_ids = {str(item["source_id"]) for item in cls.sources}

    def test_package_boundaries_and_corpus_totals(self) -> None:
        self.assertTrue(METHODOLOGY_PATH.exists())
        self.assertFalse(self.rules_spec["outputs_are_orders"])
        self.assertEqual(len(self.sources), 6744)
        self.assertEqual(len(self.source_ids), 6744)
        self.assertTrue(all(s["review_status"] == "full_text_reviewed" for s in self.sources))
        referenced = [s for s in self.sources if s["evidence_status"] == "referenced_in_spec"]
        self.assertEqual(len(referenced), 59)

    def test_all_rule_and_pattern_source_ids_exist_in_sources_jsonl(self) -> None:
        cited: list[str] = []
        for route_gates in self.rules_spec["routes"].values():
            for gate in route_gates:
                cited.extend(gate.get("source_ids", []))
        for pat in self.rules_spec["patterns"]:
            cited.extend(pat.get("source_ids", []))
        cited.extend(self.rules_spec["research"].get("source_ids", []))
        missing = [sid for sid in cited if sid not in self.source_ids]
        self.assertEqual(missing, [])

    def test_all_57_dispatch_and_sizing_vectors(self) -> None:
        fixtures = self.rules_spec["test_vectors"]["fixtures"]
        cases = self.rules_spec["test_vectors"]["cases"]
        self.assertEqual(len(cases), 57)

        for idx, case in enumerate(cases):
            route = case["route"]
            payload = dict(fixtures[route])
            payload.update(case["patch"])
            got = evaluate_route(self.rules_spec, route, payload)
            self.assertEqual(
                got,
                case["expected"],
                msg=f"Vector #{idx} route={route} patch={case['patch']}",
            )


if __name__ == "__main__":
    unittest.main()
