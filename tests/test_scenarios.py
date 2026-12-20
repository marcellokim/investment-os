import copy
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from research.scenarios import fixtures, journal, rehearsal, runs
from research.scenarios.data import cutoff, digest, load_dataset, packet, publish, status
from research.scenarios.fills import protection
from research.scenarios.model import materialize, split_indices
from research.scenarios.providers import fdr_daily, normalize_krx
from research.scenarios.rules import FeatureView, MissingInput, batch, scenario, yaml_file

EXAMPLES = Path(__file__).resolve().parents[1] / "research/scenarios/examples"


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_append_correction_failure_and_delisted_history(self):
        snapshots = fixtures.snapshots()
        a, b = list(snapshots)[:2]
        first = publish(self.root, {a: snapshots[a]}, coverage=fixtures.EXAMPLE_COVERAGE)
        self.assertEqual(first, publish(self.root, {a: snapshots[a]}, coverage=fixtures.EXAMPLE_COVERAGE))
        snapshot = copy.deepcopy(snapshots[b])
        code = "000270"
        for source in ("krx", "fdr", "pykrx"):
            item = snapshot[source]
            del item["rows"][code]
            snapshot[source] = packet(item["rows"], item["retrieved_at"], available=item["available_at"])
        second = publish(self.root, {b: snapshot}, coverage=fixtures.EXAMPLE_COVERAGE)
        self.assertNotEqual(first, second)
        _, records = load_dataset(self.root, second)
        self.assertIn(code, records[a]["krx"]["rows"])
        self.assertNotIn(code, records[b]["krx"]["rows"])
        with self.assertRaisesRegex(ValueError, "explicit correction"):
            publish(self.root, {b: snapshots[b]}, coverage=fixtures.EXAMPLE_COVERAGE)
        self.assertEqual(status(self.root)["last_valid"], second)
        self.assertIn("explicit correction", status(self.root)["last_failure"]["reason"])
        third = publish(self.root, {b: snapshots[b]}, coverage=fixtures.EXAMPLE_COVERAGE, correction=True)
        self.assertNotEqual(third, second)
        self.assertNotIn(code, load_dataset(self.root, second)[1][b]["krx"]["rows"])

    def test_cutoffs_and_purged_labels(self):
        snapshots = fixtures.snapshots()
        config = batch(yaml_file(EXAMPLES / "batch.yaml")[0])
        view = FeatureView(snapshots, config)
        plan = scenario(yaml_file(EXAMPLES / "trend-v1.yaml")[0])
        i = view.days.index("2025-03-10")
        self.assertTrue(view.candidates(plan, i, view.at(plan, i)))
        with self.assertRaisesRegex(MissingInput, "unavailable"):
            view.candidates(plan, i, cutoff(view.days[i], "20:00"))
        flow = snapshots[view.days[i]]["pykrx"]
        snapshots[view.days[i]]["pykrx"] = packet(flow["rows"], "2025-03-11T09:10:00+09:00",
                                                available="2025-03-11T09:10:00+09:00")
        with self.assertRaisesRegex(MissingInput, "unavailable"):
            view.feature({"op": "foreign_net"}, i, "005930", view.at(plan, i))
        self.assertEqual(split_indices(view.days, (view.days[3], view.days[11]), 12, 5), [3, 4, 5, 6])

    @unittest.skipUnless(find_spec("qlib"), "Qlib optional in the baseline regression environment")
    def test_qlib_roundtrip_changes_only_for_new_dataset(self):
        snapshots = fixtures.snapshots()
        a, b = list(snapshots)[:2]
        snapshots = {a: snapshots[a], b: snapshots[b]}
        old_id = publish(self.root, snapshots, coverage=fixtures.EXAMPLE_COVERAGE)
        old_path, old_values = materialize(self.root, old_id, snapshots)
        revised = copy.deepcopy(snapshots[b])
        item = revised["fdr"]
        bar = item["rows"]["000270"]
        item["rows"]["000270"] = {**bar, "close": bar["close"] + 2}
        revised["fdr"] = packet(item["rows"], item["retrieved_at"], available=item["available_at"])
        new_id = publish(self.root, {b: revised}, coverage=fixtures.EXAMPLE_COVERAGE, correction=True)
        _, new_snapshots = load_dataset(self.root, new_id)
        new_path, new_values = materialize(self.root, new_id, new_snapshots)
        self.assertNotEqual(old_path, new_path)
        self.assertEqual(new_values[(b, "000270")]["close"] - old_values[(b, "000270")]["close"], 2)
        self.assertEqual(old_values[(a, "000270")], new_values[(a, "000270")])

    @unittest.skipUnless(find_spec("qlib") and find_spec("lightgbm"), "Qlib/LightGBM optional in baseline venv")
    def test_qlib_lgbm_ranker_purged_fit_and_compare(self):
        identity = publish(self.root, fixtures.snapshots(), coverage=fixtures.EXAMPLE_COVERAGE)

        def fast_runner(workspace):
            from research.scenarios.data import read
            plan = read(workspace / "input.json")
            return {"fills": [], "equity": [[d, plan["initial_cash"]] for d in plan["days"]]}

        report = runs.compare(
            self.root,
            identity,
            EXAMPLES / "batch.yaml",
            [EXAMPLES / "trend-v1.yaml", EXAMPLES / "ridge-v1.yaml", EXAMPLES / "lgbm-ranker-v1.yaml"],
            runner=fast_runner,
        )
        self.assertEqual([r["status"] for r in report["results"]], ["ok", "ok", "ok"])
        lgbm_summary = report["results"][2]
        self.assertEqual(lgbm_summary["scenario_id"], "lgbm_ranker")
        self.assertEqual(lgbm_summary["rank_ic"]["status"], "evaluated")
        detail = runs.lookup(self.root, lgbm_summary["run_id"])
        self.assertEqual(detail["model"]["estimator"], "lgbm_ranker")
        self.assertGreater(detail["model"]["train_purged_dates"], 0)
        self.assertGreater(len(detail["model"]["feature_importances"]), 0)
        self.assertEqual(detail["live_orders"], 0)

    def test_provider_rows_preserve_missing_and_no_trade(self):
        sample = {"BAS_DD": "20250310", "ISU_CD": "005930", "MKT_NM": "KOSPI",
                  "TDD_OPNPRC": "100", "TDD_HGPRC": "108", "TDD_LWPRC": "99", "TDD_CLSPRC": "106",
                  "ACC_TRDVOL": "1000"}
        self.assertEqual(normalize_krx("KOSPI", "2025-03-10", [sample])["005930"]["bar"]["open"], 100)
        for raw, expected in (("0", "no_trade"), ("-", "missing")):
            row = normalize_krx("KOSPI", "2025-03-10", [{**sample, "ACC_TRDVOL": raw}])["005930"]
            self.assertEqual((row["state"], row["bar"]), (expected, None))

    def test_fdr_archive_maps_dated_isin_and_preserves_raw_rows(self):
        bar = {"Open": "100", "High": "108", "Low": "99", "Close": "106", "Volume": "1000"}
        rows = [
            {**bar, "Code": "005930", "ISU_CD": "KR7005930003", "MarketId": "STK"},
            {**bar, "Code": "00AB10", "ISU_CD": "KR700AB10007", "MarketId": "KSQ"},
        ]
        rev = "a" * 40
        with patch("research.scenarios.providers._archive", return_value=("https://example.test", b"original", rows)) as read:
            _, raw, instruments = fdr_daily("2025-03-10", rev)
            self.assertEqual(raw, b"original")
            self.assertEqual(instruments["00AB10"], ("KR700AB10007", "KOSDAQ",
                                                      {"open": 100, "high": 108, "low": 99, "close": 106, "volume": 1000}))
            read.assert_called_once_with(rev, "listing/krx/2025-03-10.csv")

    def test_batch_isolates_failure_and_reuses_same_result(self):
        identity = publish(self.root, fixtures.snapshots(), coverage=fixtures.EXAMPLE_COVERAGE)
        bad = self.root / "bad.yaml"
        bad.write_text("id: bad\nid: duplicate\n")
        paths = [EXAMPLES / "trend-v1.yaml", bad, EXAMPLES / "reversion-v1.yaml"]

        def runner(workspace):
            from research.scenarios.data import read
            plan = read(workspace / "input.json")
            return {"fills": [], "equity": [[d, plan["initial_cash"]] for d in plan["days"]]}

        report = runs.compare(self.root, identity, EXAMPLES / "batch.yaml", paths, runner=runner)
        self.assertEqual([r["status"] for r in report["results"]], ["ok", "failed", "ok"])
        self.assertEqual(runs.lookup(self.root, report["batch_id"]), report)
        same = runs.compare(self.root, identity, EXAMPLES / "batch.yaml", paths, runner=self.fail)
        self.assertEqual(same, report)
        revised = self.root / "trend-v2.yaml"
        revised.write_text(paths[0].read_text().replace("version: 1", "version: 2").replace("max_sessions: 5", "max_sessions: 4"))
        revised_report = runs.compare(self.root, identity, EXAMPLES / "batch.yaml", [revised], runner=runner)
        self.assertEqual(revised_report["results"][0]["status"], "ok")
        self.assertNotEqual(report["results"][0]["run_id"], revised_report["results"][0]["run_id"])

    def test_fake_broker_resumes_partial_exit_without_duplicate(self):
        fixture = fixtures.worker()
        first = rehearsal.run(self.root, fixture, stop_after=4)
        self.assertEqual(first["ledger"]["positions"], {"005930": 6})
        self.assertEqual(list(first["ledger"]["pending"].values()), [6])
        self.assertEqual(first["audit"][2]["new_risk"], "manual_required")
        self.assertEqual(first["audit"][3]["new_risk"], "blocked_by_gate")
        self.assertEqual(first["audit"][3]["orders"][0][1], "timeout_pending_reconciliation")
        final = rehearsal.run(self.root, fixture)
        self.assertEqual(final["ledger"]["positions"], {"005930": 0})
        self.assertEqual(final["ledger"]["pending"], {})
        self.assertEqual(len(final["ledger"]["orders"]), 1)
        self.assertEqual(rehearsal.run(self.root, fixture), final)

    def test_fake_broker_crash_after_accept_and_sqlite_restore(self):
        fixture = fixtures.worker()
        first = rehearsal.run(self.root, fixture, stop_after=3)
        submit = rehearsal.FakeBroker.submit

        def crash(broker, intent, *, fill, timeout):
            submit(broker, intent, fill=fill, timeout=None)
            raise InterruptedError("process stopped after the broker wrote the receipt")

        with patch.object(rehearsal.FakeBroker, "submit", crash), self.assertRaises(InterruptedError):
            rehearsal.run(self.root, fixture, stop_after=4)
        restored = self.root / "restored"
        rehearsal.backup(self.root, first["rehearsal_id"], restored)
        with patch.object(rehearsal.FakeBroker, "submit", side_effect=AssertionError("duplicate submit")):
            final = rehearsal.run(restored, fixture)
        self.assertEqual(final["ledger"]["positions"], {"005930": 0})
        order, = final["ledger"]["orders"].values()
        self.assertEqual(order["filled"], 10)
        self.assertTrue(order["broker_ref"].startswith("fake-"))
        self.assertEqual(len(final["intents"]), 1)
        self.assertEqual(final, rehearsal.run(self.root, fixture))

    def test_fake_broker_locks_unknown_submit_and_reconciles_cancellation_race(self):
        fixture = fixtures.worker()
        candidate = fixture["plans"][1]
        candidate.update(limit_price=102, expires_at="2025-03-11T15:30:00+09:00")
        approval = digest(candidate)
        fixture["approvals"] = {approval: rehearsal.entry_approval(candidate)}
        enter = {"at": "2025-03-11T10:00:00+09:00", "phase": "intraday", "market_permission": "allowed",
                 "entry_trigger": True, "human_decision": approval, "entry_price": 100, "fills": {"000660": 4}}
        again = {**enter, "at": "2025-03-11T10:01:00+09:00"}
        fixture["events"] = [fixture["events"][0], {**enter, "timeout": "before_accept"}, again]
        unknown = rehearsal.run(self.root, fixture)
        key, = unknown["intents"]
        self.assertEqual(unknown["audit"][-1]["unconfirmed_intents"], [key])
        self.assertEqual(unknown["audit"][-1]["new_risk"], "reconciliation_required")
        self.assertEqual(unknown["ledger"]["orders"], {})

        revoke = {**again, "revoke": [approval], "updates": {key: {"filled": 6, "canceled": 0}}}
        fixture["events"][1:] = [enter, revoke, {**again, "at": "2025-03-11T10:02:00+09:00"}]
        reconcile = rehearsal.FakeBroker.reconcile

        def crash(broker, changes, **kwargs):
            receipt = reconcile(broker, changes, **kwargs)
            if key in changes and changes[key] == {"canceled": 4}:
                raise InterruptedError("process stopped after cancel")
            return receipt

        with patch.object(rehearsal.FakeBroker, "reconcile", crash), self.assertRaises(InterruptedError):
            rehearsal.run(self.root, fixture)
        final = rehearsal.run(self.root, fixture)
        self.assertEqual(final["ledger"]["orders"][key]["filled"], 6)
        self.assertEqual(final["ledger"]["orders"][key]["canceled"], 4)
        self.assertEqual(final["ledger"]["positions"]["000660"], 6)
        self.assertEqual(final["audit"][-1]["new_risk"], "approval_missing")

        manual = {"client_id": "manual-1", "symbol": "035720", "side": "buy", "quantity": 1}
        fixture["events"][1:] = [{**enter, "manual_orders": [manual], "updates": {"manual-1": {"filled": 1}}}]
        external = rehearsal.run(self.root, fixture)
        self.assertEqual(external["audit"][-1]["untracked_orders"], ["manual-1"])
        self.assertEqual(external["audit"][-1]["new_risk"], "reconciliation_required")
        self.assertEqual(external["intents"], {})

    def test_discretionary_outcome_hidden_until_assessment(self):
        at, expires = "2025-03-10T18:00:00+09:00", "2025-03-11T18:00:00+09:00"
        example = EXAMPLES / "discretionary-v1.md"
        with patch.object(journal, "now", return_value=at):
            frozen = journal.freeze(self.root, "discretionary", 1, example, expires)
            payload = {"at": at, "notes": "fictional post-session outcome", "source": "fixture"}
            journal.record(self.root, "discretionary", 1, "outcome", payload)
            blind = journal.review(self.root, "discretionary", 1)
            self.assertNotIn("outcomes", blind)
            self.assertEqual(blind["plan_sha256"], frozen["plan_sha256"])
            with self.assertRaisesRegex(ValueError, "outcome-blind"):
                journal.review(self.root, "discretionary", 1, reveal=True)
            journal.record(self.root, "discretionary", 1, "blind_review", {**payload, "notes": "조건 검토"})
            visible = journal.review(self.root, "discretionary", 1, reveal=True)
        self.assertEqual(visible["outcomes"][0]["notes"], payload["notes"])

    def test_gap_collision_and_tied_ranks(self):
        rules = {"stop_loss": .05, "take_profit": .10}
        self.assertEqual(protection({"open": 91}, 100, rules, opening=True), (91, "stop_gap"))
        self.assertEqual(protection({"high": 113, "low": 94}, 100, rules, opening=False), (95, "stop"))
        self.assertAlmostEqual(runs.rank_ic([1, 1, 3, 4], [4, 4, 3, 2]), -1)
