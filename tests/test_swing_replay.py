import unittest

from runtime.core import swing_replay


PLAN = dict(
    asset="EXAMPLE", venue="DEMO", session="RTH", trigger="100", cap="101",
    bar_end="2030-01-03T15:30:00+09:00", valid_from="2030-01-03T09:00:00+09:00",
    first_fill_at="2030-01-04T09:00:00+09:00", valid_until="2030-01-04T10:00:00+09:00",
    market_permission="allowed",
)
CLOSE = dict(
    asset="EXAMPLE", venue="DEMO", session="RTH", price="101.10", final=True,
    observed_at="2030-01-03T15:30:00+09:00", available_at="2030-01-03T15:31:00+09:00",
)
CHECK = "2030-01-03T15:31:00+09:00"
NEXT = "2030-01-04T09:00:00+09:00"


class SignalTests(unittest.TestCase):
    def test_final_close_is_evidence_not_a_fill(self):
        self.assertEqual(swing_replay.evaluate(PLAN, CHECK, CLOSE), "confirmed_no_fill")

    def test_crossing_intraday_is_not_a_close_confirmation(self):
        self.assertEqual(swing_replay.evaluate(PLAN, CHECK, dict(CLOSE, final=False)), "awaiting_final_close")

    def test_wrong_venue_and_future_release_are_not_known(self):
        for bar in (None, dict(CLOSE, venue="OTHER"), dict(CLOSE, available_at=NEXT),
                    dict(CLOSE, observed_at="2030-01-02T15:30:00+09:00")):
            with self.subTest(bar=bar):
                self.assertEqual(swing_replay.evaluate(PLAN, CHECK, bar), "information_missing")

    def test_equal_or_below_does_not_confirm(self):
        for price in ("100", "99"):
            self.assertEqual(swing_replay.evaluate(PLAN, CHECK, dict(CLOSE, price=price)), "not_confirmed")

    def test_expired_and_halted_plans_do_not_evaluate_new_risk(self):
        self.assertEqual(swing_replay.evaluate(PLAN, PLAN["valid_until"], CLOSE), "expired")
        self.assertEqual(swing_replay.evaluate(PLAN, CHECK, CLOSE, halted=True), "new_risk_blocked")
        self.assertEqual(swing_replay.evaluate(dict(PLAN, market_permission="denied"), CHECK, CLOSE), "new_risk_blocked")
        self.assertEqual(swing_replay.evaluate(dict(PLAN, market_permission=None), CHECK, CLOSE), "information_missing")

    def test_later_under_cap_quote_does_not_replace_first_slot(self):
        later = "2030-01-04T09:01:00+09:00"
        fill = dict(asset="EXAMPLE", venue="DEMO", session="RTH", at=later, available_at=later, price="100")
        first = dict(fill, at=NEXT, available_at=NEXT, price="104")
        self.assertEqual(swing_replay.evaluate(PLAN, NEXT, CLOSE, fill=first), "price_above_cap")
        self.assertEqual(swing_replay.evaluate(PLAN, later, CLOSE, fill=fill), "ineligible_fill_observation")

    def test_first_slot_requires_publication_at_check_time(self):
        later = "2030-01-04T09:01:00+09:00"
        fill = dict(asset="EXAMPLE", venue="DEMO", session="RTH", at=NEXT, available_at=later, price="101")
        self.assertEqual(swing_replay.evaluate(PLAN, NEXT, CLOSE, fill=fill), "fill_not_published")
        self.assertEqual(swing_replay.evaluate(PLAN, later, CLOSE, fill=fill), "eligible_fixture_price")
        del fill["available_at"]
        self.assertEqual(swing_replay.evaluate(PLAN, later, CLOSE, fill=fill), "information_missing")

    def test_confirmation_and_first_eligible_price_are_separate(self):
        fill = dict(asset="EXAMPLE", venue="DEMO", session="RTH", at=NEXT, available_at=NEXT, price="101")
        self.assertEqual(swing_replay.evaluate(PLAN, NEXT, CLOSE, fill=fill), "eligible_fixture_price")
        self.assertEqual(swing_replay.evaluate(PLAN, NEXT, CLOSE, fill=dict(fill, price="101.01")), "price_above_cap")
        self.assertEqual(swing_replay.evaluate(PLAN, NEXT, CLOSE, fill=dict(fill, at=CHECK)), "ineligible_fill_observation")
        self.assertEqual(swing_replay.evaluate(PLAN, CHECK, CLOSE, fill=fill), "ineligible_fill_observation")
        late_close = dict(CLOSE, available_at=NEXT)
        self.assertEqual(swing_replay.evaluate(PLAN, NEXT, late_close, fill=fill), "ineligible_fill_observation")


class ReconciliationTests(unittest.TestCase):
    def test_zero_active_remainder_is_not_full_fill(self):
        result = swing_replay.reconcile_exit(1000, 500, filled=300, canceled=200)
        self.assertEqual(result, dict(held=700, active=0, filled=300, canceled=200, fully_filled=False))

    def test_cancel_pending_counts_remainder_as_active(self):
        result = swing_replay.reconcile_exit(1000, 500, filled=300, canceled=0)
        self.assertEqual((result["held"], result["active"]), (700, 200))

    def test_invalid_fixture_quantities_cannot_claim_reconciled(self):
        for args in ((1000, 500, 300, 201), (100, 101, 0, 0), (100, 50, True, 0), (100, 50, -1, 0)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                swing_replay.reconcile_exit(*args[:2], filled=args[2], canceled=args[3])

    def test_default_fixture_has_only_the_expected_named_cases(self):
        rows = swing_replay.run_fixture(swing_replay.DEFAULT_FIXTURE)
        self.assertEqual({r["id"] for r in rows}, {
            "intraday-only", "close-failure", "confirmed-awaiting-price", "next-session-cap-ok",
            "gap-over-cap", "later-under-cap-not-substituted", "first-price-not-published",
            "wrong-venue", "final-not-published", "expired", "halt-no-new-risk",
            "partial-cancel-pending", "partial-cancel-confirmed",
        })
        self.assertTrue(all(r["passed"] for r in rows))
