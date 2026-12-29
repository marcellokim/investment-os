"""Verification suite for MNF v1.0.0 spec & production `runtime.core.mnf_gate_engine`."""

from __future__ import annotations

import json
import pathlib
import unittest

from runtime.core.mnf_gate_engine import evaluate_route, evaluate_route_detailed, load_canonical_rules

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SPEC_DIR = REPO_ROOT / "lab/study/investor-methods/mnf-spec-v1"
SOURCES_PATH = SPEC_DIR / "MNF_sources.jsonl"
METHODOLOGY_PATH = SPEC_DIR / "MNF_methodology.md"


class MnfSpecV1Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rules_spec = load_canonical_rules()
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

    def test_all_57_dispatch_and_sizing_vectors_via_production_engine(self) -> None:
        fixtures = self.rules_spec["test_vectors"]["fixtures"]
        cases = self.rules_spec["test_vectors"]["cases"]
        self.assertEqual(len(cases), 57)

        for idx, case in enumerate(cases):
            route = case["route"]
            payload = dict(fixtures[route])
            payload.update(case["patch"])
            got = evaluate_route(self.rules_spec, route, payload, mode="canonical_v1")
            self.assertEqual(
                got,
                case["expected"],
                msg=f"Vector #{idx} route={route} patch={case['patch']}",
            )

    def test_innovative_v2_exploratory_routing_vs_physical_missing_block(self) -> None:
        base = dict(self.rules_spec["test_vectors"]["fixtures"]["new_risk"])
        # Base fixture has unit_risk = 50000 - 48500 + 25 + 75 = 1600, risk_budget = 160000 -> 100 qty, capped by liquidity=90.
        normal = evaluate_route_detailed(self.rules_spec, "new_risk", base, mode="innovative_v2")
        self.assertEqual(normal["decision"], "REVIEW_NEW_RISK")
        self.assertEqual(normal["quantity"], 90)
        self.assertFalse(normal["exploratory"])
        self.assertFalse(normal["order_authorized"])

        # Qualitative ambiguity declared -> 0.25R sizing (160000 * 0.25 = 40000 // 1600 = 25).
        qual = dict(base)
        qual["market_ok"] = None
        qual["qualitative_unknown_fields"] = ["market_ok"]
        exp_res = evaluate_route_detailed(self.rules_spec, "new_risk", qual, mode="innovative_v2")
        self.assertEqual(exp_res["decision"], "REVIEW_EXPLORATORY_RISK")
        self.assertEqual(exp_res["quantity"], 25)
        self.assertTrue(exp_res["exploratory"])
        self.assertFalse(exp_res["order_authorized"])

        # Canonical v1 MUST still block it as UNKNOWN.
        self.assertEqual(evaluate_route(self.rules_spec, "new_risk", qual, mode="canonical_v1"), "UNKNOWN")

        # Physical missing (`fresh=False`) MUST hard-block even in innovative_v2!
        stale = dict(qual)
        stale["fresh"] = False
        stale_res = evaluate_route_detailed(self.rules_spec, "new_risk", stale, mode="innovative_v2")
        self.assertEqual(stale_res["decision"], "UNKNOWN")
        self.assertIsNone(stale_res["quantity"])

        # Undeclared null field MUST hard-block even in innovative_v2!
        undeclared = dict(base)
        undeclared["liquidity_ok"] = None
        undeclared["qualitative_unknown_fields"] = ["market_ok"]
        self.assertEqual(evaluate_route(self.rules_spec, "new_risk", undeclared, mode="innovative_v2"), "UNKNOWN")

        # Volatility target cap acts as min() upper bound.
        vt = dict(base)
        vt["vol_target_cap_qty"] = 18
        vt_res = evaluate_route_detailed(self.rules_spec, "new_risk", vt, mode="innovative_v2")
        self.assertEqual(vt_res["quantity"], 18)


if __name__ == "__main__":
    unittest.main()
