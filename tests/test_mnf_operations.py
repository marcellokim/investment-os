"""Product acceptance of the documented MNF routine using local research cases."""

from copy import deepcopy
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from research import mnf_operations as mnf
from research.mnf import main
from research.scenarios import journal
from research.scenarios.__main__ import main as legacy_main
from research.scenarios.data import write

MONDAY, TUESDAY, NEXT = "2025-03-10", "2025-03-11", "2025-03-17"
NOW = "2025-03-16T20:00:00+09:00"


def at(day, clock):
    return f"{day}T{clock}:00+09:00"


def evidence(day, clock, *, finality="final"):
    when = at(day, clock)
    return {"at": when, "available_at": when, "finality": finality, "source": "local synthetic receipt"}


def quoted(price, basis="last", venue="KRX", state="traded"):
    return {"price": price, "basis": basis, "venue": venue, "state": state}


class MnfOperationsTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for module, fixed in ((mnf, NOW), (journal, at("2025-03-07", "16:45"))):
            clock = patch.object(module, "now", return_value=fixed)
            clock.start()
            self.addCleanup(clock.stop)
        self.links = {}
        for name in ("holding", "swing", "watch"):
            doc = self.root / f"{name}.md"
            doc.write_text(f"# {name}-v1\n\n합성 가설 · manual_required\n")
            receipt = journal.freeze(self.root, name, 1, doc, at("2025-03-31", "15:30"))
            self.links[name] = {"id": name, "version": 1, "plan_sha256": receipt["plan_sha256"]}

    def plan(self, day=MONDAY, previous="2025-03-07"):
        return {
            "mode": "synthetic",
            "session": {"date": day, "venue": "KRX", "source": "synthetic exchange calendar",
                        "previous_close": at(previous, "15:30"), "open": at(day, "09:00"), "close": at(day, "15:30")},
            "evidence": evidence(previous, "18:00"),
            "prepared_by": "fixture-cio", "market": {"permission": "selective", "context": "확산이 좁은 장", "groups": ["반도체"]},
            "sectors": "반도체 동반·지속 확인, 일회성 테마 제외",
            "holdings": [{"symbol": "005930", "scenario": self.links["holding"], "thesis": "업종 상대강도 유지",
                          "invalidation": "종가 지지선 이탈", "conditions": [
                              {"basis": "last", "op": "le", "price": 97, "action": "watch", "reason": "장중 경계"},
                              {"basis": "close", "op": "le", "price": 95, "action": "exit", "reason": "종가 구조 훼손"},
                          ]}],
            "candidates": [
                {"symbol": "000660", "scenario": self.links["swing"], "role": "active", "group": "반도체",
                 "reason": "업종 안 지지 확인", "next_check": "사전 자리 재확인", "requires_attention": False,
                 "liquidity": "거래 가치 확인", "structure": "추세 유지", "location": "저항 전",
                 "flow": "당시 유효 자료", "event_risk": "공시 검토 필요"},
                {"symbol": "035720", "scenario": self.links["watch"], "role": "observe", "group": "인터넷",
                 "reason": "업종 확인 대기", "next_check": "다음 장후 재검토", "requires_attention": True},
            ],
            "watchlist_limit": 4, "prohibitions": ["뉴스 추격 금지"],
            "entry": {"symbol": "000660", "hypothesis": "정렬 지속", "invalidation": "지지 붕괴",
                      "manual_required": True, "first_check_at": at(day, "09:00"), "expires_at": at(day, "11:00"),
                      "confirmation": {"basis": "last", "op": "ge", "price": 100},
                      "branches": {"expected": "정한 자리만", "stronger": "상한 넘으면 관찰", "different": "보류"},
                      "risk": {"quantity": 10, "tranches": [5, 5], "trigger": "100", "cap": "104",
                               "protect": "95", "target": "120", "stress_exit": "91", "cost_per_unit": "1",
                               "risk_budget": "150", "max_position_value": "1200",
                               "max_total_exposure": "3000", "existing_exposure": "1000"}},
        }

    def pre(self, day, *, confirm=False, exception=None):
        return {**{field: f"관측 {field}" for field in mnf.PRE_OPEN}, "evidence": evidence(day, "08:40"),
                "exceptions": [exception] if exception else [], "user_checked": confirm,
                **({"confirmed_symbol": "000660", "confirmed_by": "fixture-cio"} if confirm else {})}

    def intra(self, day, clock, *, price=101, permission=None, venue="KRX"):
        return {"evidence": evidence(day, clock), "user_checked": False, "exceptions": [],
                "checkpoint": "holding_structure" if permission else "planned_entry",
                "checks": {"000660": quoted(price, venue=venue), "005930": quoted(95),
                           "035720": quoted(200)},
                **({"permission": permission} if permission else {})}

    def close(self, day):
        return {**{field: f"복기 {field}" for field in mnf.POST_CLOSE}, "evidence": evidence(day, "18:00"),
                "checks": {"005930": quoted(96, "close")},
                "held_decisions": {"005930": {"thesis": "weakening", "decision": "watch", "reason": "지지 재확인"}},
                "actions": [{"symbol": "000660", "reported_action": "보류", "reason": "응답 없음",
                             "adherence": "followed", "error_codes": []}],
                "metrics": {"minutes": 12, "missed_checks": 1, "intraday_interventions": 0, "plan_deviations": None}}

    def command(self, *args, value=None):
        if value is not None:
            path = self.root / "cli-input.json"
            write(path, value)
            args = (*args, str(path))
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["--store", str(self.root), *args]), 0)
        return json.loads(output.getvalue())

    def test_briefing_to_next_session_through_cli(self):
        first = self.command("freeze", value=self.plan())
        pre = self.pre(MONDAY)
        pre["evidence"]["available_at"] = at(MONDAY, "08:45")
        receipt = self.command("record", MONDAY, "pre_open", value=pre)
        early = self.command("brief", MONDAY, "--at", at(MONDAY, "08:44"))
        self.assertEqual(early["changes"]["finality"], "missing")
        self.assertIsNone(early["changes"]["record_id"])
        self.assertEqual(early["next_checks"]["entry"]["status"], "pre_open_missing")
        self.assertEqual(early["holding_impact"]["holdings"][0]["impact"], "unknown")

        args = ("brief", MONDAY, "--at", at(MONDAY, "08:45"))
        brief = self.command(*args)
        self.assertEqual(brief["plan_id"], first["plan_id"])
        self.assertEqual(brief["changes"]["record_id"], receipt["record_id"])
        self.assertEqual(brief["changes"]["evidence"], pre["evidence"])
        self.assertEqual(brief["next_checks"]["entry"]["status"], "manual_required")
        self.assertEqual(brief["holding_impact"]["holdings"][0]["impact"], "no_material_exception_recorded")
        self.assertEqual(brief["holding_impact"]["holdings"][0]["conditions"], first["plan"]["holdings"][0]["conditions"])
        self.assertFalse(brief["order_authorized"])

        intra = self.command("record", MONDAY, "intraday", value=self.intra(MONDAY, "09:10"))
        day = self.command("day", MONDAY, "--at", at(MONDAY, "09:20"))
        self.assertEqual(day["plan_id"], brief["plan_id"])
        self.assertEqual(day["entry"]["status"], brief["next_checks"]["entry"]["status"])
        self.assertEqual(day["intraday"][0]["record"]["record_id"], intra["record_id"])
        self.assertEqual(day["intraday"][0]["held_protection"][0]["planned_response"], "watch")
        close = self.command("record", MONDAY, "post_close", value=self.close(MONDAY))
        self.assertEqual(self.command("day", MONDAY)["post_close"]["record_id"], close["record_id"])
        next_plan = self.command("freeze", value=self.plan(TUESDAY, MONDAY))
        self.assertEqual(next_plan["prior_plan_id"], brief["plan_id"])
        self.assertEqual(next_plan["prior_post_close_id"], close["record_id"])
        self.assertEqual(next_plan["scenarios"]["005930"], brief["scenarios"]["005930"])
        self.assertEqual(brief, self.command(*args))
        with self.assertRaisesRegex(ValueError, "cutoff must precede"):
            mnf.briefing(self.root, MONDAY, at=at(MONDAY, "09:00"))

    def test_synthetic_broker_receipts_follow_cli_plan_and_cutoff(self):
        self.command("freeze", value=self.plan())
        book = self.command("freeze", value=self.plan(TUESDAY, MONDAY))
        self.command("record", TUESDAY, "pre_open", value=self.pre(TUESDAY))
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(legacy_main(["--store", str(self.root), "rehearse", "--day", TUESDAY]), 0)
        worker = json.loads(output.getvalue())
        identity = worker["rehearsal_id"]
        at_open = self.command("brief", TUESDAY, "--at", at(TUESDAY, "08:45"), "--rehearsal", identity)
        visible = at_open["rehearsal"]
        self.assertEqual(visible["reference"]["plan_id"], book["plan_id"])
        self.assertEqual(visible["broker_state"]["orders"], {})
        self.assertEqual(visible["reference"]["scenarios"], book["scenarios"])
        options = self.command("options", TUESDAY, at_open["decision_requests"][0]["request_id"],
                               "--at", at(TUESDAY, "08:45"), "--rehearsal", identity)
        self.assertEqual(options["rehearsal"], visible)
        late = self.command("day", TUESDAY, "--at", at(TUESDAY, "10:06"), "--rehearsal", identity)
        self.assertEqual(late["rehearsal"]["broker_state"]["positions"], {"005930": 3})
        self.assertFalse(late["rehearsal"]["order_authorized"])
        with self.assertRaisesRegex(ValueError, "does not reference"):
            mnf.day_view(self.root, MONDAY, rehearsal=identity)

    def test_briefing_distinguishes_no_signal_provisional_input_and_material_correction(self):
        mnf.freeze(self.root, self.plan())
        provisional = self.pre(MONDAY, confirm=True)
        provisional["evidence"] = evidence(MONDAY, "08:35", finality="provisional")
        mnf.record(self.root, MONDAY, "pre_open", provisional)
        missing = mnf.briefing(self.root, MONDAY, at=at(MONDAY, "08:36"))
        self.assertEqual(missing["changes"]["finality"], "provisional")
        self.assertEqual(missing["next_checks"]["entry"]["status"], "information_missing")
        mnf.record(self.root, MONDAY, "pre_open", self.pre(MONDAY, confirm=True))
        normal = mnf.briefing(self.root, MONDAY, at=at(MONDAY, "08:45"))
        self.assertEqual(normal["next_checks"]["entry"]["status"], "awaiting_open")
        mnf.record(self.root, MONDAY, "intraday", self.intra(MONDAY, "09:10", price=99))
        self.assertEqual(mnf.day_view(self.root, MONDAY, at=at(MONDAY, "09:10"))["entry"]["status"], "unmet")

        amendment = {"kind": "disclosure_correction", "scope": "000660", "reason": "정정 내용 검토", "material": True}
        corrected = self.pre(MONDAY, confirm=True, exception=amendment)
        corrected["evidence"] = evidence(MONDAY, "08:55")
        mnf.record(self.root, MONDAY, "pre_open", corrected)
        updated = mnf.briefing(self.root, MONDAY, at=at(MONDAY, "08:56"))
        self.assertEqual(updated["next_checks"]["entry"]["status"], "manual_required")
        self.assertEqual(updated["next_checks"]["entry"]["exceptions"], [amendment])
        self.assertEqual(updated["holding_impact"], normal["holding_impact"])
        self.assertEqual(updated["plan_id"], normal["plan_id"])
        review = mnf.day_view(self.root, MONDAY, at=at(MONDAY, "09:10"))
        self.assertEqual(review["entry"]["status"], "manual_required")
        self.assertEqual(review["intraday"][0]["held_protection"][0]["planned_response"], "watch")

    def test_daily_to_weekly_with_unanswered_open_and_same_scenario_next_session(self):
        first = mnf.freeze(self.root, self.plan())
        mnf.record(self.root, MONDAY, "pre_open", self.pre(MONDAY))
        check = self.intra(MONDAY, "09:10")
        check["discoveries"] = [{"symbol": "000270", "reason": "장중 업종 이동", "next_check": "장후 확인"}]
        mnf.record(self.root, MONDAY, "intraday", check)
        mnf.record(self.root, MONDAY, "intraday", self.intra(MONDAY, "10:10", permission="denied"))
        before = mnf.day_view(self.root, MONDAY, at=at(MONDAY, "09:30"))
        self.assertEqual(before["entry"]["status"], "manual_required")
        self.assertEqual(len(before["intraday"]), 1)
        down = mnf.day_view(self.root, MONDAY, at=at(MONDAY, "10:20"))
        self.assertEqual(down["entry"]["status"], "new_risk_blocked")
        self.assertEqual(down["intraday"][1]["held_protection"][0]["planned_response"], "watch")
        self.assertEqual(down["plan"]["candidates"][1]["role"], "observe")
        self.assertEqual([row["symbol"] for row in down["deferred_candidates"]], ["000270"])
        self.assertFalse(down["order_authorized"])
        mnf.record(self.root, MONDAY, "outcome", {"evidence": evidence(MONDAY, "17:50"), "summary": "결과 가림 표본"})
        with self.assertRaisesRegex(ValueError, "process review"):
            mnf.day_view(self.root, MONDAY, reveal=True)
        self.assertNotIn("outcomes", mnf.day_view(self.root, MONDAY))
        mnf.record(self.root, MONDAY, "post_close", self.close(MONDAY))
        after = mnf.day_view(self.root, MONDAY, reveal=True)
        self.assertEqual(after["close_protection"][0]["status"], "conditions_unmet")
        self.assertEqual(after["outcomes"][0]["value"]["summary"], "결과 가림 표본")

        next_plan = self.plan(TUESDAY, MONDAY)
        next_plan["entry"] = None
        next_plan["candidates"][0]["role"] = "observe"
        next_plan["no_entry_reason"] = "적격 후보 없음"
        dropped = deepcopy(next_plan)
        dropped["holdings"].clear()
        with self.assertRaisesRegex(ValueError, "carry forward"):
            mnf.freeze(self.root, dropped)
        second = mnf.freeze(self.root, next_plan)
        self.assertEqual(second["prior_plan_id"], first["plan_id"])
        self.assertEqual(second["prior_post_close_id"], after["post_close"]["record_id"])
        self.assertEqual(second["scenarios"]["005930"], first["scenarios"]["005930"])
        mnf.record(self.root, TUESDAY, "intraday", self.intra(TUESDAY, "09:10"))
        next_view = mnf.day_view(self.root, TUESDAY, at=at(TUESDAY, "10:00"))
        self.assertEqual(next_view["pre_open_status"], "missed")
        self.assertEqual(next_view["entry"]["status"], "no_entry_plan")
        self.assertEqual(next_view["intraday"][0]["held_protection"][0]["planned_response"], "watch")
        close = self.close(TUESDAY)
        close["actions"][0].update(adherence="deviation", error_codes=["P2"])
        mnf.record(self.root, TUESDAY, "post_close", close)

        weekly = {**{field: f"주말 판단 {field}" for field in mnf.WEEKLY[:-1]}, "calendar_source": "fixture",
                  "trading_days": [MONDAY, TUESDAY, "2025-03-12"], "evidence": evidence("2025-03-16", "18:00"),
                  "changes": ["장중 뉴스 후보는 다음 장후로 이월"]}
        result = mnf.week(self.root, MONDAY, weekly)
        self.assertEqual(result["missing_sessions"], ["2025-03-12"])
        self.assertEqual(result["metrics"]["minutes"], {"sum": 24, "measured_days": 2})
        self.assertIsNone(result["metrics"]["plan_deviations"]["sum"])
        self.assertEqual(result["errors"], {"P2": 1})

        carry = self.plan(NEXT, "2025-03-14")
        carry["weekly_correction"] = {"monday": MONDAY, "review_id": result["review_id"], "accepted": weekly["changes"]}
        with patch.object(mnf, "now", return_value=at("2025-03-16", "20:00")):
            with self.assertRaisesRegex(ValueError, "weekly corrections"):
                mnf.freeze(self.root, carry)
            carry["prohibitions"] += weekly["changes"]
            self.assertEqual(mnf.freeze(self.root, carry)["plan"]["weekly_correction"]["review_id"], result["review_id"])

    def test_close_confirmation_cap_and_venue_and_idempotent_cli(self):
        plan = self.plan()
        entry = plan["entry"]
        entry["confirmation"]["basis"] = "close"
        entry["entry_price_basis"] = "open"
        entry["confirmed_close"] = {**quoted(103, "close"), "evidence": evidence("2025-03-07", "15:30")}
        payload = self.root / "stage.json"
        write(payload, plan)
        args = ["--store", str(self.root), "mnf"]
        expected = self.command("freeze", value=plan)
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(legacy_main([*args, "freeze", str(payload)]), 0)
        self.assertEqual(json.loads(output.getvalue()), expected)
        changed = deepcopy(plan)
        changed["entry"]["risk"]["cap"] = "105"
        with self.assertRaisesRegex(ValueError, "frozen"):
            mnf.freeze(self.root, changed)
        mnf.record(self.root, MONDAY, "pre_open", self.pre(MONDAY, confirm=True))
        opening = self.intra(MONDAY, "09:00", price=107, venue="NXT")
        opening["checks"]["000660"]["basis"] = "open"
        mnf.record(self.root, MONDAY, "intraday", opening)
        self.assertEqual(mnf.day_view(self.root, MONDAY, at=at(MONDAY, "09:00"))["entry"]["status"], "information_missing")
        raw = self.intra(MONDAY, "09:01", price=107)
        raw["checks"]["000660"]["basis"] = "open"
        mnf.record(self.root, MONDAY, "intraday", raw)
        self.assertEqual(mnf.day_view(self.root, MONDAY, at=at(MONDAY, "09:03"))["entry"]["status"], "price_cap_exceeded")

    def test_decision_focus_cannot_hide_or_add_options_and_choice_has_no_order_authority(self):
        self.command("freeze", value=self.plan())
        pre = self.command("record", MONDAY, "pre_open", value=self.pre(MONDAY))
        brief = self.command("brief", MONDAY, "--at", at(MONDAY, "08:41"))
        request, = brief["decision_requests"]
        self.assertIn(pre["record_id"], request["evidence"])
        request_id = request["request_id"]
        args = ("options", MONDAY, request_id, "--at", at(MONDAY, "08:41"), "--focus", "request_evidence")
        focused = self.command(*args)
        self.assertEqual([option["id"] for option in focused["focus"]], ["request_evidence"])
        self.assertEqual(focused["options"], request["options"])
        with self.assertRaisesRegex(ValueError, "distinct eligible"):
            mnf.options(self.root, MONDAY, request_id, ["send_order"], at=at(MONDAY, "08:41"))
        choice = {"request_id": request_id, "option_id": "confirm_candidate", "decided_by": "fixture-cio",
                  "reason": "정해진 후보 확인", "evidence": evidence(MONDAY, "08:42")}
        accepted = self.command("record", MONDAY, "decision", value=choice)
        self.assertFalse(accepted["request"]["order_authorized"])
        self.assertEqual(self.command("record", MONDAY, "decision", value=choice), accepted)
        old = self.command("brief", MONDAY, "--at", at(MONDAY, "08:41"))
        new = self.command("brief", MONDAY, "--at", at(MONDAY, "08:43"))
        self.assertEqual(old["decisions"], [])
        self.assertEqual(new["decision_requests"][0]["cio_record"], accepted["record_id"])
        self.assertIsNone(new["next_checks"]["confirmed_symbol"])
        self.assertEqual(new["next_checks"]["entry"]["status"], "manual_required")
        self.assertFalse(new["order_authorized"])

    def test_pending_exception_survives_newer_summary_and_invalidates_old_option(self):
        mnf.freeze(self.root, self.plan())
        mnf.record(self.root, MONDAY, "pre_open", self.pre(MONDAY))
        old, = mnf.briefing(self.root, MONDAY, at=at(MONDAY, "08:41"))["decision_requests"]
        exception = {"kind": "correction", "scope": "market", "material": None, "reason": "의미 확인 대기"}
        update = self.pre(MONDAY, exception=exception)
        update["evidence"] = evidence(MONDAY, "08:44")
        receipt = mnf.record(self.root, MONDAY, "pre_open", update)
        latest = self.pre(MONDAY, confirm=True)
        latest["evidence"] = evidence(MONDAY, "08:46")
        mnf.record(self.root, MONDAY, "pre_open", latest)
        brief = mnf.briefing(self.root, MONDAY, at=at(MONDAY, "08:47"))
        self.assertEqual(brief["changes"]["exceptions"], [exception])
        self.assertEqual(brief["next_checks"]["entry"]["status"], "manual_required")
        by_scope = {row["scope"]: row for row in brief["decision_requests"]}
        self.assertIn(receipt["record_id"], by_scope["holding"]["evidence"])
        self.assertEqual(by_scope["new_candidate"]["excluded_options"]["confirm_candidate"], "unresolved_exception")
        decision = {"request_id": old["request_id"], "option_id": "confirm_candidate", "decided_by": "fixture-cio",
                    "reason": "장전 관찰", "evidence": evidence(MONDAY, "08:47")}
        with self.assertRaisesRegex(ValueError, "evidence has changed"):
            mnf.record(self.root, MONDAY, "decision", decision)
        decision["request_id"] = by_scope["new_candidate"]["request_id"]
        with self.assertRaisesRegex(ValueError, "outside the eligible"):
            mnf.record(self.root, MONDAY, "decision", decision)
        mnf.record(self.root, MONDAY, "intraday", self.intra(MONDAY, "09:10"))
        view = mnf.day_view(self.root, MONDAY, at=at(MONDAY, "09:15"))
        self.assertEqual(view["entry"]["status"], "manual_required")
        self.assertEqual(view["intraday"][0]["held_protection"][0]["status"], "condition_met")

    def test_entry_price_cannot_pass_at_or_below_frozen_protection(self):
        plan = self.plan()
        plan["entry"]["confirmation"]["price"] = 90
        mnf.freeze(self.root, plan)
        mnf.record(self.root, MONDAY, "pre_open", self.pre(MONDAY, confirm=True))
        for clock, price, state in (("09:11", 94, "price_at_or_below_protection"),
                                    ("09:12", 95, "price_at_or_below_protection"),
                                    ("09:13", 96, "condition_met")):
            mnf.record(self.root, MONDAY, "intraday", self.intra(MONDAY, clock, price=price))
            self.assertEqual(mnf.day_view(self.root, MONDAY, at=at(MONDAY, clock))["entry"]["status"], state)

    def test_close_review_requests_cio_input_only_for_pending_holdings(self):
        mnf.freeze(self.root, self.plan())
        self.assertEqual(mnf.day_view(self.root, MONDAY)["decision_requests"], [])
        close = self.close(MONDAY)
        close["held_decisions"]["005930"]["decision"] = "manual_required"
        receipt = mnf.record(self.root, MONDAY, "post_close", close)
        review, = mnf.day_view(self.root, MONDAY)["decision_requests"]
        self.assertEqual((review["scope"], review["symbol"]), ("holding", "005930"))
        self.assertIn(receipt["record_id"], review["evidence"])
        decision = {"request_id": review["request_id"], "option_id": "other", "decided_by": "fixture-cio",
                    "reason": "다음 거래일에 원문 보고 판단", "evidence": evidence(MONDAY, "18:10")}
        saved = mnf.record(self.root, MONDAY, "decision", decision)
        view = mnf.day_view(self.root, MONDAY)
        self.assertEqual(view["decision_requests"][0]["cio_record"], saved["record_id"])
        self.assertEqual(view["close_protection"][0]["status"], "conditions_unmet")

    def test_forward_check_cannot_be_backdated_and_quotes_expire(self):
        plan = self.plan()
        plan["mode"] = "forward"
        plan["entry"]["manual_required"] = False
        with patch.object(mnf, "now", return_value=at("2025-03-07", "18:05")):
            mnf.freeze(self.root, plan)
        with patch.object(mnf, "now", return_value=at(MONDAY, "08:41")):
            mnf.record(self.root, MONDAY, "pre_open", self.pre(MONDAY))
        with patch.object(mnf, "now", return_value=at(MONDAY, "08:50")):
            older = self.pre(MONDAY, confirm=True)
            older["evidence"] = evidence(MONDAY, "08:35")
            mnf.record(self.root, MONDAY, "pre_open", older)
        with patch.object(mnf, "now", return_value=at(MONDAY, "09:01")):
            late = self.pre(MONDAY, confirm=True)
            late["evidence"] = evidence(MONDAY, "08:55")
            mnf.record(self.root, MONDAY, "pre_open", late)
        quote = self.intra(MONDAY, "09:10")
        quote["evidence"]["fresh_until"] = at(MONDAY, "09:12")
        with patch.object(mnf, "now", return_value=at(MONDAY, "09:11")):
            mnf.record(self.root, MONDAY, "intraday", quote)
            view = mnf.day_view(self.root, MONDAY)
            brief = mnf.briefing(self.root, MONDAY, at=at(MONDAY, "08:56"))
        self.assertEqual(brief["changes"]["record_id"], view["pre_open"]["record_id"])
        self.assertIsNone(brief["next_checks"]["confirmed_symbol"])
        self.assertEqual(view["pre_open"]["value"]["evidence"]["at"], at(MONDAY, "08:40"))
        self.assertEqual(view["entry"]["status"], "condition_met")
        self.assertEqual(mnf.day_view(self.root, MONDAY, at=at(MONDAY, "09:10"))["entry"]["status"], "information_missing")
        self.assertEqual(mnf.day_view(self.root, MONDAY, at=at(MONDAY, "09:13"))["entry"]["status"], "stale")

    def test_forward_late_market_record_changes_current_view_without_rewriting_history(self):
        plan = self.plan()
        plan["mode"] = "forward"
        plan["entry"]["manual_required"] = False
        with patch.object(mnf, "now", return_value=at("2025-03-07", "18:05")):
            mnf.freeze(self.root, plan)
        with patch.object(mnf, "now", return_value=at(MONDAY, "08:42")):
            mnf.record(self.root, MONDAY, "pre_open", self.pre(MONDAY))
        quote = self.intra(MONDAY, "09:10")
        quote["evidence"]["fresh_until"] = at(MONDAY, "09:19")
        with patch.object(mnf, "now", return_value=at(MONDAY, "09:11")):
            first = mnf.record(self.root, MONDAY, "intraday", quote)
        with patch.object(mnf, "now", return_value=at(MONDAY, "09:20")):
            late = mnf.record(self.root, MONDAY, "intraday", self.intra(MONDAY, "09:05", permission="denied"))
        before = mnf.day_view(self.root, MONDAY, at=at(MONDAY, "09:11"))
        after = mnf.day_view(self.root, MONDAY, at=at(MONDAY, "09:21"))
        rows = {row["record"]["record_id"]: row["entry"] for row in after["intraday"]}
        self.assertEqual(before["entry"], rows[first["record_id"]])
        self.assertEqual(rows[first["record_id"]]["status"], "condition_met")
        self.assertEqual(rows[late["record_id"]]["status"], "new_risk_blocked")
        self.assertEqual(after["entry"]["status"], "new_risk_blocked")
