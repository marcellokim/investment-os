"""Offline unit tests for Phase 4: WS ring buffers, microstructure 3-screen triangle, reports, bundle & L9."""

from __future__ import annotations

from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zoneinfo import ZoneInfo

from lab.verify.parity_gate import run_l9_ir_parity_and_algolab
from runtime.analysis.microstructure import (
    classify_opening_behavior,
    detect_spoof_walls,
    evaluate_ws_triangle,
    inspect_ws_triangle_from_snapshot,
)
from runtime.analysis.report_builder import build_daily_reports
from runtime.broker import kis_ws_daemon
from runtime.hermes import mnf_mcp
from runtime.ops import daily_pipeline

KST = ZoneInfo("Asia/Seoul")


def _trade_frame(symbol: str, tm: str, price: int, vol: int, cum_vol: int, day: str = "20261230") -> str:
    fields = [""] * 47
    for idx, val in {
        0: symbol, 1: tm, 2: str(price), 12: str(vol), 13: str(cum_vol),
        33: day, 35: "N", 43: "0", 46: "2",
    }.items():
        fields[idx] = val
    return "0|H0STCNT0|001|" + "^".join(fields)


def _ob_frame(symbol: str, tm: str, ask1: int, ask_q: int, bid1: int, bid_q: int) -> str:
    fields = ["0"] * 63
    fields[0] = symbol
    fields[1] = tm
    fields[2] = "0"
    for i in range(5):
        fields[3 + i] = str(ask1 + i * 100)
        fields[13 + i] = str(bid1 - i * 100)
        fields[23 + i] = str(ask_q)
        fields[33 + i] = str(bid_q)
    fields[43] = str(ask_q * 5)
    fields[44] = str(bid_q * 5)
    fields[62] = "2"
    return "0|H0STASP0|001|" + "^".join(fields)


class _Resp(BytesIO):
    status = 200


