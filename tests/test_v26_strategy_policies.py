"""Offline unit tests for v2.6: strategy-scoped vetoes, quotas, missing MNF swing strategies, and label parity."""

from __future__ import annotations

import copy
from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from runtime.analysis import daily_scanner, params, pit_reader, report_builder, technical


def _synth_bars(n: int = 160, *, mode: str = "up") -> list[dict]:
    bars = []
    cur = date(2025, 1, 2)
    px = 10000.0
    while len(bars) < n:
        if cur.weekday() < 5:
            if mode == "up":
                px *= 1.003 if (len(bars) % 7 != 0) else 0.992
            elif mode == "spike":
                px *= 1.002 if len(bars) < n - 5 else 1.08
            bars.append({
                "date": cur.isoformat(),
                "open": round(px * 0.994, 2),
                "high": round(px * 1.003, 2),
                "low": round(px * 0.990, 2),
                "close": round(px, 2),
                "volume": 100000.0 + (len(bars) % 5) * 12000.0,
            })
        cur += timedelta(days=1)
    return bars


class V26StrategyPoliciesTests(unittest.TestCase):
    def test_get_promoted_strategy_policies_fail_closed_and_legacy_fallback(self) -> None:
        # order_authorized: True MUST fail closed to []
        bad_reg = {
            "version": "v2.6",
            "order_authorized": True,
            "features": {"v26_10y.T32+weekly_mtf+ks11_sma60": {"oos_passed": True, "authority": "routing_025r_10r"}},
            "strategy_policies": {
                "T32+weekly_mtf+ks11_sma60": {
                    "base_technique": "T32",
                    "require_weekly_mtf_up": True,
                    "market_gate": "ks11_sma60",
                    "ml_veto": {"enabled": False},
                    "t35_overheat_veto": {"enabled": False},
                    "authority": "routing_025r_10r",
                    "routing_risk_cap_r": 1.0,
                    "max_daily_candidates": 3,
                    "registry_feature_key": "v26_10y.T32+weekly_mtf+ks11_sma60",
                }
            },
        }
        self.assertEqual(params.get_promoted_strategy_policies(bad_reg), [])

        # Policy pointing to unpromoted feature MUST be rejected
        unprom_reg = {
            "version": "v2.6",
            "order_authorized": False,
            "features": {"v26_10y.T32": {"oos_passed": False, "authority": "REPORT_ONLY"}},
            "strategy_policies": {
                "T32": {
                    "base_technique": "T32",
                    "market_gate": "none",
                    "authority": "routing_025r_10r",
                    "registry_feature_key": "v26_10y.T32",
                }
            },
        }
        self.assertEqual(params.get_promoted_strategy_policies(unprom_reg), [])

        # Legacy registry without strategy_policies synthesizes compatible policy
        legacy_reg = {
            "version": "v2.2",
            "order_authorized": False,
            "features": {
                "technical.T32+weekly_mtf": {"oos_passed": True, "authority": "routing_025r_10r"},
                "technical.T31+weekly_mtf": {"oos_passed": True, "authority": "ranking"},
            },
        }
        pols = params.get_promoted_strategy_policies(legacy_reg)
        self.assertEqual([p["strategy_id"] for p in pols], ["T32+weekly_mtf"])
        self.assertTrue(pols[0]["require_weekly_mtf_up"])
        self.assertFalse(pols[0]["ml_veto"]["enabled"])

    def test_evaluate_strategy_vetoes_isolated(self) -> None:
        t32_pol = {
            "market_gate": "ks11_sma60",
            "ml_veto": {"enabled": False, "percentile_max": None, "block_overheated_warn": False},
            "t35_overheat_veto": {"enabled": False},
        }
        rev_pol = {
            "market_gate": "ks11_regime",
            "ml_veto": {"enabled": True, "percentile_max": 25.0, "block_overheated_warn": True},
            "t35_overheat_veto": {"enabled": True},
        }
        low_ml = {"percentile": 15.0, "overheated_warn": 1, "model_version": "lgbm_reg_v25"}

        self.assertTrue(params.evaluate_strategy_vetoes(t32_pol, ks11_sma60_ok=True, ks11_regime_ok=True, ml_row=low_ml)["passed"])
        self.assertEqual(
            params.evaluate_strategy_vetoes(t32_pol, ks11_sma60_ok=False, ks11_regime_ok=True, ml_row=low_ml)["blocked_by"],
            "market_gate",
        )
        # Reversal passes ks11_regime even when ks11_sma60 is False, if ML ok
        self.assertTrue(params.evaluate_strategy_vetoes(rev_pol, ks11_sma60_ok=False, ks11_regime_ok=True, ml_row={"percentile": 60.0, "overheated_warn": 0})["passed"])
        # Reversal blocked by ML bot25
        self.assertEqual(
            params.evaluate_strategy_vetoes(rev_pol, ks11_sma60_ok=True, ks11_regime_ok=True, ml_row=low_ml)["blocked_by"],
            "ml_veto",
        )
        # Reversal blocked by T35 overheat
        self.assertEqual(
            params.evaluate_strategy_vetoes(rev_pol, ks11_sma60_ok=True, ks11_regime_ok=True, ml_row={"percentile": 80.0, "overheated_warn": 0}, t35_overheat=True)["blocked_by"],
            "t35_overheat",
        )

    def test_daily_scanner_dual_strategy_veto_separation_and_quotas(self) -> None:
        t32_pol = {
            "strategy_id": "T32+weekly_mtf+ks11_sma60",
            "base_technique": "T32",
            "require_weekly_mtf_up": True,
            "market_gate": "ks11_sma60",
            "ml_veto": {"enabled": False, "percentile_max": None, "block_overheated_warn": False},
            "t35_overheat_veto": {"enabled": False},
            "authority": "routing_025r_10r",
            "routing_risk_cap_r": 1.0,
            "max_daily_candidates": 3,
            "registry_feature_key": "v26_10y.T32+weekly_mtf+ks11_sma60",
        }
        rev_pol = {
            "strategy_id": "SWING_TREND_REVERSAL+mtf+ks11_regime+ml_veto_bot25",
            "base_technique": "SWING_TREND_REVERSAL",
            "require_weekly_mtf_up": True,
            "market_gate": "ks11_regime",
            "ml_veto": {"enabled": True, "percentile_max": 25.0, "block_overheated_warn": True},
            "t35_overheat_veto": {"enabled": False},
            "authority": "routing_025r_10r",
            "routing_risk_cap_r": 0.25,
            "max_daily_candidates": 2,
            "registry_feature_key": "v26_10y.SWING_TREND_REVERSAL+mtf+ks11_regime+ml_veto_bot25",
        }
        fake_reg = {
            "version": "v2.6-test",
            "order_authorized": False,
            "features": {
                t32_pol["registry_feature_key"]: {"oos_passed": True, "authority": "routing_025r_10r"},
                rev_pol["registry_feature_key"]: {"oos_passed": True, "authority": "routing_025r_10r"},
            },
            "strategy_policies": {
                t32_pol["strategy_id"]: t32_pol,
                rev_pol["strategy_id"]: rev_pol,
            },
        }

        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "pit.sqlite3"
            conn = sqlite3.connect(str(db))
            conn.executescript(
                """
                CREATE TABLE symbols_meta (
                    symbol TEXT PRIMARY KEY, name TEXT, market TEXT, sector_name TEXT,
                    is_delisted INT DEFAULT 0, ever_managed INT DEFAULT 0
                );
                CREATE TABLE daily_ohlcv (
                    day TEXT, symbol TEXT, open REAL, high REAL, low REAL, close REAL,
                    adj_open REAL, adj_high REAL, adj_low REAL, adj_close REAL,
                    volume INT, turnover_krw REAL, state TEXT DEFAULT 'traded'
                );
                CREATE TABLE index_ohlcv (day TEXT, index_code TEXT, close REAL);
                CREATE TABLE ml_rank_scores (
                    day TEXT, symbol TEXT, score REAL, percentile REAL, decile INT,
                    overheated_warn INT, model_version TEXT
                );
                """
            )
            syms = [
                ("000001", "HOLD_LOW", 12.0, 1),
                ("000002", "DUAL_LOW_ML", 18.0, 1),      # T32 passes, REV vetoed!
                ("000003", "REV_ONLY_LOW", 10.0, 1),     # REV vetoed!
                ("000004", "REV_HI_1", 92.0, 0),
                ("000005", "REV_HI_2", 88.0, 0),
                ("000006", "REV_HI_3", 84.0, 0),         # cut by REV quota=2!
                ("000007", "T32_HI", 70.0, 0),
            ]
            for sym, nm, pct, warn in syms:
                conn.execute("INSERT INTO symbols_meta VALUES (?,?,'KOSPI','전기·전자',0,0)", (sym, nm))
                for d in ("2026-12-28", "2026-12-29"):
                    conn.execute(
                        "INSERT INTO daily_ohlcv VALUES (?,?,10000,10200,9900,10100,10000,10200,9900,10100,100000,50000000000,'traded')",
                        (d, sym),
                    )
                conn.execute(
                    "INSERT INTO ml_rank_scores VALUES ('2026-12-29',?,?,?,5,?,'lgbm_reg_v25')",
                    (sym, 0.1, pct, warn),
                )
            conn.commit()
            conn.close()

            pol_map = {
                "000001": [t32_pol],
                "000002": [t32_pol, rev_pol],
                "000003": [rev_pol],
                "000004": [rev_pol],
                "000005": [rev_pol],
                "000006": [rev_pol],
                "000007": [t32_pol],
            }

            class _FakeRes:
                def __init__(self, d):
                    self._d = d
                def to_dict(self):
                    return self._d

            def _fake_tec(sym, *_a, **_kw):
                ps = pol_map.get(sym, [])
                return _FakeRes({
                    "verdict": "PASS",
                    "evidence": {
                        "routing_promoted_ids": [p["strategy_id"] for p in ps],
                        "matched_strategy_policies": ps,
                        "mtf_3role": {"status": "ALIGNED", "higher_tf_weekly": "UP"},
                    },
                })

            with (
                patch.object(daily_scanner, "load_calibrated_registry", return_value=fake_reg),
                patch.object(daily_scanner, "analyze_market_regime_from_pit", return_value=_FakeRes({"verdict": "NEUTRAL"})),
                patch.object(daily_scanner, "analyze_symbol_fundamentals_from_pit", return_value=_FakeRes({"verdict": "PASS"})),
                patch.object(daily_scanner, "analyze_symbol_technicals_from_pit", side_effect=_fake_tec),
            ):
                scan = daily_scanner.scan_daily_universe("2026-12-29", held_symbols=["000001"], pit_db_path=db)

            prom_syms = [p["symbol"] for p in scan["promoted"]]
            # 000007 (T32, 1.0R), 000002 (T32 survives despite ML=18%, 1.0R), 000004 & 000005 (REV quota=2, 0.25R)
            self.assertEqual(prom_syms, ["000007", "000002", "000004", "000005"])
            self.assertNotIn("000003", prom_syms)
            self.assertNotIn("000006", prom_syms)
            # Attribution on ml_vetoed MUST name REV only (never T32)
            vetoed_pairs = sorted((v["symbol"], v["strategy_id"]) for v in scan["ml_vetoed"])
            self.assertEqual(
                vetoed_pairs,
                [
                    ("000002", rev_pol["strategy_id"]),
                    ("000003", rev_pol["strategy_id"]),
                ],
            )
            by_sym = {p["symbol"]: p for p in scan["promoted"]}
            self.assertEqual(by_sym["000002"]["primary_strategy_id"], t32_pol["strategy_id"])
            self.assertEqual(by_sym["000002"]["routing_risk_cap_r"], 1.0)
            self.assertEqual(by_sym["000004"]["routing_risk_cap_r"], 0.25)
            # Holdings unaffected
            self.assertEqual([h["symbol"] for h in scan["holdings"]], ["000001"])
            self.assertFalse(scan["order_authorized"])

    def test_new_strategies_zero_lookahead_and_p05_p06_pit_guards(self) -> None:
        bars = _synth_bars(150, mode="up")
        end = 130
        base = technical.evaluate_all_techniques(
            bars,
            end=end,
            context={
                "earnings_context": {"available": True, "rcept_dt": bars[end - 5]["date"], "earnings_positive": True},
                "sector_context": {
                    "available": True,
                    "sector_turnover_rank": 1,
                    "sector_ret_20d_pct": 5.0,
                    "leader_persists": True,
                    "sector_breadth_above_sma20": 0.70,
                    "symbol_rs_vs_ks11_20d_pct": 3.0,
                },
            },
        )
        mut = copy.deepcopy(bars)
        for i in range(end + 1, len(mut)):
            mut[i]["open"] *= 12.0
            mut[i]["high"] *= 15.0
            mut[i]["low"] = 100.0
            mut[i]["close"] *= 9.0
            mut[i]["volume"] *= 30.0
        after = technical.evaluate_all_techniques(
            mut,
            end=end,
            context={
                "earnings_context": {"available": True, "rcept_dt": bars[end - 5]["date"], "earnings_positive": True},
                "sector_context": {
                    "available": True,
                    "sector_turnover_rank": 1,
                    "sector_ret_20d_pct": 5.0,
                    "leader_persists": True,
                    "sector_breadth_above_sma20": 0.70,
                    "symbol_rs_vs_ks11_20d_pct": 3.0,
                },
            },
        )
        self.assertEqual(
            json.dumps(base, sort_keys=True, ensure_ascii=False),
            json.dumps(after, sort_keys=True, ensure_ascii=False),
        )
        self.assertEqual(base["catalog_size"], 38)
        self.assertIn("trend_overheat", base)

        # T35 overheat detection on parabolic spike
        spike = _synth_bars(40, mode="spike")
        oh = technical.detect_trend_overheat(spike, len(spike) - 1)
        self.assertTrue(oh["parabolic_overheat"])
        self.assertEqual(oh["accel_state"], "PARABOLIC_OVERHEAT")

        # P05 strictly excludes same-day (`rcept_dt == data_cutoff`) and future (`rcept_dt > data_cutoff`) filings
        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "pit.sqlite3"
            conn = sqlite3.connect(str(db))
            conn.row_factory = sqlite3.Row
            conn.execute(
                """CREATE TABLE financials_pit (
                    symbol TEXT, bsns_year INT, reprt_code TEXT, fs_div TEXT,
                    rcept_no TEXT, rcept_dt TEXT, revenue REAL, operating_profit REAL
                )"""
            )
            conn.executemany(
                "INSERT INTO financials_pit VALUES (?,?,?,?,?,?,?,?)",
                [
                    ("005930", 2025, "11011", "CFS", "202603100001", "2026-03-10", 1000, 100),
                    ("005930", 2026, "11011", "CFS", "202612200001", "2026-12-20", 1500, 200),
                    ("005930", 2026, "11012", "CFS", "202612290001", "2026-12-29", 9999, 9999),  # same-day!
                    ("005930", 2026, "11014", "CFS", "202701100001", "2027-01-10", 9999, 9999),  # future!
                ],
            )
            conn.commit()
            ev = pit_reader.load_earnings_events_as_of(conn, "005930", "2026-12-29", lookback_days=45)
            conn.close()
            self.assertTrue(ev["available"])
            self.assertEqual(ev["rcept_dt"], "2026-12-20")
            self.assertTrue(ev["earnings_positive"])
            self.assertEqual(ev["op_yoy_pct"], 100.0)

        # P06 missing sector fails safe to unavailable / False
        res_no_sec = technical.evaluate_all_techniques(
            bars,
            end=end,
            context={"sector_context": {"available": False, "reason": "sector_missing_or_spac"}},
        )
        self.assertFalse(res_no_sec["raw_signals"]["SWING_SECTOR_ROTATION"])

    def test_report_builder_tech_ko_matches_catalog_single_source(self) -> None:
        combined = {**technical.TECHNIQUE_CATALOG, **technical.COMPLEMENT_SWING_CATALOG}
        self.assertIn("SWING_IB2_PIVOT", technical.COMPLEMENT_SWING_CATALOG)
        self.assertEqual(len(technical.COMPLEMENT_SWING_CATALOG), 9)
        for tid, spec in combined.items():
            self.assertIn(tid, report_builder._TECH_KO, f"missing {tid} in _TECH_KO")
            self.assertEqual(report_builder._TECH_KO[tid], spec["name"], f"label drift for {tid}")
        # Verify T32 is NOT mislabeled as 전고점 재돌파
        self.assertIn("HH/HL", report_builder._TECH_KO["T32"])
        self.assertNotIn("전고점 재돌파", report_builder._TECH_KO["T32"])
        self.assertIn("IB2", report_builder._TECH_KO["SWING_IB2_PIVOT"])


if __name__ == "__main__":
    unittest.main()
