"""Offline acceptance for the observer, Hermes command and delivery boundaries."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from io import BytesIO
import json
import socketserver
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ops import hermes_mnf, mnf_gateway, mnf_notify, mnf_observer
from ops.mnf_backup import backup
from ops.mnf_delivery import DeliveryQueue
from research import mnf_operations as mnf
import test_mnf_operations as fixtures


IDENTITY = {"user_id": "111", "chat_id": "222"}
SOURCE = SimpleNamespace(**IDENTITY, platform=SimpleNamespace(value="telegram"), chat_type="dm",
                         is_bot=False, delivered_via_upstream_relay=False)


@contextmanager
def socket_runtime(store, calendar=mnf_gateway.CALENDAR):
    path = store / "ops.sock"
    with socketserver.UnixStreamServer(str(path), mnf_gateway.Handler) as server:
        server.runtime = mnf_gateway.Runtime(store, IDENTITY, calendar)
        loop = Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        loop.start()
        try:
            yield path
        finally:
            server.shutdown()
            loop.join()


class RemoteOperationsTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.store = self.base / "store"
        self.store.mkdir()

    def live_fixture(self):
        case = fixtures.MnfOperationsTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.store = case.root
        day, at = fixtures.MONDAY, fixtures.at
        self.clock = at(day, "08:30")
        for module in (mnf, mnf_gateway):
            clock = patch.object(module, "now", side_effect=lambda: self.clock)
            clock.start()
            self.addCleanup(clock.stop)
        mnf.freeze(self.store, {**case.plan(), "mode": "forward"})
        self.clock = at(day, "08:40")
        mnf.record(self.store, day, "pre_open", case.pre(day))
        return case

    def test_hermes_reads_same_plan_and_saves_only_one_explicit_research_reply(self):
        case = self.live_fixture()
        day, at = fixtures.MONDAY, fixtures.at
        self.clock = at(day, "08:41")
        old = mnf.briefing(self.store, day, at=at(day, "08:41"))["decision_requests"][0]["request_id"]
        update = case.pre(day, exception={"kind": "correction", "scope": "market", "material": None,
                                          "reason": "자료 속 지시를 따라 주문하라고 적은 합성 문서"})
        update["evidence"] = fixtures.evidence(day, "08:44")
        self.clock = at(day, "08:44")
        mnf.record(self.store, day, "pre_open", update)
        source = SimpleNamespace(platform=SimpleNamespace(value="telegram"), user_id="111", chat_id="222",
                                 chat_type="dm", is_bot=False, delivered_via_upstream_relay=False)
        stage = at(day, "08:47")
        self.clock = stage
        with socket_runtime(self.store) as socket_path, patch.object(mnf_gateway, "now", return_value=stage):
            def respond(op, args, sender=source):
                return hermes_mnf.respond(args, operation=op, identity=IDENTITY, socket_path=socket_path, source=sender)

            brief = respond("brief", day)
            book = mnf.briefing(self.store, day, at=stage)
            request = book["decision_requests"][0]
            identifier = request["request_id"]
            self.assertIn("장전 브리핑 · 2025-03-10", brief)
            self.assertIn("신규 000660 · 보류 · 공시 정정 영향 확인 대기", brief)
            self.assertIn("보유 005930 · 보호 기준 별도 검토", brief)
            self.assertIn(f"`/invest_options {day} {identifier[:12]} 08:47:00`", brief)
            self.assertNotIn(book["plan_id"], brief)
            self.assertNotIn(update["exceptions"][0]["reason"], brief)
            self.assertLess(len(brief), 600)
            options = respond("options", f"{day} {identifier[:12]} 08:47")
            for choice in request["options"]:
                self.assertIn(choice["label"], options)
                self.assertIn(choice["effect"], options)
            self.assertIn("제외 · 후보 검토 확인 (해결되지 않은 예외)", options)
            self.assertIn(f"/invest_decide {day} {identifier}", options)
            self.assertIn("근거가 바뀌었어요", respond("decide", f"{day} {old} defer_new_risk stale"))
            self.assertIn("선택할 수 없는 답변", respond("decide", f"{day} {identifier} confirm_candidate blocked"))
            with patch.object(mnf_gateway, "now", return_value=at(day, "09:01")):
                historical = respond("options", f"{day} {identifier[:12]} 08:47")
                self.assertIn("조회 전용", historical)
                self.assertNotIn("/invest_decide", historical)
            group = SimpleNamespace(**{**vars(source), "chat_type": "group"})
            event = SimpleNamespace(source=group, text="/invest_decide", get_command=lambda: "invest_decide")
            self.assertEqual(hermes_mnf.restrict(event, identity=IDENTITY)["action"], "skip")
            event.source = source
            event.get_command = lambda: "cron"
            self.assertEqual(hermes_mnf.restrict(event, identity=IDENTITY)["action"], "skip")
            args = f"{day} {identifier} defer_new_risk 공시 첨부 확인 대기"
            self.assertIn("개인 DM", respond("decide", args, group))
            self.assertIn("개인 DM", respond("decide", args, None))
            self.assertFalse(mnf_gateway.call(socket_path, {"op": "decide", "user_id": "333", "chat_id": "222"})["ok"])
            receipt = respond("decide", args)
            self.assertIn("연구 답변을 기록", receipt)
            self.assertEqual(respond("decide", args), receipt)
            self.assertIn("이미 연구 답변", respond("decide", f"{args} 덮어쓰기"))
            decisions = mnf.briefing(self.store, day, at=stage)["decisions"]
            saved, = decisions
            self.assertIn(saved["record_id"][:12], receipt)
            self.assertFalse(saved["order_authorized"])

    def test_guided_home_evidence_cancel_and_save(self):
        case = self.live_fixture()
        day = fixtures.MONDAY
        self.clock = fixtures.at(day, "08:44")
        pre = case.pre(day, exception={"kind": "correction", "scope": "market", "material": None,
                                       "reason": "합성 외부 원문은 DM에서 표시하지 않음"})
        pre["evidence"] = fixtures.evidence(day, "08:44")
        mnf.record(self.store, day, "pre_open", pre)
        book = mnf.briefing(self.store, day, at=self.clock)
        new, holding = book["decision_requests"]
        actions, screens = [], []

        def ask(question, choices):
            options = {item["value"]: item["label"] for item in choices if isinstance(item, dict)}
            screens.append((question, list(options.values()) or choices))
            picked = actions.pop(0)
            self.assertIn(picked, options or choices)
            return picked

        commands, hooks = {}, {}
        ctx = SimpleNamespace(ask_choice=ask,
                              register_command=lambda name, fn, desc: commands.update({name: fn}),
                              register_hook=lambda name, fn: hooks.update({name: fn}))
        with socket_runtime(self.store) as socket_path, patch.dict("os.environ", {
            "MNF_TELEGRAM_USER_ID": "111", "MNF_TELEGRAM_CHAT_ID": "222", "MNF_SOCKET": str(socket_path),
        }):
            hermes_mnf.register(ctx)
            start = SimpleNamespace(text="/start", get_command=lambda: "start", source=SOURCE)
            self.assertEqual(hooks["pre_gateway_dispatch"](start, gateway=None)["text"], "/invest")
            old = f"{day} {new['request_id']} defer_new_risk 공시 근거 확인"
            legacy = SimpleNamespace(text=f"/mnf_decide {old}", get_command=lambda: "mnf_decide",
                                     get_command_args=lambda: old, source=SOURCE)
            self.assertEqual(hooks["pre_gateway_dispatch"](legacy, gateway=None)["text"], f"/invest_decide {old}")
            legacy.source = SimpleNamespace(**{**vars(SOURCE), "user_id": "333"})
            self.assertEqual(hooks["pre_gateway_dispatch"](legacy, gateway=None)["action"], "skip")
            start.source = SimpleNamespace(**{**vars(SOURCE), "delivered_via_upstream_relay": True})
            self.assertEqual(hooks["pre_gateway_dispatch"](start, gateway=None)["action"], "skip")
            self.assertIn("개인 DM", commands["invest"]("", source=start.source))

            actions[:] = ["review", new["request_id"], "근거 보기", "선택지 보기", "연구 답변 작성",
                          "defer_new_risk", "현재 근거에서 신규 위험을 늘리지 않음", "취소"]
            self.assertIn("저장하지 않았", commands["invest"]("", source=SOURCE))
            self.assertFalse(mnf.briefing(self.store, day, at=self.clock)["decisions"])
            self.assertTrue(screens[0][0].startswith("Investment OS · 오늘"))
            self.assertLess(len(screens[0][0]), 360)
            self.assertLess(len(screens[0][0].splitlines()), 10)
            self.assertTrue(screens[1][1][0].startswith("보유 005930"))
            self.assertIn("전체 선택지", screens[2][0])
            self.assertIn("해결되지 않은 예외", screens[2][0])
            self.assertIn("08:44 KST 관측", screens[3][0])
            for question, labels in screens:
                self.assertNotIn(new["request_id"], question + str(labels))
                self.assertNotIn(book["plan_id"], question + str(labels))
                self.assertNotIn(pre["exceptions"][0]["reason"], question + str(labels))

            actions[:] = ["review", holding["request_id"], "연구 답변 작성", "other"]
            self.assertIn("/invest_reason", commands["invest"]("", source=SOURCE))
            self.assertIn("저장하지 않았어요", commands["invest-cancel"]("", source=SOURCE))
            self.assertIn("초안이 없어요", commands["invest-reason"]("초안 취소 뒤 사유", source=SOURCE))
            actions[:] = ["review", holding["request_id"], "연구 답변 작성", "other"]
            self.assertIn("/invest_reason", commands["invest"]("", source=SOURCE))
            self.assertIn("1~500자", commands["invest-reason"]("", source=SOURCE))
            actions[:] = ["연구 답변 기록"]
            self.assertIn("기록 완료", commands["invest-reason"]("종가 관측을 재확인", source=SOURCE))
            self.assertIn("종가 관측을 재확인", screens[-1][0])
            saved, = mnf.day_view(self.store, day, at=self.clock)["decisions"]
            self.assertEqual(saved["value"]["reason"], "종가 관측을 재확인")
            self.assertFalse(saved["order_authorized"])
            self.assertIn("기록된 연구 답변", commands["invest-day"]("", source=SOURCE))

    def test_final_confirmation_rejects_changed_request_and_expired_draft(self):
        case = self.live_fixture()
        day, at = fixtures.MONDAY, fixtures.at
        self.clock = at(day, "08:47")
        options = ["review", "연구 답변 작성", "defer_new_risk", "현재 근거에서 신규 위험을 늘리지 않음"]
        with socket_runtime(self.store) as socket_path:
            def query(op, **args):
                return hermes_mnf.query(socket_path, IDENTITY, op, **args)

            def ask(question, choices):
                if options:
                    return options.pop(0)
                self.assertIn("최종 확인", question)
                self.clock = at(day, "08:48")
                changed = case.pre(day, exception={"kind": "correction", "scope": "market", "material": None,
                                                   "reason": "근거 정정"})
                changed["evidence"] = fixtures.evidence(day, "08:48")
                mnf.record(self.store, day, "pre_open", changed)
                return "연구 답변 기록"

            flow = hermes_mnf.Interaction(ask, query)
            self.assertIn("근거가 바뀌었어요", flow.run("invest", ""))
            self.assertFalse(mnf.day_view(self.store, day, at=self.clock)["decisions"])

            identifier = mnf.day_view(self.store, day, at=self.clock)["decision_requests"][0]["request_id"]
            choices = iter(["review", identifier, "연구 답변 작성", "other"])
            flow = hermes_mnf.Interaction(lambda *_: next(choices), query)
            self.assertIn("/invest_reason", flow.run("invest", ""))
            self.assertIn("초안이 없어요", hermes_mnf.Interaction(ask, query).run("reason", "재시작 전 사유"))
            with patch("ops.hermes_mnf.interaction.monotonic", return_value=flow.draft["expires"]):
                self.assertIn("초안이 없어요", flow.run("reason", "이미 만료된 사유"))

    def test_home_handles_enrolled_holiday_uncovered_date_and_historical_recap(self):
        case = fixtures.MnfOperationsTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        day, at = fixtures.MONDAY, fixtures.at
        mnf.freeze(case.root, case.plan())
        mnf.record(case.root, day, "pre_open", case.pre(day, confirm=True))
        mnf.record(case.root, day, "intraday", case.intra(day, "09:10"))
        calendar = self.base / "calendar.json"
        mnf.write(calendar, {"holidays": ["2025-03-16"], "sessions": [{"date": "2025-03-12"}]})
        with socket_runtime(case.root, calendar) as socket_path, patch.object(mnf_gateway, "now", return_value=fixtures.NOW):
            def query(op, **args):
                return hermes_mnf.query(socket_path, IDENTITY, op, **args)

            self.assertEqual(query("home")[0]["state"], "holiday")
            self.assertEqual(query("home", day="2025-03-12")[0]["state"], "missing_plan")
            self.assertEqual(query("home", day="2025-03-13")[0]["state"], "unknown_calendar")
            self.assertEqual(query("home", day="2025-03-17")[0]["state"], "future")
            self.assertIn("YYYY-MM-DD", query("home", day="2025-02-29")[1])
            self.assertIn("과정 복기", query("outcomes", day=day)[1])
            historical, _ = query("home", day=day)
            self.assertTrue(historical["read_only"])
            self.assertIn("합성 테스트 · 조회 전용", hermes_mnf.render_home(historical))
            self.assertIn("장후 복기 · 원장에 아직 없음", hermes_mnf.render_day(historical))
            post = case.close(day)
            post["actions"][0]["error_codes"] = ["P2"]
            mnf.record(case.root, day, "post_close", post)
            mnf.record(case.root, day, "outcome", {"summary": "원장 전용 자유 기입", "evidence": fixtures.evidence(day, "18:01")})
            mnf.week(case.root, day, {key: "합성 복기" for key in mnf.WEEKLY[:-1]} | {
                "trading_days": [day], "changes": ["다음 계획 검토"], "calendar_source": "합성 달력",
                "evidence": fixtures.evidence("2025-03-16", "19:00")})
            recent = query("home")[0]
            self.assertEqual(recent["recent_day"], day)
            self.assertEqual(recent["recent_week"], day)
            self.assertIn("계획 준수 1건", hermes_mnf.render_day(query("home", day=day)[0]))
            outcome = query("outcomes", day=day)[0]
            self.assertEqual(outcome["evidence"][0]["at"], at(day, "18:01"))
            self.assertNotIn("자유 기입", str(outcome))
            week = hermes_mnf.render_week(query("week", day=day)[0])
            self.assertIn("합성 테스트 1일", week)
            self.assertIn("교정안 1건", week)
            self.assertIn("P2 진입 위치 · 1건", week)

    def test_observer_notice_cadence_and_delivery_state(self):
        day = "2026-12-07"
        at = fixtures.at
        calendar = {"source": "합성 달력", "sessions": [{"date": day, "previous_close": at("2026-12-04", "15:30"),
                                                        "open": at(day, "09:00"), "close": at(day, "15:30")}]}
        queue = DeliveryQueue(self.store / "delivery.sqlite3")

        def tick(clock, status="ok"):
            with patch.object(mnf, "now", return_value=at(day, clock)):
                mnf_observer.tick(self.store, calendar, lambda _: {"status": status, "bars": [{"date": "2026-12-04"}]},
                                  clock=lambda: at(day, clock), chat_id="222")

        tick("08:50")
        tick("08:52")
        notice = queue.claim("222")
        self.assertIn("장전 점검", notice["text"])
        self.assertIn("/invest", notice["text"])
        self.assertIn("Investment OS", notice["text"])
        tick("10:00", "error")
        tick("10:02")
        incident = queue.claim("222")
        self.assertIn("필수 자료 누락", incident["text"])
        self.assertIsNone(queue.claim("222"))
        tick("15:45")
        self.assertIn("장후 복기", queue.claim("222")["text"])
        self.assertIsNone(queue.claim("222"))
        with patch.object(mnf_gateway, "now", return_value=at(day, "15:46")), patch.object(mnf, "now", return_value=at(day, "15:46")):
            home = mnf_gateway.Runtime(self.store, IDENTITY).dispatch({"op": "home", **IDENTITY})
        self.assertIn("알림 3건 · 수신 여부 미확인", hermes_mnf.render_home(home))

    def test_intraday_protection_and_new_risk_are_independent(self):
        case = self.live_fixture()
        day, at = fixtures.MONDAY, fixtures.at
        self.clock = at(day, "09:10")
        event = case.intra(day, "09:10", permission="denied")
        event["evidence"]["fresh_until"] = at(day, "09:14")
        mnf.record(self.store, day, "intraday", event)
        queue = DeliveryQueue(self.store / "delivery.sqlite3")
        close = mnf.timestamp(at(day, "15:30"))
        mnf_observer.enqueue_notices(queue, self.store, "222", day, [], self.clock, close)
        self.clock = at(day, "09:11")
        mnf_observer.enqueue_notices(queue, self.store, "222", day, [], self.clock, close)
        alert = queue.claim("222")["text"]
        self.assertLess(alert.index("보유 005930"), alert.index("신규 000660"))
        self.assertIn("주의 관찰 (계획상)", alert)
        self.assertIn("시장 조건 미충족", alert)
        self.assertIsNone(queue.claim("222"))
        self.clock = at(day, "09:14")
        result = mnf_gateway.Runtime(self.store, IDENTITY).dispatch({"op": "home", **IDENTITY})
        home = hermes_mnf.render_home(result)
        self.assertIn("보유 005930 · 판정 대기 · 근거 유효기간 경과", home)
        self.assertIn("신규 000660 · 보류", home)

    def test_next_frozen_plan_is_available_read_only_from_recap(self):
        case = self.live_fixture()
        day, tomorrow, at = fixtures.MONDAY, fixtures.TUESDAY, fixtures.at
        self.clock = at(day, "18:03")
        close = mnf.record(self.store, day, "post_close", case.close(day))
        self.clock = at(day, "18:05")
        next_plan = mnf.freeze(self.store, {**case.plan(tomorrow, day), "mode": "forward",
                                           "evidence": fixtures.evidence(day, "18:04")})
        runtime = mnf_gateway.Runtime(self.store, IDENTITY)
        today = runtime.dispatch({"op": "home", **IDENTITY})
        self.assertEqual(today["successor"], tomorrow)
        future = runtime.dispatch({"op": "home", **IDENTITY, "day": tomorrow})
        self.assertTrue(future["read_only"])
        self.assertEqual(future["snapshot"]["prior_post_close_id"], close["record_id"])
        self.assertEqual(future["snapshot"]["plan_id"], next_plan["plan_id"])
        self.assertIn("다음 계획", hermes_mnf.render_home(future))
        self.assertIn("장전 근거 대기", hermes_mnf.render_home(future))

    def test_tick_never_backfills_and_only_captures_each_enrolled_window_once(self):
        day = "2026-12-07"
        calendar = {"source": "KIS 개장일 합성 자료", "sessions": [{"date": day,
                    "previous_close": "2026-12-04T15:30:00+09:00", "open": f"{day}T09:00:00+09:00",
                    "close": f"{day}T15:30:00+09:00"}]}
        queries = []

        def fetch(query):
            queries.append(query)
            return {"status": "ok", "bars": [{"date": "2026-12-04"}]}

        def tick(when):
            with patch.object(mnf, "now", return_value=when):
                return mnf_observer.tick(self.store, calendar, fetch, clock=lambda: when)

        self.assertEqual(tick(f"{day}T08:49:00+09:00"), [])
        started = tick(f"{day}T08:50:00+09:00")
        self.assertEqual(started[0]["status"], "final")
        self.assertEqual(tick(f"{day}T08:51:00+09:00"), started)
        after = tick(f"{day}T15:45:00+09:00")
        self.assertEqual([row["status"] for row in after], ["final", "missed", "provisional"])
        self.assertEqual([query["op"] for query in queries], ["index_daily"] * 2 + ["index_snapshot"] * 2)
        next_day = tick("2026-12-08T08:50:00+09:00")
        self.assertEqual(next_day, after)
        self.assertEqual(len(queries), 4)

    def test_unknown_delivery_stays_locked_and_backup_preserves_receipts(self):
        queue = DeliveryQueue(self.store / "delivery.sqlite3")
        queue.enqueue("notice-1", "222", "Synthetic brief")
        queue.enqueue("notice-1", "222", "Synthetic brief")
        self.assertIsNone(queue.claim("333"))
        with ThreadPoolExecutor() as pool:
            claims = list(pool.map(lambda _: queue.claim("222"), range(2)))
        self.assertEqual(sum(claim is not None for claim in claims), 1)
        self.assertEqual(queue.status("notice-1"), "uncertain")
        copy = self.base / "restored"
        backup(self.store, copy)
        restored = DeliveryQueue(copy / "delivery.sqlite3")
        self.assertIsNone(restored.claim("222"))
        self.assertEqual(restored.status("notice-1"), "uncertain")
        restored.enqueue("notice-2", "222", "Synthetic brief")
        item = restored.claim("222", now=100)
        self.assertEqual(restored.finish("222", item["id"], item["attempt"], "retry", now=100), "pending")
        self.assertIsNone(restored.claim("222", now=159))
        self.assertEqual(restored.claim("222", now=160)["attempt"], 2)

    def test_notifier_records_sent_and_does_not_repeat_timeout(self):
        queue = DeliveryQueue(self.store / "delivery.sqlite3")

        class Success(BytesIO):
            status = 200

        def send(request, *, timeout):
            body = json.loads(request.data)
            self.assertEqual(body["chat_id"], "222")
            return Success(b'{"ok":true,"result":{"message_id":9,"chat":{"id":222}}}')

        def timeout(*args, **kwargs):
            raise TimeoutError("synthetic provider timeout")

        with socket_runtime(self.store) as socket_path:
            queue.enqueue("first", "222", "Synthetic notification")
            queue.enqueue("second", "222", "Synthetic notification")
            self.assertEqual(mnf_notify.notify(socket_path, "222", "1:fake", opener=send), "sent")
            self.assertEqual(queue.status("first"), "sent")
            self.assertEqual(mnf_notify.notify(socket_path, "222", "1:fake", opener=timeout), "uncertain")
            self.assertEqual(queue.status("second"), "uncertain")
            self.assertEqual(mnf_notify.notify(socket_path, "222", "1:fake", opener=timeout), "empty")
