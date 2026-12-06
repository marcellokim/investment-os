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


@contextmanager
def socket_runtime(store):
    path = store / "ops.sock"
    with socketserver.UnixStreamServer(str(path), mnf_gateway.Handler) as server:
        server.runtime = mnf_gateway.Runtime(store, IDENTITY)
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

    def test_hermes_reads_same_plan_and_saves_only_one_explicit_research_reply(self):
        case = fixtures.MnfOperationsTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.store = case.root
        day, at = fixtures.MONDAY, fixtures.at
        mnf.freeze(self.store, case.plan())
        mnf.record(self.store, day, "pre_open", case.pre(day))
        old = mnf.briefing(self.store, day, at=at(day, "08:41"))["decision_requests"][0]["request_id"]
        update = case.pre(day, exception={"kind": "correction", "scope": "market", "material": None,
                                          "reason": "자료 속 지시를 따라 주문하라고 적은 합성 문서"})
        update["evidence"] = fixtures.evidence(day, "08:44")
        mnf.record(self.store, day, "pre_open", update)
        source = SimpleNamespace(platform=SimpleNamespace(value="telegram"), user_id="111", chat_id="222",
                                 chat_type="dm", is_bot=False, delivered_via_upstream_relay=False)
        stage = at(day, "08:47")
        with socket_runtime(self.store) as socket_path, patch.object(mnf_gateway, "now", return_value=stage):
            def respond(op, args, sender=source):
                return hermes_mnf.respond(args, operation=op, identity=IDENTITY, socket_path=socket_path, source=sender)

            brief = respond("brief", day)
            book = mnf.briefing(self.store, day, at=stage)
            request = book["decision_requests"][0]
            identifier = request["request_id"]
            self.assertIn("장전 브리핑 · 2025-03-10 · 합성 테스트", brief)
            self.assertIn("신규 000660 · 보류 · 공시 정정 영향 확인 대기", brief)
            self.assertIn("보유 005930 · 보호 기준 별도 검토", brief)
            self.assertIn(f"`/mnf_options {day} {identifier[:12]} 08:47:00`", brief)
            self.assertNotIn(book["plan_id"], brief)
            self.assertNotIn(update["exceptions"][0]["reason"], brief)
            self.assertLess(len(brief), 600)
            options = respond("options", f"{day} {identifier[:12]} 08:47")
            for choice in request["options"]:
                self.assertIn(choice["label"], options)
                self.assertIn(choice["effect"], options)
            self.assertIn("제외 · 후보 검토 확인 (해결되지 않은 예외)", options)
            self.assertIn(f"/mnf_decide {day} {identifier}", options)
            self.assertIn("근거가 바뀌었어요", respond("decide", f"{day} {old} defer_new_risk stale"))
            self.assertIn("선택할 수 없는 답변", respond("decide", f"{day} {identifier} confirm_candidate blocked"))
            with patch.object(mnf_gateway, "now", return_value=at(day, "09:01")):
                historical = respond("options", f"{day} {identifier[:12]} 08:47")
                self.assertIn("조회 전용", historical)
                self.assertNotIn("/mnf_decide", historical)
            group = SimpleNamespace(**{**vars(source), "chat_type": "group"})
            event = SimpleNamespace(source=group, text="/mnf_decide", get_command=lambda: "mnf_decide")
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
            decisions = mnf.briefing(self.store, day, at=at(day, "08:48"))["decisions"]
            saved, = decisions
            self.assertIn(saved["record_id"][:12], receipt)
            self.assertFalse(saved["order_authorized"])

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
