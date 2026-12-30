"""Offline unit tests for Phase 1 inputs, ingest macro, 5y PIT SQLite store, and minute accumulator."""

from __future__ import annotations

from datetime import date
from io import BytesIO
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from lab.scenarios import krx_pit_5y
from runtime.ops import ingest, inputs, minute_accumulator


class Phase1PitAndMinuteTests(unittest.TestCase):
    def test_fred_and_ecos_parsing_and_key_never_leaked(self) -> None:
        fred_csv = b"observation_date,CPIAUCSL\n2026-10-01,315.1\n2026-11-01,.\n2026-12-01,316.8\n"
        with patch.object(inputs, "fetch", return_value=fred_csv):
            res = inputs.fred_series("CPIAUCSL", date(2026, 10, 1), date(2026, 12, 30))
        self.assertEqual(res["status"], "ok")
        self.assertEqual(len(res["observations"]), 2)
        # Monthly CPI gets conservative next-month 15th availability
        self.assertEqual(res["observations"][0]["available_date"], "2026-11-15")
        self.assertFalse(res["order_authorized"])

        secret_key = "TOPSECRETKEY99999"
        with patch.object(inputs, "fetch", side_effect=inputs.InputError("unavailable", f"leaked {secret_key}")):
            with self.assertRaises(inputs.InputError) as ctx:
                inputs.ecos_series("722Y001", "M", "202601", "202612", "0101000", secret_key, series_id="ECOS_BASE_RATE")
        self.assertNotIn(secret_key, str(ctx.exception))

        ecos_json = json.dumps({
            "StatisticSearch": {
                "row": [
                    {"TIME": "202610", "DATA_VALUE": "3.00", "UNIT_NAME": "%"},
                    {"TIME": "202611", "DATA_VALUE": "2.75", "UNIT_NAME": "%"},
                ]
            }
        }).encode()
        with patch.object(inputs, "fetch", return_value=ecos_json):
            ecos_res = inputs.ecos_series("722Y001", "M", "202601", "202612", "0101000", secret_key, series_id="ECOS_BASE_RATE")
        self.assertEqual(ecos_res["status"], "ok")
        self.assertEqual(ecos_res["observations"][0]["available_date"], "2026-12-01")
        self.assertEqual(ecos_res["observations"][1]["value"], 2.75)

    def test_dart_helpers_and_ingest_macro_missing_ecos_fallback(self) -> None:
        buf = BytesIO()
        with ZipFile(buf, "w") as zf:
            zf.writestr(
                "CORPCODE.xml",
                "<result><list><corp_code>00126380</corp_code><corp_name>삼성전자</corp_name>"
                "<stock_code>005930</stock_code><modify_date>20260101</modify_date></list></result>",
            )
        with patch.object(inputs, "fetch", return_value=buf.getvalue()):
            table = inputs.dart_corp_table("fakekey12345")
        self.assertEqual(table["005930"]["corp_code"], "00126380")

        multi_payload = json.dumps({
            "status": "000",
            "list": [{
                "corp_code": "00126380", "stock_code": "005930", "bsns_year": "2025",
                "reprt_code": "11011", "fs_div": "CFS", "sj_div": "IS",
                "account_nm": "매출액", "thstrm_amount": "300,000,000",
                "rcept_no": "20260310002820",
            }],
        }).encode()
        with patch.object(inputs, "fetch", return_value=multi_payload):
            rows = inputs.dart_multi_account(["00126380"], 2025, "11011", "fakekey12345")
        self.assertEqual(rows[0]["rcept_dt"], "2026-03-10")
        self.assertEqual(rows[0]["source_endpoint"], "fnlttMultiAcnt")

        class _MacroFakeInputs:
            InputError = inputs.InputError
            FRED_DEFAULT_SERIES = ("DGS10",)
            ECOS_DEFAULT_SERIES = {"ECOS_BASE_RATE": ("722Y001", "M", "0101000", "기준금리")}

            @staticmethod
            def fred_series(sid, start, end):
                return {"observations": [{"date": "2026-12-28", "available_date": "2026-12-28", "value": 4.25}]}

        snap = ingest.collect_macro_snapshot(date(2026, 12, 29), ecos_key="", inputs_mod=_MacroFakeInputs)
        self.assertEqual(snap["ecos_status"], "missing_ecos_api_key")
        self.assertIn("ecos:ECOS_API_KEY", snap["missing_fields"])
        self.assertEqual(snap["fred"]["DGS10"]["value"], 4.25)
        self.assertFalse(snap["order_authorized"])

    def test_pit_sqlite_exact_split_adjustment_delisted_and_pit_queries(self) -> None:
        with TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "pit.sqlite3"
            conn = krx_pit_5y.init_db(db_path)
            try:
                # 005930: 10:1 stock split between 2025-01-02 (close 50000) and 2025-01-03 (close 5200, chg +200 -> ref_prev=5000)
                # Normal day 2025-01-06 (close 5300, chg +100 -> ref_prev=5200 == prev close -> exact 1.0)
                # 999999: delisted after 2025-01-02 (last_seen_day < max_day)
                conn.executemany(
                    """INSERT INTO daily_ohlcv(
                        day, symbol, market, name, section,
                        open, high, low, close, change_krw, change_pct,
                        volume, turnover_krw, mktcap_krw, list_shares,
                        state, adj_factor, adj_open, adj_high, adj_low, adj_close
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1.0, ?, ?, ?, ?)""",
                    [
                        ("2025-01-02", "005930", "KOSPI", "삼성전자", "", 49000, 51000, 48500, 50000, 0, 0.0, 1000, 50000000, 100, 10, "traded", 49000, 51000, 48500, 50000),
                        ("2025-01-03", "005930", "KOSPI", "삼성전자", "", 5000, 5300, 4950, 5200, 200, 4.0, 10000, 52000000, 100, 100, "traded", 5000, 5300, 4950, 5200),
                        ("2025-01-06", "005930", "KOSPI", "삼성전자", "", 5200, 5350, 5150, 5300, 100, 1.92, 9000, 47700000, 100, 100, "traded", 5200, 5350, 5150, 5300),
                        ("2025-01-02", "999999", "KOSDAQ", "상폐테스트", "관리종목", 1000, 1050, 950, 1000, 0, 0.0, 500, 500000, 10, 10, "traded", 1000, 1050, 950, 1000),
                    ],
                )
                conn.commit()
                meta_cnt = krx_pit_5y.refresh_symbols_meta(conn, use_kis_catalog=False)
                self.assertEqual(meta_cnt, 2)
                delisted = conn.execute("SELECT is_delisted, ever_managed FROM symbols_meta WHERE symbol='999999'").fetchone()
                self.assertEqual((delisted["is_delisted"], delisted["ever_managed"]), (1, 1))

                adj_res = krx_pit_5y.recompute_adjustments(conn)
                self.assertEqual(adj_res["split_events"], 1)
                bars = conn.execute("SELECT day, adj_factor, adj_close FROM daily_ohlcv WHERE symbol='005930' ORDER BY day").fetchall()
                self.assertAlmostEqual(bars[0]["adj_factor"], 0.1, places=12)
                self.assertAlmostEqual(bars[0]["adj_close"], 5000.0, places=12)
                self.assertEqual(bars[1]["adj_factor"], 1.0)
                self.assertEqual(bars[2]["adj_factor"], 1.0)

                # Strict PIT financial query (rcept_dt <= T)
                conn.executemany(
                    """INSERT INTO financials_pit(
                        symbol, corp_code, bsns_year, reprt_code, fs_div, rcept_no, rcept_dt,
                        revenue, source_endpoint
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    [
                        ("005930", "00126380", 2024, "11011", "CFS", "20250310000001", "2025-03-10", 300.0, "fnlttMultiAcnt"),
                        ("005930", "00126380", 2025, "11011", "CFS", "20260310000001", "2026-03-10", 350.0, "fnlttMultiAcnt"),
                    ],
                )
                conn.executemany(
                    """INSERT INTO macro_pit(series_id, obs_date, available_date, value, source, unit)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    [
                        ("CPIAUCSL", "2025-02-01", "2025-03-15", 318.0, "FRED", None),
                        ("CPIAUCSL", "2025-01-01", "2025-02-15", 316.0, "FRED", None),
                    ],
                )
                conn.commit()
                self.assertEqual(len(krx_pit_5y.query_financials_as_of(conn, "005930", "2025-03-09")), 0)
                self.assertEqual(len(krx_pit_5y.query_financials_as_of(conn, "005930", "2025-03-10")), 1)
                self.assertEqual(krx_pit_5y.query_macro_as_of(conn, "CPIAUCSL", "2025-03-10")["obs_date"], "2025-01-01")
                self.assertEqual(krx_pit_5y.query_macro_as_of(conn, "CPIAUCSL", "2025-03-15")["obs_date"], "2025-02-01")

                # Export Qlib preserves delisted instrument span
                q_out = Path(tmp) / "qlib_csv"
                q_res = krx_pit_5y.export_qlib(conn, q_out)
                self.assertEqual(q_res["instruments"], 2)
                inst_txt = (q_out / "instruments" / "all.txt").read_text(encoding="utf-8")
                self.assertIn("999999\t2025-01-02\t2025-01-02", inst_txt)
            finally:
                conn.close()

    def test_minute_accumulator_pagination_dedup_and_dry_run(self) -> None:
        calls: list[str] = []

        def _fake_req(payload):
            if payload["op"] == "health":
                return {"status": "ok"}
            calls.append(payload["hour"])
            if payload["hour"] == "153000":
                return {
                    "status": "ok",
                    "bars": [
                        {"date": "2026-12-29", "time": "15:29:00", "close_krw": 70100},
                        {"date": "2026-12-29", "time": "15:30:00", "close_krw": 70200},
                    ],
                }
            return {
                "status": "ok",
                "bars": [
                    {"date": "2026-12-29", "time": "09:00:00", "close_krw": 69800},
                    {"date": "2026-12-29", "time": "15:29:00", "close_krw": 70100},
                ],
            }

        bars = minute_accumulator.fetch_full_day_minute_bars("005930", "2026-12-29", requester=_fake_req, pace_seconds=0)
        self.assertEqual([b["time"] for b in bars], ["09:00:00", "15:29:00", "15:30:00"])
        self.assertEqual(calls, ["153000", "152800"])

        with TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "min"
            dry = minute_accumulator.archive_minute_bars(
                "2026-12-29",
                out_dir=out_dir,
                explicit_symbols=["005930"],
                dry_run=True,
                socket_requester=_fake_req,
            )
            self.assertEqual(dry["status"], "dry_run")
            self.assertFalse(out_dir.exists())

            done = minute_accumulator.archive_minute_bars(
                "2026-12-29",
                out_dir=out_dir,
                explicit_symbols=["005930"],
                socket_requester=_fake_req,
            )
            self.assertEqual(done["status"], "ok")
            self.assertEqual(done["total_bars"], 3)
            with gzip.open(out_dir / "2026-12-29" / "005930.jsonl.gz", "rt", encoding="utf-8") as fh:
                lines = [json.loads(line) for line in fh]
            self.assertEqual(len(lines), 3)


if __name__ == "__main__":
    unittest.main()
