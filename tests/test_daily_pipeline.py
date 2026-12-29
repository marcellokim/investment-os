"""Unit tests for Phase 2 daily pipeline, KRX sector_leaders wiring, Telegram DM dedup, WS cutoff, and MCP tools."""

from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from runtime.broker import kis_ws_daemon
from runtime.core.common import SEOUL
from runtime.hermes import mnf_mcp
from runtime.ops import daily_pipeline, ingest, notify


class _FakeInputs:
    class InputError(ValueError):
        def __init__(self, code, message):
            super().__init__(message)
            self.code = code

        def result(self):
            return {"status": "unavailable", "reason": str(self)}

    @staticmethod
    def krx_verify(day, key):
        return {"status": "ok", "observed_date": day.isoformat(), "checks": {}}

    @staticmethod
    def kis_industry_catalog(market):
        return (
            {
                "005930": {"symbol": "005930", "name": "삼성전자", "industry_code": "0013"},
                "000660": {"symbol": "000660", "name": "SK하이닉스", "industry_code": "0013"},
            },
            {"0013": "전기전자"},
        )

    @staticmethod
    def krx_daily_rows(market, day, key):
        return [
            {
                "ISU_SRT_CD": "005930",
                "ISU_NM": "삼성전자",
                "CMPPREVDD_PRC": "1000",
                "FLUC_RT": "1.50",
                "TDD_CLSPRC": "70000",
                "ACC_TRDVAL": "500000000000",
            },
            {
                "ISU_SRT_CD": "000660",
                "ISU_NM": "SK하이닉스",
                "CMPPREVDD_PRC": "2000",
                "FLUC_RT": "1.20",
                "TDD_CLSPRC": "180000",
                "ACC_TRDVAL": "300000000000",
            },
        ]

    @staticmethod
    def dart_corp(symbol, key):
        return {"corp_code": "00126380"}

    @staticmethod
    def dart_filings(corp, start, end, key):
        return {"status": "ok", "filings": []}

    @staticmethod
    def ecb_fx(ccy, day):
        return {"status": "ok", "rate": "1.08"}


def _fake_socket_caller(sock_path, payload):
    op = payload.get("op")
    if op == "index_snapshot":
        return {"status": "ok", "index_level": "2650.10", "change_pct": "0.45"}
    if op == "quote":
        return {
            "status": "ok",
            "price_krw": 70000,
            "change_pct": "1.50",
            "volume": 1000000,
            "vi_cls_code": "N",
        }
    if op == "balance":
        return {
            "status": "ok",
            "response": {
                "output1": [{"pdno": "005930", "prdt_name": "삼성전자", "hldg_qty": "1", "pchs_avg_pric": "69000", "evlu_pfls_rt": "1.45"}],
                "output2": [{"dnca_tot_amt": "50000", "tot_evlu_amt": "120000"}],
                "ctac_tlno": "01012345678",
            },
        }
    if op == "daily_fills":
        return {
            "status": "ok",
            "response": {
                "output1": [],
                "output2": {"tot_ord_qty": "0", "tot_ccld_qty": "0", "tot_ccld_amt": "0"},
            },
        }
    return {"status": "error", "error": "unexpected"}


