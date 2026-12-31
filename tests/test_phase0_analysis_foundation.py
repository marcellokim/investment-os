"""Offline unit tests for Phase 0 analysis foundation, Telegram document bundle, backlog auto-alert, and MCP."""

from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from runtime.analysis import (
    AnalysisEnvelope,
    CALIBRATABLE_THRESHOLDS,
    HARD_VETO_THRESHOLDS,
    is_feature_promoted,
    load_calibrated_registry,
    make_unknown_envelope,
)
from runtime.core import lessons_backlog
from runtime.hermes import mnf_mcp
from runtime.ops import notify


class _Resp(BytesIO):
    status = 200


class Phase0AnalysisFoundationTests(unittest.TestCase):
    def test_analysis_envelope_invariants_and_immutability(self) -> None:
        env = AnalysisEnvelope(
            module="fundamental",
            as_of_kst="2026-12-30T17:30:00+09:00",
            data_cutoff="2026-12-29",
            verdict="HARD_VETO",
            routing_tier="BLOCK",
            hard_veto_reasons=("non_clean_audit_opinion",),
            missing_fields=(),
            rule_ids=("MNF-FND-002",),
            evidence={"audit_opinion": "한정"},
            calibrated_version="v0-uncalibrated",
        )
        self.assertFalse(env.order_authorized)
        self.assertEqual(env.to_dict()["routing_tier"], "BLOCK")

        with self.assertRaises(AttributeError):
            env.verdict = "PASS"  # type: ignore[misc]

        with self.assertRaisesRegex(ValueError, "order_authorized"):
            AnalysisEnvelope(
                module="fundamental",
                as_of_kst="2026-12-30T17:30:00+09:00",
                data_cutoff="2026-12-29",
                verdict="PASS",
                routing_tier="REPORT_ONLY",
                hard_veto_reasons=(),
                missing_fields=(),
                rule_ids=(),
                evidence={},
                calibrated_version="v0",
                order_authorized=True,
            )

        with self.assertRaisesRegex(ValueError, "BLOCK"):
            AnalysisEnvelope(
                module="fundamental",
                as_of_kst="2026-12-30T17:30:00+09:00",
                data_cutoff="2026-12-29",
                verdict="HARD_VETO",
                routing_tier="1.0R",
                hard_veto_reasons=("capital_impairment",),
                missing_fields=(),
                rule_ids=(),
                evidence={},
                calibrated_version="v0",
            )

        with self.assertRaisesRegex(ValueError, "YYYY-MM-DD"):
            make_unknown_envelope(
                "market_regime",
                as_of_kst="2026-12-30T17:30:00+09:00",
                data_cutoff="20261229",
                missing_fields=("ecos:ECOS_BASE_RATE",),
            )

        unk = make_unknown_envelope(
            "market_regime",
            as_of_kst="2026-12-30T17:30:00+09:00",
            data_cutoff="2026-12-29",
            missing_fields=("ecos:ECOS_BASE_RATE",),
            rule_ids=("MNF-MKT-001",),
        )
        self.assertEqual(unk.verdict, "UNKNOWN")
        self.assertEqual(unk.routing_tier, "REPORT_ONLY")
        self.assertFalse(unk.order_authorized)

    def test_params_and_calibrated_registry_fail_closed(self) -> None:
        self.assertIn("한정", HARD_VETO_THRESHOLDS["non_clean_audit_opinions"])
        self.assertTrue(all(v["default_authority"] == "REPORT_ONLY" for v in CALIBRATABLE_THRESHOLDS.values()))

        reg = load_calibrated_registry()
        self.assertFalse(reg["order_authorized"])
        self.assertTrue(isinstance(reg["version"], str) and len(reg["version"]) > 0)
        self.assertFalse(is_feature_promoted("technical.breakout_v1", registry=reg))

        with TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text(json.dumps({"schema_version": "1.0", "features": {"f1": {"oos_passed": True, "authority": "ranking"}}, "order_authorized": True}), encoding="utf-8")
            loaded = load_calibrated_registry(bad)
            self.assertEqual(loaded["status"], "bootstrap_report_only")
            self.assertFalse(loaded["order_authorized"])
            self.assertFalse(is_feature_promoted("f1", registry=loaded))

            good = Path(tmp) / "good.json"
            good.write_text(json.dumps({
                "schema_version": "1.0",
                "version": "v1-test",
                "features": {
                    "promoted": {"oos_passed": True, "authority": "ranking"},
                    "failed": {"oos_passed": False, "authority": "ranking"},
                    "report": {"oos_passed": True, "authority": "REPORT_ONLY"},
                },
                "order_authorized": False,
            }), encoding="utf-8")
            g = load_calibrated_registry(good)
            self.assertTrue(is_feature_promoted("promoted", registry=g))
            self.assertFalse(is_feature_promoted("failed", registry=g))
            self.assertFalse(is_feature_promoted("report", registry=g))

    def test_notify_daily_bundle_document_and_backlog_alert_dedup(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = root / ".env"
            env.write_text("TELEGRAM_BOT_TOKEN=12345:faketoken\nTELEGRAM_HOME_CHANNEL=777888\n", encoding="utf-8")
            env.chmod(0o600)
            report = root / "full_report.md"
            report.write_text("# 풀 리포트\n\n테스트 내용\n", encoding="utf-8")

            sent_urls: list[str] = []

            def _opener(req, *, timeout):
                sent_urls.append(req.full_url)
                if req.full_url.endswith("/sendDocument"):
                    self.assertIn(b"multipart/form-data", req.get_header("Content-type").encode())
                    self.assertIn(b"full_report.md", req.data)
                return _Resp(b'{"ok":true,"result":{"message_id":42,"chat":{"id":777888}}}')

            b1 = notify.send_daily_bundle(
                root,
                key="daily:2026-12-30:post_close",
                summary_text="요약 DM",
                md_report_path=report,
                caption="장마감 풀 리포트",
                env_path=env,
                opener=_opener,
            )
            self.assertEqual(b1["summary_status"], "sent")
            self.assertEqual(b1["document_status"], "sent")
            self.assertFalse(b1["order_authorized"])

            report.write_text("# 풀 리포트\n\n관측 시각 변경됨\n", encoding="utf-8")
            b2 = notify.send_daily_bundle(
                root,
                key="daily:2026-12-30:post_close",
                summary_text="요약 DM",
                md_report_path=report,
                caption="장마감 풀 리포트",
                env_path=env,
                opener=_opener,
            )
            self.assertEqual(b2["summary_status"], "duplicate_skipped")
            self.assertEqual(b2["document_status"], "duplicate_skipped")
            self.assertEqual(len(sent_urls), 2)

            ticket = {
                "backlog_id": "BL-20261230-abcd1234",
                "severity": "high",
                "target_area": "analysis",
                "title": "Fix PIT filter edge case",
                "affected_files": ["runtime/analysis/schema.py"],
                "evidence_lesson_ids": ["LSN-20261230-11112222"],
            }
            a1 = notify.send_backlog_alert(root, ticket, env_path=env, opener=_opener)
            a2 = notify.send_backlog_alert(root, ticket, env_path=env, opener=_opener)
            self.assertEqual(a1, "sent")
            self.assertEqual(a2, "duplicate_skipped")
            self.assertEqual(len(sent_urls), 3)

    def test_backlog_analysis_fields_auto_spawn_and_mcp_alert_wiring(self) -> None:
        self.assertTrue(lessons_backlog.should_auto_spawn_backlog({"kind": "pit_violation", "module": "analysis.fnd"})["spawn"])
        self.assertTrue(lessons_backlog.should_auto_spawn_backlog({"kind": "ws_stale_repeated", "repeat_count": 2})["spawn"])
        self.assertFalse(lessons_backlog.should_auto_spawn_backlog({"kind": "ws_stale_repeated", "repeat_count": 1})["spawn"])
        self.assertTrue(lessons_backlog.should_auto_spawn_backlog({"kind": "data_missing_repeated", "repeat_count": 3})["spawn"])

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            backlog_dir = root / "backlog"
            notify_dir = root / "notify"
            notify_dir.mkdir()
            env = notify_dir / ".env"
            env.write_text("TELEGRAM_BOT_TOKEN=12345:faketoken\nTELEGRAM_HOME_CHANNEL=777888\n", encoding="utf-8")
            env.chmod(0o600)

            lsn = lessons_backlog.record_lesson(backlog_dir, {
                "root_cause_tag": "D",
                "traceability": {"day": "2026-12-30"},
                "applicability": "When OpenDART filing rcept_dt exceeds analysis cutoff date",
                "summary": "Block post-cutoff filing leakage in PIT queries",
                "disposition": "spawn_dev_backlog",
            })

            with self.assertRaisesRegex(ValueError, "safe relative path"):
                lessons_backlog.propose_backlog_item(backlog_dir, {
                    "title": "Bad path ticket",
                    "problem_statement": "Attempt traversal in affected_files field",
                    "evidence_lesson_ids": [lsn["lesson_id"]],
                    "target_area": "analysis",
                    "acceptance_criteria": ["rejected"],
                    "affected_files": ["../secrets.env"],
                })

            captured: list[dict] = []

            def _opener(req, *, timeout):
                captured.append(json.loads(req.data))
                return _Resp(b'{"ok":true,"result":{"message_id":99,"chat":{"id":777888}}}')

            item = mnf_mcp.propose_backlog_tool(
                {
                    "title": "Add strict PIT boundary check",
                    "problem_statement": "Verify rcept_dt <= cutoff across all fundamental loaders",
                    "evidence_lesson_ids": [lsn["lesson_id"]],
                    "target_area": "analysis",
                    "severity": "high",
                    "affected_files": ["runtime/analysis/params.py"],
                    "proposed_patch_spec": "Assert rcept_dt <= data_cutoff before scoring.",
                    "reproduction_ref": "tests/test_phase1_pit_and_minute.py",
                    "acceptance_criteria": ["future filing excluded"],
                },
                backlog_root=backlog_dir,
                notify_store=notify_dir,
                notify_env_path=env,
                opener=_opener,
            )
            self.assertEqual(item["target_area"], "analysis")
            self.assertEqual(item["severity"], "high")
            self.assertEqual(item["alert_status"], "sent")
            self.assertFalse(item["order_authorized"])
            self.assertEqual(len(captured), 1)
            self.assertIn("[개발백로그]", captured[0]["text"])

        reg = mnf_mcp.calibrated_analysis_registry_tool()
        self.assertEqual(reg["status"], "ok")
        self.assertFalse(reg["order_authorized"])


if __name__ == "__main__":
    unittest.main()
