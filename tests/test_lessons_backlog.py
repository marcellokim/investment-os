"""Offline tests for Stage-4 Lessons Ledger, Hermes->agy backlog queue, and MCP wrappers."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from runtime.hermes import mnf_mcp
from runtime.core import lessons_backlog


class LessonsBacklogTests(unittest.TestCase):
    def test_four_filters_and_noise_rejection(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "backlog"
            # Bad tag
            with self.assertRaisesRegex(ValueError, "root_cause_tag"):
                lessons_backlog.record_lesson(root, {
                    "root_cause_tag": "Z",
                    "traceability": {"day": "2026-12-28"},
                    "applicability": "When spread exceeds 30 bps",
                    "summary": "Skip wide spread breakouts",
                    "disposition": "keep_as_note",
                })
            # Missing traceability
            with self.assertRaisesRegex(ValueError, "traceability"):
                lessons_backlog.record_lesson(root, {
                    "root_cause_tag": "E",
                    "traceability": {},
                    "applicability": "When spread exceeds 30 bps",
                    "summary": "Skip wide spread breakouts",
                    "disposition": "keep_as_note",
                })
            # Noise-only summary/applicability
            with self.assertRaisesRegex(ValueError, "applicability"):
                lessons_backlog.record_lesson(root, {
                    "root_cause_tag": "M",
                    "traceability": {"day": "2026-12-28"},
                    "applicability": "운",
                    "summary": "운이 나빴음",
                    "disposition": "keep_as_note",
                })
            # Bad disposition
            with self.assertRaisesRegex(ValueError, "disposition"):
                lessons_backlog.record_lesson(root, {
                    "root_cause_tag": "D",
                    "traceability": {"run_id": "r-1"},
                    "applicability": "When investor flow arrives late after 18:00 KST",
                    "summary": "Do not use same-day flow intraday",
                    "disposition": "auto_patch_code",
                })

            rec = lessons_backlog.record_lesson(root, {
                "root_cause_tag": "D",
                "traceability": {"day": "2026-12-28", "scenario_id": "s-01"},
                "applicability": "When investor flow arrives after 18:00 KST close",
                "summary": "Mark intraday investor flow unavailable until post-close",
                "disposition": "spawn_dev_backlog",
            }, recorded_at="2026-12-28T20:00:00+09:00")
            self.assertTrue(rec["lesson_id"].startswith("LSN-20261228-"))
            self.assertFalse(rec["order_authorized"])
            self.assertEqual(len(lessons_backlog.load_lessons(root)), 1)

    def test_backlog_proposal_and_lifecycle_transitions(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "backlog"
            # Cannot propose without existing lesson ID
            with self.assertRaisesRegex(ValueError, "unknown evidence_lesson_ids"):
                lessons_backlog.propose_backlog_item(root, {
                    "title": "Add VI guard check",
                    "problem_statement": "Quote endpoint did not flag VI state explicitly",
                    "evidence_lesson_ids": ["LSN-20261228-deadbeef"],
                    "target_area": "ops",
                    "acceptance_criteria": ["vi_active returned on quote"],
                })

            lesson = mnf_mcp.record_lesson_tool({
                "root_cause_tag": "E",
                "traceability": {"day": "2026-12-28", "decision_id": "d-10"},
                "applicability": "Whenever KRX volatility interruption triggers intraday",
                "summary": "Block new entries during active VI window",
                "disposition": "spawn_dev_backlog",
            }, backlog_root=root)
            self.assertFalse(lesson["order_authorized"])

            item = mnf_mcp.propose_backlog_tool({
                "title": "Surface vi_active in quote",
                "problem_statement": "Quote response must flag active VI for fail-closed gating",
                "evidence_lesson_ids": [lesson["lesson_id"]],
                "target_area": "ops",
                "acceptance_criteria": ["quote includes vi_active bool", "forced_exclusions includes vi_active"],
            }, backlog_root=root)
            self.assertEqual(item["status"], "proposed")
            self.assertFalse(item["code_edit_authorized"])
            self.assertFalse(item["order_authorized"])

            # Cannot skip accepted -> implemented
            with self.assertRaisesRegex(ValueError, "invalid transition"):
                lessons_backlog.transition_backlog_item(
                    root, item["backlog_id"], "implemented", implemented_commit="3b5eb31"
                )

            acc = lessons_backlog.transition_backlog_item(
                root, item["backlog_id"], "accepted", actor="cio", reason="approved for M3"
            )
            self.assertEqual(acc["status"], "accepted")

            # Implemented requires commit SHA
            with self.assertRaisesRegex(ValueError, "commit SHA"):
                lessons_backlog.transition_backlog_item(root, item["backlog_id"], "implemented")

            done = lessons_backlog.transition_backlog_item(
                root, item["backlog_id"], "implemented", actor="agy",
                reason="landed in M3", implemented_commit="abcdef1234",
            )
            self.assertEqual(done["status"], "implemented")
            self.assertEqual(done["implemented_commit"], "abcdef1234")
            self.assertEqual(len(done["history"]), 3)

            listed = mnf_mcp.list_backlog_tool(status="implemented", backlog_root=root)
            self.assertEqual(listed["counts"]["implemented"], 1)
            self.assertEqual(len(listed["items"]), 1)
            self.assertFalse(listed["order_authorized"])

    def test_mcp_event_gap_and_compile_ir_wrappers(self) -> None:
        gap = mnf_mcp.event_gap_options_tool(
            {
                "symbol": "005930",
                "quantity": 10,
                "current_price_krw": 70000,
                "avg_entry_krw": 68000,
                "initial_r_per_share_krw": 2000,
            },
            {"event_type": "earnings", "expected_adverse_gap_pct": "12.0"},
            10_000_000,
        )
        self.assertEqual(len(gap["options"]), 2)
        self.assertIsNone(gap["auto_action"])
        self.assertFalse(gap["order_authorized"])

        bad_gap = mnf_mcp.event_gap_options_tool({}, {}, -1)
        self.assertEqual(bad_gap["status"], "invalid_request")
        self.assertFalse(bad_gap["order_authorized"])

        compiled = mnf_mcp.compile_scenario_ir_tool({
            "schema_version": "1.0",
            "scenario_id": "mcp-ir-test",
            "hypothesis": "test breakout IR compile",
            "invalidation_clause": "close below 20dma",
            "expires_at": "2027-01-30T15:30:00+09:00",
        })
        self.assertEqual(compiled["status"], "ok")
        self.assertEqual(len(compiled["ir_sha256"]), 64)
        self.assertIn("quant_config", compiled)
        self.assertFalse(compiled["order_authorized"])


if __name__ == "__main__":
    unittest.main()
