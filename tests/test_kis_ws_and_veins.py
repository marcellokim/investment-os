"""Offline tests for Milestone 3 KIS veins, TokenBucket, H0STASP0, WS daemon, ingest env, and KRX dataset."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from runtime.broker import kis_market_service
from runtime.broker import kis_market_stream
from runtime.broker import kis_quote_check
from runtime.broker import kis_ws_daemon
from runtime.ops import ingest as mnf_ingest
from runtime.hermes import mnf_mcp
from lab.scenarios import krx_dataset

KST = ZoneInfo("Asia/Seoul")
NOW_DT = datetime(2026, 12, 28, 10, 0, 0, tzinfo=KST)


def _h0stcnt0_frame(symbol: str = "005930", day: str = "20261228", tm: str = "100000",
                    price: str = "70000", vol: str = "10", cum_vol: str = "1000") -> str:
    fields = [""] * 47
    for idx, val in {
        0: symbol, 1: tm, 2: price, 12: vol, 13: cum_vol,
        33: day, 35: "N", 43: "0", 46: "2",
    }.items():
        fields[idx] = val
    return "0|H0STCNT0|001|" + "^".join(fields)


def _h0stasp0_frame(symbol: str = "005930", market_cls: str = "2", cols: int = 63) -> str:
    fields = ["0"] * 63
    fields[0] = symbol
    fields[1] = "100000"
    fields[2] = "0"
    for i in range(5):
        fields[3 + i] = str(70100 + i * 100)
        fields[13 + i] = str(70000 - i * 100)
        fields[23 + i] = str(100 + i * 10)
        fields[33 + i] = str(120 + i * 10)
    fields[43] = "600"
    fields[44] = "700"
    fields[62] = market_cls
    return "0|H0STASP0|001|" + "^".join(fields[:cols])


class _FakeWS:
    def __init__(self, frames: list[str]) -> None:
        self.frames = list(frames)
        self.sent: list[str] = []
        self.pongs: list[bytes] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def send(self, msg: str) -> None:
        self.sent.append(msg)

    async def recv(self) -> str | None:
        return self.frames.pop(0) if self.frames else None

    async def pong(self, data: bytes) -> None:
        self.pongs.append(data)


class KisVeinsAndWsTests(unittest.TestCase):
    def test_quote_and_asking_price_vi_active(self) -> None:
        q_reply = {"rt_cd": "0", "output": {
            "stck_shrn_iscd": "005930", "stck_prpr": "70000", "acml_vol": "1000", "vi_cls_code": "1",
        }}
        with patch.object(kis_quote_check, "_request_json", return_value=q_reply):
            q = kis_quote_check._quote_with_headers("005930", {})
        self.assertTrue(q["vi_active"])
        self.assertIn("vi_active", q["forced_exclusions"])

        ask_out1 = {f"askp{i}": str(70000 + i * 100) for i in range(1, 6)}
        ask_out1.update({f"bidp{i}": str(70000 - i * 100) for i in range(1, 6)})
        ask_out1.update({f"askp_rsqn{i}": "10" for i in range(1, 6)})
        ask_out1.update({f"bidp_rsqn{i}": "10" for i in range(1, 6)})
        ask_reply = {"rt_cd": "0", "output1": ask_out1, "output2": {"stck_shrn_iscd": "005930", "vi_cls_code": "2"}}
        with patch.object(kis_quote_check, "_request_json", return_value=ask_reply):
            ask = kis_quote_check._asking_price("005930", {})
        self.assertTrue(ask["vi_active"])

    def test_weekly_minute_investor_flow_and_ws_approval_key(self) -> None:
        # WS approval key MUST send `secretkey`, not `appsecret`
        seen_body = {}

        def fake_approval(_stage, method, path, *, headers, body=None):
            seen_body["method"] = method
            seen_body["path"] = path
            seen_body["json"] = json.loads(body)
            return {"approval_key": "abc-123-XYZ"}

        with patch.object(kis_quote_check, "_request_json", side_effect=fake_approval):
            key = kis_quote_check._issue_ws_approval_key("ak", "as")
        self.assertEqual(key, "abc-123-XYZ")
        self.assertEqual(seen_body["path"], "/oauth2/Approval")
        self.assertEqual(seen_body["json"], {"grant_type": "client_credentials", "appkey": "ak", "secretkey": "as"})

        # Weekly history
        wk_reply = {
            "rt_cd": "0",
            "output1": {"stck_shrn_iscd": "005930"},
            "output2": [{
                "stck_bsop_date": "20261224", "stck_oprc": "70000", "stck_hgpr": "72000",
                "stck_lwpr": "69000", "stck_clpr": "71000", "acml_vol": "500000", "acml_tr_pbmn": "35000000000",
            }],
        }
        with patch.object(kis_quote_check, "_request_json", return_value=wk_reply):
            wk = kis_quote_check._weekly_history("005930", {}, start=date(2026, 12, 1), end=date(2026, 12, 28))
        self.assertEqual(wk["period"], "W")
        self.assertEqual(len(wk["bars"]), 1)
        self.assertFalse(wk["order_authorized"])

        # Minute history (today & daily)
        min_reply = {"rt_cd": "0", "output2": [{
            "stck_bsop_date": "20261228", "stck_cntg_hour": "093000",
            "stck_oprc": "70000", "stck_hgpr": "70200", "stck_lwpr": "69900",
            "stck_prpr": "70100", "cntg_vol": "1200",
        }]}
        with patch.object(kis_quote_check, "_request_json", return_value=min_reply) as req_mock:
            mt = kis_quote_check._minute_history("005930", {}, hour="100000")
            md = kis_quote_check._minute_history("005930", {}, hour="100000", day=date(2026, 12, 24))
        self.assertTrue(mt["first_bar_volume_caveat"])
        self.assertFalse(md["first_bar_volume_caveat"])
        self.assertEqual(req_mock.call_args_list[0].kwargs["headers"]["tr_id"], "FHKST03010200")
        self.assertEqual(req_mock.call_args_list[1].kwargs["headers"]["tr_id"], "FHKST03010230")

        # Investor flow
        flow_reply = {"rt_cd": "0", "output": [{
            "stck_bsop_date": "20261224", "stck_clpr": "71000",
            "prsn_ntby_qty": "-100", "frgn_ntby_qty": "60", "orgn_ntby_qty": "40",
            "prsn_ntby_tr_pbmn": "-7100000", "frgn_ntby_tr_pbmn": "4260000", "orgn_ntby_tr_pbmn": "2840000",
        }]}
        with patch.object(kis_quote_check, "_request_json", return_value=flow_reply):
            fl = kis_quote_check._investor_flow("005930", {}, limit=10)
        self.assertEqual(fl["rows"][0]["foreign_net_qty"], 60)
        self.assertFalse(fl["order_authorized"])

    def test_token_bucket_and_market_service_caching(self) -> None:
        clock = [100.0]
        sleeps = []

        def mono():
            return clock[0]

        def slp(sec):
            sleeps.append(sec)
            clock[0] += sec

        tb = kis_market_service.TokenBucket(rate_per_sec=2.0, capacity=2.0, monotonic=mono, sleeper=slp)
        self.assertEqual(tb.acquire(), 0.0)
        self.assertEqual(tb.acquire(), 0.0)
        waited = tb.acquire()
        self.assertAlmostEqual(waited, 0.5, places=3)

        with TemporaryDirectory() as tmp:
            now_ts = [NOW_DT.timestamp()]
            svc = kis_market_service.MarketService("k", "s", Path(tmp), clock=lambda: now_ts[0], rate_limiter=tb)
            flow_resp = {"rt_cd": "0", "output": [{
                "stck_bsop_date": "20261224", "stck_clpr": "71000",
                "prsn_ntby_qty": "-10", "frgn_ntby_qty": "10", "orgn_ntby_qty": "0",
            }]}
            with patch.object(kis_quote_check, "_request_json", side_effect=[
                {"access_token": "tok1", "expires_in": 86400}, flow_resp,
            ]) as api:
                r1 = svc.dispatch({"op": "investor_flow", "symbol": "005930", "limit": 5})
                r2 = svc.dispatch({"op": "investor_flow", "symbol": "005930", "limit": 5})
            self.assertEqual(r1, r2)
            # Only 1 token POST + 1 flow GET; second investor_flow hit TTL cache!
            self.assertEqual(api.call_count, 2)

            with patch.object(kis_quote_check, "_request_json", return_value={"approval_key": "ws-key-1"}):
                ak = svc.dispatch({"op": "ws_approval_key"})
            self.assertEqual(ak["approval_key"], "ws-key-1")
            self.assertFalse(ak["order_authorized"])

    def test_h0stasp0_orderbook_decode_and_public_ws_daemon_backfill(self) -> None:
        msg = kis_market_stream.decode_orderbook_frame(_h0stasp0_frame(), "005930")
        self.assertEqual(msg.kind, "orderbook")
        self.assertEqual(msg.orderbooks[0].asks[0], (70100, 100))
        self.assertEqual(msg.orderbooks[0].bids[0], (70000, 120))
        self.assertEqual(msg.orderbooks[0].session, "regular")

        for bad in (
            _h0stasp0_frame(cols=62),
            _h0stasp0_frame(symbol="000660"),
            _h0stasp0_frame().replace("H0STASP0", "H0STCNI0"),
            _h0stasp0_frame().replace("0|H0STASP0", "1|H0STASP0"),
        ):
            with self.assertRaises(kis_market_stream.ProtocolError):
                kis_market_stream.decode_orderbook_frame(bad, "005930")

        with TemporaryDirectory() as tmp:
            snap_path = Path(tmp) / "ws-snapshot.json"
            ack_trade = json.dumps({
                "header": {"tr_id": "H0STCNT0", "tr_key": "005930", "encrypt": "N"},
                "body": {"rt_cd": "0", "msg_cd": "OPSP0000", "msg1": "ok"},
            })
            ack_ob = json.dumps({
                "header": {"tr_id": "H0STASP0", "tr_key": "005930", "encrypt": "N"},
                "body": {"rt_cd": "0", "msg_cd": "OPSP0000", "msg1": "ok"},
            })
            ws_attempts = [
                _FakeWS([ack_trade, ack_ob, _h0stcnt0_frame(), _h0stasp0_frame()]),
                _FakeWS([ack_trade, ack_ob, _h0stcnt0_frame(tm="100001", price="70100", cum_vol="1020")]),
            ]
            call_log = []

            def fake_market_req(payload):
                call_log.append(payload["op"])
                if payload["op"] == "ws_approval_key":
                    return {"status": "ok", "approval_key": "pub-ws-key-1"}
                if payload["op"] == "minute_history":
                    return {"status": "ok", "bars": [{
                        "date": "2026-12-28", "time": "10:00:00",
                        "open_krw": 70000, "high_krw": 70100, "low_krw": 69900, "close_krw": 70100, "volume": 20,
                    }]}
                raise AssertionError(payload)

            now_clock = [datetime(2026, 12, 28, 10, 0, 2, tzinfo=KST)]
            daemon = kis_ws_daemon.PublicQuoteDaemon(
                ["005930"], snapshot_path=snap_path, market_requester=fake_market_req,
                clock=lambda: now_clock[0], market_open=lambda _dt: True,
            )
            with self.assertRaises(kis_market_stream.ProtocolError):
                daemon._subscribe_message("pub-ws-key-1", "H0STCNI0", "005930")

            async def _run():
                idx = {"i": 0}

                def factory(_url):
                    ws = ws_attempts[idx["i"]]
                    idx["i"] += 1
                    return ws

                async def _no_sleep(_s):
                    return None

                return await daemon.run_once(factory, attempts=2, session_seconds=10, delay=_no_sleep)

            asyncio.run(_run())
            self.assertIn("ws_approval_key", call_log)
            self.assertIn("minute_history", call_log)
            self.assertTrue(snap_path.is_file())
            health = mnf_mcp.monitor_health(snapshot_path=snap_path)
            self.assertEqual(health["transport"], "ws_plaintext_public_quote_only")
            self.assertFalse(health["account_credentials_present"])
            self.assertFalse(health["order_authorized"])
            self.assertEqual(daemon.subscriptions["005930"].backfill_count, 1)

            # Default monitor_health without live snapshot stays blocked
            self.assertEqual(mnf_mcp.monitor_health(snapshot_path=Path(tmp) / "missing.json")["state"], "blocked")

    def test_mnf_ingest_private_env_loader(self) -> None:
        with TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope.env"
            self.assertEqual(mnf_ingest.load_private_env_file(missing), {})

            env_file = Path(tmp) / "ingest.env"
            env_file.write_text("# comment\nKRX_API_KEY='krx-1'\nOPENDART_API_KEY=dart-2\nIGNORED=nope\n", encoding="utf-8")
            os.chmod(env_file, 0o644)
            with self.assertRaisesRegex(ValueError, "0600"):
                mnf_ingest.load_private_env_file(env_file)

            os.chmod(env_file, 0o600)
            loaded = mnf_ingest.load_private_env_file(env_file)
            self.assertEqual(loaded, {"KRX_API_KEY": "krx-1", "OPENDART_API_KEY": "dart-2"})

    def test_krx_dataset_pit_survivorship_and_oos_pattern_selection(self) -> None:
        days = []
        cur = date(2026, 6, 1)
        while len(days) < 80:
            if cur.weekday() < 5:
                days.append(cur.isoformat())
            cur += timedelta(days=1)

        bars_a, bars_b, idx_bars = [], [], []
        for i, d in enumerate(days):
            px = 10000 + i * 80
            bars_a.append({"date": d, "open": px - 30, "high": px + 100, "low": px - 100, "close": px, "volume": 100000})
            if i < 40:
                bars_b.append({"date": d, "open": 5000, "high": 5100, "low": 4900, "close": 5000, "volume": 50000})
            idx_bars.append({"date": d, "open": 2500, "high": 2520, "low": 2480, "close": 2510, "volume": 1000000})

        snaps = krx_dataset.build_krx_pit_snapshots(
            {"005930": bars_a, "999999": bars_b},
            index_bars={"KOSPI": idx_bars},
            suspended_by_day={days[10]: {"005930"}},
            delisted_by_symbol={"999999": days[39]},
            investor_flows_by_symbol={"005930": {days[0]: {"foreign_net": 100, "institution_net": -50}}},
            retrieved_at="2026-12-28T20:00:00+09:00",
        )
        self.assertEqual(snaps[days[10]]["krx"]["rows"]["005930"]["state"], "halted")
        self.assertIn("999999", snaps[days[39]]["krx"]["rows"])
        self.assertNotIn("999999", snaps[days[40]]["krx"]["rows"])

        oos = krx_dataset.evaluate_patterns_oos({"005930": bars_a}, split_ratio=0.7, hold_bars=5, min_oos_trades=1)
        self.assertEqual(oos["purged_embargo_bars"], 5)
        self.assertFalse(oos["order_authorized"])
        self.assertEqual(set(oos["patterns"]), {f"P0{i}" for i in range(1, 9)})

        with TemporaryDirectory() as tmp:
            bundle = krx_dataset.save_krx_dataset_bundle(
                Path(tmp),
                snaps,
                coverage={"calendar": "synthetic-test", "price_basis": "raw"},
                oos_report=oos,
            )
            self.assertEqual(bundle["status"], "ok")
            self.assertTrue(Path(bundle["oos_report_path"]).is_file())
            self.assertFalse(bundle["order_authorized"])

    def test_stdlib_rfc6455_ws_client_loopback(self) -> None:
        from base64 import b64encode
        from hashlib import sha1
        import struct

        received: list[str] = []
        pongs: list[bytes] = []

        async def _read_client_frame(reader):
            hdr = await reader.readexactly(2)
            opcode = hdr[0] & 0x0F
            length = hdr[1] & 0x7F
            if length == 126:
                length = struct.unpack("!H", await reader.readexactly(2))[0]
            mask = await reader.readexactly(4)
            data = await reader.readexactly(length)
            return opcode, bytes(b ^ mask[i & 3] for i, b in enumerate(data))

        def _server_frame(opcode: int, payload: bytes) -> bytes:
            head = bytearray([0x80 | opcode])
            if len(payload) < 126:
                head.append(len(payload))
            else:
                head.append(126)
                head.extend(struct.pack("!H", len(payload)))
            return bytes(head) + payload

        async def _handle(reader, writer):
            try:
                raw_hdr = await reader.readuntil(b"\r\n\r\n")
                key = ""
                for line in raw_hdr.decode("iso-8859-1").split("\r\n"):
                    if line.lower().startswith("sec-websocket-key:"):
                        key = line.split(":", 1)[1].strip()
                accept = b64encode(sha1((key + kis_ws_daemon.WS_GUID).encode("ascii")).digest()).decode("ascii")
                writer.write(
                    f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                    f"Connection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode("iso-8859-1")
                )
                await writer.drain()
                op, data = await _read_client_frame(reader)
                self.assertEqual(op, 0x1)
                received.append(data.decode("utf-8"))
                writer.write(_server_frame(0x9, b"hb"))
                writer.write(_server_frame(0x1, b"server-ack"))
                writer.write(_server_frame(0x8, b""))
                await writer.drain()
                op2, data2 = await _read_client_frame(reader)
                if op2 == 0xA:
                    pongs.append(data2)
            finally:
                writer.close()
                await writer.wait_closed()

        async def _run():
            srv = await asyncio.start_server(_handle, "127.0.0.1", 0)
            port = srv.sockets[0].getsockname()[1]
            async with srv:
                async with kis_ws_daemon.stdlib_ws_connect(f"ws://127.0.0.1:{port}/tryitout/H0STCNT0") as ws:
                    await ws.send("hello-kis")
                    msg = await ws.recv()
                    eof = await ws.recv()
                self.assertEqual(msg, "server-ack")
                self.assertIsNone(eof)

        asyncio.run(_run())
        self.assertEqual(received, ["hello-kis"])
        self.assertEqual(pongs, [b"hb"])


if __name__ == "__main__":
    unittest.main()