class Phase4MicrostructureReportAndL9Tests(unittest.TestCase):
    def test_ws_daemon_bounded_ring_buffers_vwap_and_opening_bar(self) -> None:
        clk = {"dt": datetime(2026, 12, 30, 9, 1, 0, tzinfo=KST)}
        daemon = kis_ws_daemon.PublicQuoteDaemon(
            ["005930"],
            snapshot_path=Path("/tmp/unused-snap.json"),
            clock=lambda: clk["dt"],
            market_open=lambda _dt: True,
        )
        gen = daemon.subscriptions["005930"].connected()
        ack = json.dumps({"header": {"tr_id": "H0STCNT0", "tr_key": "005930", "encrypt": "N"}, "body": {"rt_cd": "0", "msg_cd": "OPSP0000"}})
        daemon.ingest_frame("005930", gen, ack)

        cum = 0
        for i in range(220):
            sec = i % 60
            minute = 1 + (i // 60)
            clk["dt"] = datetime(2026, 12, 30, 9, minute, sec, tzinfo=KST)
            tm = f"09{minute:02d}{sec:02d}"
            px = 70000 + (i % 5) * 100
            cum += 10
            daemon.ingest_frame("005930", gen, _trade_frame("005930", tm, px, 10, cum))
        for i in range(75):
            tm = f"0902{i % 60:02d}"
            daemon.ingest_frame("005930", gen, _ob_frame("005930", tm, 70100, 100, 70000, 120))

        snap = daemon.build_snapshot()
        ring = snap["symbols"]["005930"]["ring_buffer"]
        self.assertEqual(ring["trades_buffered"], 180)
        self.assertEqual(ring["orderbooks_buffered"], 60)
        self.assertEqual(ring["vwap_krw"], 70200.0)
        self.assertIsNotNone(ring["opening_bar_0900_0905"])
        self.assertEqual(ring["opening_bar_0900_0905"]["open"], 70000)
        self.assertEqual(ring["opening_bar_0900_0905"]["high"], 70400)
        self.assertFalse(snap["order_authorized"])

    def test_microstructure_guards_opening_spoof_and_triangle(self) -> None:
        # Unapproved intraday discovery MUST hard-block
        blocked = evaluate_ws_triangle(
            "000660",
            approved_or_held_symbols=["005930"],
            trades=[],
            orderbooks=[],
            data_cutoff="2026-12-30",
        )
        self.assertEqual((blocked.verdict, blocked.routing_tier), ("HARD_VETO", "BLOCK"))
        self.assertFalse(blocked.order_authorized)

        # Opening settle vs fake gap
        ob_bar = {"open": 70000, "high": 71000, "low": 69800, "close": 70500, "volume": 1000}
        self.assertEqual(
            classify_opening_behavior(ob_bar, 70600, vwap_krw=70200, prev_close_krw=68500)["state"],
            "SETTLED_HOLD",
        )
        self.assertEqual(
            classify_opening_behavior(ob_bar, 69500, vwap_krw=70100, prev_close_krw=68500)["state"],
            "FAKE_GAP_FADE",
        )

        # Spoof wall detection (5000 qty disappears with only 100 traded)
        obs = [
            {"asks": [[70100, 100], [70200, 100], [70300, 5000], [70400, 100], [70500, 100]],
             "bids": [[70000, 100], [69900, 100]], "total_ask_qty": 5400, "total_bid_qty": 200},
            {"asks": [[70100, 100], [70200, 100], [70300, 200], [70400, 100], [70500, 100]],
             "bids": [[70000, 100], [69900, 100]], "total_ask_qty": 600, "total_bid_qty": 200},
        ]
        sp = detect_spoof_walls(obs, [{"price_krw": 70300, "volume": 100}])
        self.assertTrue(sp["spoof_wall_detected"])
        self.assertEqual(sp["orderbook_bias"], "SPOOF_TAINTED")

        # Wide spread (>80 bps) -> HARD_VETO
        wide_ob = [{"asks": [[71000, 100]], "bids": [[70000, 100]], "total_ask_qty": 100, "total_bid_qty": 100}]
        hw = evaluate_ws_triangle(
            "005930",
            approved_or_held_symbols=["005930"],
            trades=[{"price_krw": 70500, "volume": 10}],
            orderbooks=wide_ob,
            data_cutoff="2026-12-30",
        )
        self.assertEqual((hw.verdict, hw.routing_tier), ("HARD_VETO", "BLOCK"))

        # Aligned 3-screen -> PASS / REPORT_ONLY (unpromoted)
        good_ob = [{"asks": [[70100, 100], [70200, 100]], "bids": [[70000, 200], [69900, 200]], "total_ask_qty": 200, "total_bid_qty": 400}]
        good_trades = [{"price_krw": 70100, "volume": 100}, {"price_krw": 70200, "volume": 200}]
        ok_env = evaluate_ws_triangle(
            "005930",
            approved_or_held_symbols=["005930"],
            trades=good_trades,
            orderbooks=good_ob,
            vwap_krw=70000.0,
            opening_bar=ob_bar,
            chart_bias="UP",
            data_cutoff="2026-12-30",
        )
        self.assertEqual(ok_env.verdict, "PASS")
        self.assertEqual(ok_env.routing_tier, "REPORT_ONLY")
        self.assertEqual(ok_env.evidence["triangle_status"], "TRIANGLE_ALIGNED")

        # Snapshot + MCP wrapper
        with TemporaryDirectory() as tmp:
            snap_file = Path(tmp) / "snapshot.json"
            snap_file.write_text(json.dumps({
                "state": "fresh",
                "order_authorized": False,
                "symbols": {
                    "005930": {
                        "ring_buffer": {
                            "vwap_krw": 70000.0,
                            "opening_bar_0900_0905": ob_bar,
                            "recent_trades": good_trades,
                            "recent_orderbooks": good_ob,
                        }
                    }
                },
            }), encoding="utf-8")
            res = mnf_mcp.inspect_ws_triangle_tool("005930", ["005930"], chart_bias="UP", snapshot_path=str(snap_file))
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["verdict"], "PASS")
            self.assertFalse(res["order_authorized"])

    def test_report_builder_daily_bundle_dry_run_and_auto_backlog(self) -> None:
        built = build_daily_reports(
            "post_close",
            {"day": "2026-12-30", "observed_at": "2026-12-30T15:45:00+09:00", "indices": {"KOSPI": {"status": "ok", "index_level": "2650", "change_pct": "0.5"}}},
            market_envelope={"verdict": "WATCH", "routing_tier": "REPORT_ONLY", "rule_ids": ["MNF-MKT-001"], "missing_fields": [], "evidence": {"macro_cycle_state": "EXPANSION", "tactical_regime": "SIDEWAYS_CHOP"}},
            symbol_analyses=[{"symbol": "005930", "hard_veto": False, "fundamental": {"verdict": "PASS", "routing_tier": "REPORT_ONLY"}, "technical": {"verdict": "WATCH", "routing_tier": "REPORT_ONLY", "evidence": {}}}],
        )
        self.assertLessEqual(len(built["summary_text"]), 1500)
        self.assertIn("주문 권한 없음", built["summary_text"])
        self.assertIn("MNF-MKT-001", built["full_markdown"])
        self.assertIn("결측", built["full_markdown"])

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = root / ".env"
            env.write_text("TELEGRAM_BOT_TOKEN=12345:faketoken\nTELEGRAM_HOME_CHANNEL=777888\n", encoding="utf-8")
            env.chmod(0o600)
            bkl = root / "backlog"
            urls: list[str] = []

            def _opener(req, *, timeout):
                urls.append(req.full_url)
                return _Resp(b'{"ok":true,"result":{"message_id":11,"chat":{"id":777888}}}')

            def _down_caller(_sock, _payload):
                return {"status": "error", "error": "down"}

            post = daily_pipeline.run_post_close_review(
                root,
                "2026-12-30",
                symbols=["005930"],
                socket_caller=_down_caller,
                notify=True,
                telegram_env_path=env,
                telegram_opener=_opener,
                include_analysis=False,
                auto_backlog_root=bkl,
            )
            self.assertEqual(post["notify_bundle"]["summary_status"], "sent")
            self.assertEqual(post["notify_bundle"]["document_status"], "sent")
            self.assertIn("auto_backlog_ticket", post)
            self.assertTrue(any(u.endswith("/sendDocument") for u in urls))
            self.assertFalse(post["order_authorized"])

    def test_l9_expanded_11_checks_pass(self) -> None:
        r = run_l9_ir_parity_and_algolab()
        self.assertEqual(r["status"], "PASS", r["failures"])
        self.assertEqual(r["checks_passed"], 11)
        self.assertEqual(r["checks_run"], 11)
        self.assertFalse(r["order_authorized"])


if __name__ == "__main__":
    unittest.main()
