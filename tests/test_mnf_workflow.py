import json
import unittest
from copy import deepcopy


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        from runtime.core import mnf_workflow

        self.workflow = mnf_workflow
        self.fixture = json.loads(mnf_workflow.DEFAULT_FIXTURE.read_text(encoding="utf-8"))

    def event(self, event_id):
        return next(event for event in self.fixture["events"] if event["id"] == event_id)

    def replay(self, at=None, **options):
        return self.workflow.replay(self.fixture, at, **options)

    def test_normal_six_stage_trace_partial_exit_and_frozen_plan(self):
        original = deepcopy(self.fixture)
        result = self.replay()
        self.assertEqual(self.fixture, original)
        self.assertEqual(result["kind"], "synthetic-no-order")
        self.assertFalse(result["order_authorized"])
        self.assertEqual(result["scenario_id"], "S-20300103-EXAMPLE-v1")
        self.assertEqual(result["revision"], 1)
        stages = result["stages"]
        self.assertEqual(list(stages), [f"MNF-{n:02}" for n in range(1, 7)])
        self.assertEqual([stage["status"] for stage in stages.values()], [
            "allowed", "selected", "eligible_observation", "exit_condition", "reconciled", "recorded",
        ])
        self.assertEqual(stages["MNF-02"]["selected"], "EXAMPLE")
        self.assertEqual(stages["MNF-02"]["candidates"]["EXCLUDE"]["reason"], "forced_exclusion")
        self.assertEqual(stages["MNF-02"]["alternatives"], ["ALTERNATE"])
        self.assertEqual(stages["MNF-03"]["planned_risk"], "2250")
        self.assertEqual(stages["MNF-04"]["history"], [
            {"event_id": "hold-maintain", "status": "maintain"},
            {"event_id": "hold-exit", "status": "exit_condition"},
        ])
        self.assertEqual(stages["MNF-05"]["reconciliation"], dict(
            held=700, active=0, filled=300, canceled=200, fully_filled=False,
        ))
        self.assertEqual(stages["MNF-05"]["observed_price"], "98")
        self.assertIsNone(stages["MNF-05"]["actual_fill_price"])
        self.assertEqual(stages["MNF-06"]["decision"]["choice"], "keep")
        self.assertIsNone(stages["MNF-06"]["metrics"]["false_alarms"])
        self.assertEqual(stages["MNF-06"]["metrics"]["minutes"], 5)
        self.assertIsNone(stages["MNF-06"]["pnl"])
        for stage in stages.values():
            self.assertTrue(stage["event_ids"])
            self.assertEqual(stage["revision"], result["revision"])
            self.assertTrue(set(stage["event_ids"]) <= result["audit"].keys())
        result["stages"]["MNF-03"]["frozen_plan"]["cap"] = "999"
        self.assertEqual(self.replay()["stages"]["MNF-03"]["frozen_plan"]["cap"], "101")

    def add_event(self, event_id, kind, event_at, data, **provenance):
        self.fixture["events"].append(dict(id=event_id, kind=kind, event_at=event_at, data=data, **provenance))

    def test_downgrade_before_next_slot_blocks_entry(self):
        self.add_event("permit-2", "permit", "2030-01-04T08:00:00+09:00", dict(
            self.event("permit-1")["data"], permit_revision=2, grade="D", new_risk="denied",
        ))
        stages = self.replay()["stages"]
        self.assertEqual(stages["MNF-01"]["status"], "denied")
        self.assertEqual(stages["MNF-03"]["status"], "new_risk_blocked")
        self.assertEqual(stages["MNF-04"]["status"], "not_due")

    def test_gap_below_protection_cannot_start_holding(self):
        self.event("first-price")["data"]["price"] = "98"
        stages = self.replay()["stages"]
        self.assertEqual(stages["MNF-03"]["status"], "price_at_or_below_protection")
        self.assertEqual(stages["MNF-04"]["status"], "not_due")

    def test_selective_market_permission_only_passes_named_groups(self):
        self.event("market")["data"]["regime"] = "fixture-narrow-leadership"
        self.event("permit-1")["data"].update(grade="B", eligible_groups=["group-a"])
        self.event("candidate-example")["data"]["groups"] = ["group-a"]
        self.event("candidate-alternate")["data"]["groups"] = ["group-b"]
        stages = self.replay()["stages"]
        self.assertEqual(stages["MNF-01"]["regime"], "fixture-narrow-leadership")
        self.assertEqual(stages["MNF-01"]["grade"], "B")
        self.assertEqual(stages["MNF-02"]["selected"], "EXAMPLE")
        self.assertEqual(stages["MNF-02"]["candidates"]["ALTERNATE"]["reason"], "outside_market_scope")
        self.event("candidate-example")["data"]["groups"] = ["group-b"]
        stages = self.replay()["stages"]
        self.assertEqual(stages["MNF-02"]["status"], "candidate_blocked")
        self.assertEqual(stages["MNF-03"]["status"], "candidate_blocked")

    def test_selective_permission_without_groups_blocks_new_risk(self):
        self.event("permit-1")["data"]["grade"] = "B"
        stages = self.replay()["stages"]
        self.assertEqual(stages["MNF-01"]["status"], "information_missing")
        self.assertIsNone(stages["MNF-02"]["selected"])
        self.assertEqual(stages["MNF-03"]["current_gate"]["status"], "new_risk_blocked")

    def test_new_market_snapshot_requires_reconfirmation(self):
        self.add_event("market-update", "market", "2030-01-04T08:00:00+09:00",
                       dict(self.event("market")["data"]))
        stages = self.replay()["stages"]
        self.assertEqual(stages["MNF-01"]["status"], "manual_required")
        self.assertIsNone(stages["MNF-02"]["selected"])

    def test_legacy_market_permission_is_still_supported(self):
        self.event("permit-1")["data"].pop("grade")
        self.event("market")["data"].pop("regime")
        stages = self.replay()["stages"]
        self.assertEqual(stages["MNF-01"]["status"], "allowed")
        self.assertEqual(stages["MNF-02"]["selected"], "EXAMPLE")

    def test_downgrade_after_entry_does_not_liquidate_the_existing_position(self):
        self.add_event("permit-2", "permit", "2030-01-04T10:30:00+09:00", dict(
            self.event("permit-1")["data"], permit_revision=2, grade="D", new_risk="denied",
        ))
        stages = self.replay("2030-01-04T11:00:00+09:00")["stages"]
        self.assertEqual(stages["MNF-01"]["hold_policy"], "follow_frozen_plan")
        self.assertEqual(stages["MNF-03"]["status"], "eligible_observation")
        self.assertEqual(stages["MNF-03"]["current_gate"]["status"], "new_risk_blocked")
        self.assertIn("permit-2", stages["MNF-03"]["current_gate"]["event_ids"])
        self.assertEqual(stages["MNF-04"]["status"], "maintain")
        self.assertEqual(stages["MNF-05"]["status"], "not_due")

    def test_revoke_blocks_first_observation_without_rewriting_the_plan(self):
        before = self.replay()["stages"]["MNF-03"]["plan_hash"]
        self.add_event("revoke-1", "revoke", "2030-01-04T08:30:00+09:00", {
            "plan_id": "plan-1", "decided_by": "fixture-cio", "evidence_id": "plan-1",
        })
        stages = self.replay()["stages"]
        self.assertEqual(stages["MNF-01"]["status"], "allowed")
        self.assertEqual(stages["MNF-03"]["status"], "revoked")
        self.assertEqual(stages["MNF-03"]["plan_hash"], before)
        self.assertIn("revoke-1", stages["MNF-03"]["event_ids"])
        self.assertEqual(stages["MNF-04"]["status"], "not_due")

    def test_cannot_replace_frozen_plan_in_one_revision(self):
        self.add_event("plan-replacement", "plan", "2030-01-04T11:00:00+09:00",
                       dict(self.event("plan-1")["data"], target="106"))
        with self.assertRaisesRegex(ValueError, "frozen plan"):
            self.replay()

    def test_equal_slot_conflicting_prices_do_not_select_favorable_observation(self):
        self.add_event("second-price", "entry_price", self.event("first-price")["event_at"],
                       {"asset": "EXAMPLE", "price": "99"})
        self.assertEqual(self.replay()["stages"]["MNF-03"]["status"], "conflicting_observations")

    def test_explicit_no_candidate_is_no_trade_including_review(self):
        self.event("selection-1")["data"]["asset"] = None
        stages = self.replay()["stages"]
        self.assertEqual(stages["MNF-02"]["status"], "no_trade")
        self.assertEqual(stages["MNF-03"]["status"], "no_trade")
        self.assertEqual(stages["MNF-05"]["status"], "not_due")
        self.assertEqual(stages["MNF-06"]["outcome"], "no_trade")
        self.assertIsNone(stages["MNF-06"]["decision"])

    def test_missing_or_nonfinal_market_does_not_become_no_signal(self):
        for bad in ({"quality": "gap"}, {"finality": "provisional"}):
            with self.subTest(bad=bad):
                self.event("market").update(finality="final", quality="ok", **{})
                self.event("market").update(bad)
                stages = self.replay()["stages"]
                self.assertEqual(stages["MNF-01"]["status"], next(iter(bad.values())))
                self.assertEqual(stages["MNF-03"]["status"], "new_risk_blocked")

    def test_no_trade_review_must_reference_the_no_candidate_decision(self):
        self.event("selection-1")["data"]["asset"] = None
        self.event("review-1")["data"]["evidence_id"] = "selection-1"
        stage = self.replay()["stages"]["MNF-06"]
        self.assertEqual(stage["status"], "recorded")
        self.assertEqual(stage["outcome"], "no_trade")
        self.assertEqual(stage["decision"]["evidence_id"], "selection-1")
        self.assertIsNone(stage["pnl"])

    def test_risk_collision_requires_human_priority_bound_to_evidence(self):
        self.add_event("collision", "risk_conflict", "2030-01-04T08:00:00+09:00", {
            "plan_id": "plan-1", "competing_exposure": "90000",
        })
        self.assertEqual(self.replay()["stages"]["MNF-03"]["status"], "manual_required")
        self.add_event("priority", "risk_decision", "2030-01-04T08:15:00+09:00", {
            "plan_id": "plan-1", "choice": "observe_plan", "decided_by": "fixture-cio",
            "evidence_id": "collision", "expires_at": "2030-01-04T09:15:00+09:00",
        })
        self.assertEqual(self.replay()["stages"]["MNF-03"]["status"], "eligible_observation")
        self.event("priority")["data"]["choice"] = "defer_plan"
        self.assertEqual(self.replay()["stages"]["MNF-03"]["status"], "risk_conflict_blocked")

    def test_target_and_protection_collision_requires_frozen_priority(self):
        self.event("hold-exit")["data"]["high"] = "107"
        exit_ = self.replay()["stages"]["MNF-05"]
        self.assertEqual(exit_["reason"], "protection")
        self.assertEqual(exit_["observed_price"], "98")
        self.event("plan-1")["data"].pop("exit_priority")
        stages = self.replay()["stages"]
        self.assertEqual(stages["MNF-04"]["status"], "manual_required")
        self.assertIsNone(stages["MNF-05"]["reconciliation"])

    def test_review_blind_mode_omits_outcome_events(self):
        result = self.replay(blind=True)
        self.assertFalse({"hold-exit", "cancel-confirmed", "review-1"} & result["audit"].keys())
        self.assertEqual(result["stages"]["MNF-05"]["status"], "outcome_hidden")
        self.assertEqual(result["stages"]["MNF-06"]["status"], "outcome_blind")
        self.assertIsNone(result["stages"]["MNF-06"]["decision"])

    def test_restart_rebuilds_from_duplicates_and_shuffled_input(self):
        baseline = self.replay()
        self.fixture = json.loads(json.dumps(self.fixture))
        self.fixture["events"] += [deepcopy(self.event("cancel-confirmed")), deepcopy(self.event("entry-check"))]
        self.fixture["events"].reverse()
        self.assertEqual(self.replay(), baseline)
        self.event("cancel-confirmed")["data"]["filled"] = 301
        with self.assertRaisesRegex(ValueError, "conflicting event id"):
            self.replay()

    def test_future_availability_stays_out_of_stage_evidence_and_identity(self):
        at = "2030-01-03T15:30:00+09:00"
        baseline = self.replay(at)
        self.assertNotIn("final-close", baseline["audit"])
        self.assertNotIn("fixture-position", baseline["audit"])
        self.assertEqual(baseline["stages"]["MNF-03"]["status"], "awaiting_final_close")
        # Even a future conflicting revision of an already-seen ID cannot change this view.
        future = dict(deepcopy(self.event("market")), available_at="2030-01-04T08:00:00+09:00")
        future["data"]["index"] = "1000"
        self.fixture["events"].append(future)
        self.assertEqual(self.replay(at), baseline)


if __name__ == "__main__":
    unittest.main()