class DailyPipelinePhase2Tests(unittest.TestCase):
    def test_ingest_wires_sector_leaders_and_fail_closes_without_key(self):
        with TemporaryDirectory() as tmp:
            store = Path(tmp)
            env_file = store / "ingest.env"
            env_file.write_text("KRX_API_KEY=fakekrxkey\nOPENDART_API_KEY=fakedartkey\n", encoding="utf-8")
            env_file.chmod(0o600)
            _, snap = ingest.run_ingest(
                store, "2026-12-29", "2026-12-28", symbols=["005930"], env_file=env_file, inputs_mod=_FakeInputs
            )
            self.assertFalse(snap["order_authorized"])
            self.assertEqual(snap["sector_leaders"]["status"], "ok")
            self.assertEqual(snap["sector_leaders"]["KOSPI"]["matched_instruments"], 2)

            empty_env = store / "empty.env"
            empty_env.write_text("", encoding="utf-8")
            empty_env.chmod(0o600)
            with patch.dict("os.environ", {"KRX_API_KEY": "", "OPENDART_API_KEY": ""}):
                _, missing = ingest.run_ingest(
                    store, "2026-12-29", "2026-12-28", symbols=["005930"], env_file=empty_env, inputs_mod=_FakeInputs
                )
            self.assertEqual(missing["sector_leaders"]["status"], "unavailable")
            self.assertFalse(missing["order_authorized"])

    def test_pre_open_intraday_post_close_and_pii_scrub(self):
        with TemporaryDirectory() as tmp:
            store = Path(tmp)
            env_file = store / "ingest.env"
            env_file.write_text("KRX_API_KEY=fakekrxkey\n", encoding="utf-8")
            env_file.chmod(0o600)
            ws_snap = store / "snapshot.json"
            ws_snap.write_text(json.dumps({"status": "ok", "ticks_received": 12, "order_authorized": False}), encoding="utf-8")

            pre = daily_pipeline.run_pre_open_brief(
                store, "2026-12-29", prior_session="2026-12-28", symbols=["005930"],
                env_file=env_file, inputs_mod=_FakeInputs, socket_caller=_fake_socket_caller,
            )
            self.assertFalse(pre["order_authorized"])
            self.assertEqual(pre["account"]["status"], "ok")
            self.assertEqual(pre["sector_leaders"]["status"], "ok")
            self.assertNotIn("01012345678", json.dumps(pre))
            self.assertTrue(Path(pre["artifact_paths"]["markdown"]).is_file())

            intra = daily_pipeline.run_intraday_check(
                store, "2026-12-29", symbols=["005930"], ws_snapshot_path=ws_snap,
                socket_caller=_fake_socket_caller,
            )
            self.assertFalse(intra["order_authorized"])
            self.assertEqual(intra["vi_alerts"], [])
            self.assertEqual(intra["ws_snapshot"]["ticks_received"], 12)

            post = daily_pipeline.run_post_close_review(
                store, "2026-12-29", symbols=["005930"],
                env_file=env_file, inputs_mod=_FakeInputs, socket_caller=_fake_socket_caller,
            )
            self.assertFalse(post["order_authorized"])
            self.assertEqual(post["daily_fills"]["status"], "ok")
            self.assertTrue(Path(post["artifact_paths"]["json"]).is_file())

    def test_telegram_env_permissions_and_delivery_queue_dedup(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = root / ".env"
            env.write_text(
                "TELEGRAM_BOT_TOKEN=12345:faketoken\nTELEGRAM_HOME_CHANNEL=999888\nGOOGLE_API_KEY=should_ignore\n",
                encoding="utf-8",
            )
            env.chmod(0o644)
            with self.assertRaises(ValueError):
                notify.load_hermes_telegram_env(env)
            env.chmod(0o600)
            loaded = notify.load_hermes_telegram_env(env)
            self.assertEqual(set(loaded.keys()), {"TELEGRAM_BOT_TOKEN", "TELEGRAM_HOME_CHANNEL"})

            calls = []

            class _Resp(BytesIO):
                status = 200

            def _opener(req, *, timeout):
                calls.append(json.loads(req.data))
                return _Resp(b'{"ok":true,"result":{"message_id":7,"chat":{"id":999888}}}')

            s1 = notify.send_daily_summary(root, key="daily:2026-12-29:pre_open", text="테스트 요약", env_path=env, opener=_opener)
            s2 = notify.send_daily_summary(root, key="daily:2026-12-29:pre_open", text="테스트 요약", env_path=env, opener=_opener)
            self.assertEqual(s1, "sent")
            self.assertEqual(s2, "duplicate_skipped")
            self.assertEqual(len(calls), 1)
            self.assertIn("주문 권한 없음", calls[0]["text"])

    def test_ws_daemon_until_kst_cutoff(self):
        dt = datetime(2026, 12, 29, 10, 0, tzinfo=SEOUL)
        self.assertEqual(kis_ws_daemon._seconds_until_kst("15:35", now_dt=dt), 20100)
        self.assertEqual(kis_ws_daemon._seconds_until_kst("09:00", now_dt=dt), 0)
        with self.assertRaises(ValueError):
            kis_ws_daemon._seconds_until_kst("25:99", now_dt=dt)

    def test_new_mnf_mcp_read_only_account_tools(self):
        bal = mnf_mcp.read_account_balance_tool(socket_caller=_fake_socket_caller)
        self.assertEqual(bal["status"], "ok")
        self.assertFalse(bal["order_authorized"])
        bad_fills = mnf_mcp.read_daily_fills_tool("20261230", "20261229", socket_caller=_fake_socket_caller)
        self.assertEqual(bad_fills["status"], "invalid_request")
        good_fills = mnf_mcp.read_daily_fills_tool("20261229", "20261229", socket_caller=_fake_socket_caller)
        self.assertEqual(good_fills["status"], "ok")
        self.assertFalse(good_fills["order_authorized"])

    def test_pre_open_preserves_cached_ingest_in_sandbox(self):
        with TemporaryDirectory() as tmp:
            store = Path(tmp)
            cached = store / "mnf" / "prep" / "2026-12-29" / "ingest.json"
            cached.parent.mkdir(parents=True, exist_ok=True)
            cached.write_text(json.dumps({
                "status": "ok",
                "day": "2026-12-29",
                "sector_leaders": {"status": "ok", "source": "cached"},
                "exceptions": [],
                "order_authorized": False,
            }), encoding="utf-8")
            empty_env = store / "empty.env"
            empty_env.write_text("", encoding="utf-8")
            empty_env.chmod(0o600)
            res = daily_pipeline.run_pre_open_brief(
                store, "2026-12-29", prior_session="2026-12-28", symbols=["005930"],
                env_file=empty_env, inputs_mod=_FakeInputs, socket_caller=_fake_socket_caller,
                prefer_cached_ingest=True,
            )
            self.assertEqual(res["sector_leaders"]["source"], "cached")
            self.assertFalse(res["order_authorized"])

    def test_ws_snapshot_freshness_and_monitor_health_enrichment(self):
        with TemporaryDirectory() as tmp:
            snap_path = Path(tmp) / "snapshot.json"
            snap_path.write_text(
                json.dumps({
                    "state": "ok",
                    "transport": "ws_plaintext_public_quote_only",
                    "updated_at": "2026-12-29T10:00:00+09:00",
                    "order_authorized": False,
                }),
                encoding="utf-8",
            )
            fresh = daily_pipeline._read_ws_snapshot(snap_path, reference_at="2026-12-29T10:00:45+09:00")
            self.assertEqual(fresh["age_seconds"], 45)
            self.assertFalse(fresh["stale"])

            stale = daily_pipeline._read_ws_snapshot(snap_path, reference_at="2026-12-29T12:58:00+09:00")
            self.assertEqual(stale["age_seconds"], 10680)
            self.assertTrue(stale["stale"])

            health_fresh = mnf_mcp.monitor_health(snapshot_path=snap_path, reference_at="2026-12-29T10:00:45+09:00")
            self.assertEqual(health_fresh["state"], "ok")
            self.assertFalse(health_fresh["stale"])
            self.assertEqual(health_fresh["age_seconds"], 45)

            health_stale = mnf_mcp.monitor_health(snapshot_path=snap_path, reference_at="2026-12-29T12:58:00+09:00")
            self.assertEqual(health_stale["state"], "stale")
            self.assertTrue(health_stale["stale"])
            self.assertEqual(health_stale["age_seconds"], 10680)
            self.assertFalse(health_stale["order_authorized"])

            md = daily_pipeline._format_intraday_md({
                "day": "2026-12-29",
                "observed_at": "2026-12-29T12:58:00+09:00",
                "ws_snapshot": stale,
                "quotes": [],
                "daily_fills": {"status": "ok", "tot_ord_qty": "0", "tot_ccld_qty": "0", "row_count": 0},
            })
            self.assertIn("지연 178분 · stale", md)


if __name__ == "__main__":
    unittest.main()
