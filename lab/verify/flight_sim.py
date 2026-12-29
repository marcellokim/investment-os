"""L3 End-to-End 5-Trading-Day Production Flight Simulator & Chaos Fault Injector.

Drives real `mnf_prep -> mnf_operations -> mnf_observer -> mnf_gateway (AF_UNIX) ->
DeliveryQueue -> mnf_backup -> mnf_review -> telemetry` plus `rehearsal.run` SQLite chaos
in isolated temporary directories (`order_authorized: False`).
"""

from __future__ import annotations

from contextlib import ExitStack
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
import shutil
import socketserver
import sqlite3
from tempfile import TemporaryDirectory, mkdtemp
import threading
import time
from unittest.mock import patch

from runtime.ops import backup as mnf_backup
from runtime.ops import gateway as mnf_gateway
from runtime.ops import observer as mnf_observer
from runtime.ops.delivery import DeliveryQueue
from runtime.core import mnf_operations as mnf
from runtime.ops import mnf_prep
from runtime.core import mnf_review
from runtime.core import telemetry
from lab.scenarios import data as scenarios_data
from runtime.core import journal, order_ledger
from lab.scenarios import fixtures, rehearsal
from lab.scenarios.data import digest, read, write


def _weekday_dates(start_iso: str, count: int) -> list[str]:
    cur = date.fromisoformat(start_iso)
    out: list[str] = []
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _make_daily_series(days_iso: list[str], *, stock_close_fn, index_close_fn) -> tuple[str, str, list[dict]]:
    s_lines: list[str] = []
    i_lines: list[str] = []
    idx_bars: list[dict] = []
    for idx, d_iso in enumerate(days_iso):
        d_key = d_iso.replace("-", "")
        c_s = int(stock_close_fn(idx, d_iso))
        o_s = max(100, c_s - 200)
        h_s = max(o_s, c_s) + 400
        l_s = max(100, min(o_s, c_s) - 400)
        vol_s = 300_000 + idx * 2500
        s_lines.append(f"{d_key},{o_s},{h_s},{l_s},{c_s},{vol_s}")

        c_i = Decimal(str(index_close_fn(idx, d_iso)))
        o_i = c_i - Decimal("3.00")
        h_i = c_i + Decimal("6.00")
        l_i = max(Decimal("100.00"), c_i - Decimal("8.00"))
        vol_i = 1_500_000 + idx * 5000
        i_lines.append(f"{d_key},{o_i:.2f},{h_i:.2f},{l_i:.2f},{c_i:.2f},{vol_i}")
        idx_bars.append({
            "date": d_iso,
            "index_close": f"{c_i:.2f}",
            "turnover_provider_units": vol_i,
        })
    return "\n".join(s_lines) + "\n", "\n".join(i_lines) + "\n", idx_bars


class _SimClock:
    """Deterministic controllable KST clock patched across MNF runtime & ops modules."""

    def __init__(self, initial_iso: str) -> None:
        self.current = initial_iso
        self._stack = ExitStack()

    def now(self) -> str:
        return self.current

    def set(self, ts_iso: str) -> str:
        self.current = ts_iso
        return ts_iso

    def __enter__(self) -> "_SimClock":
        targets = (mnf, mnf_review, mnf_prep, mnf_observer, mnf_gateway, journal, scenarios_data)
        for mod in targets:
            self._stack.enter_context(patch.object(mod, "now", side_effect=self.now))
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._stack.close()


def run_l3_flight_sim() -> dict:
    """Simulate a 5-day campaign + chaos injections through real production modules."""
    started = time.perf_counter()
    checks: list[dict] = []
    failures: list[str] = []

    redline_order_authorized_false = True
    redline_no_open_fallback = True
    redline_no_stop_widening = True

    def _record(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "passed": ok, "detail": detail})
        if not ok:
            failures.append(f"{name}: {detail}")

    # Historical Mon-Fri week: 2026-11-02 .. 2026-11-06; history starts 90 weekdays earlier
    hist_days = _weekday_dates("2026-06-25", 95)
    week_days = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"]
    prior_friday = "2026-10-30"
    all_hist_upto_thu = [d for d in hist_days if d <= "2026-11-05"]
    if all_hist_upto_thu[-1] != "2026-11-05":
        all_hist_upto_thu = [d for d in hist_days if d < "2026-11-02"] + week_days[:-1]

    def _stock_close(idx: int, d_iso: str) -> int:
        if d_iso == "2026-11-05":
            return 66000  # Breaches prior close protection <= 68000 for Day 5 pre-open reconciliation!
        return 62000 + idx * 120

    def _index_close(idx: int, _d_iso: str) -> str:
        return f"{Decimal('2500.00') + Decimal(idx) * Decimal('2.50'):.2f}"

    stock_csv, index_csv, idx_bars_full = _make_daily_series(
        all_hist_upto_thu, stock_close_fn=_stock_close, index_close_fn=_index_close
    )

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        store = root / "fwd"
        store.mkdir(parents=True, mode=0o700)

        cal_sessions = []
        prev_map = {
            "2026-11-02": "2026-10-30",
            "2026-11-03": "2026-11-02",
            "2026-11-04": "2026-11-03",
            "2026-11-05": "2026-11-04",
            "2026-11-06": "2026-11-05",
        }
        for d_iso in week_days:
            prev = prev_map[d_iso]
            cal_sessions.append({
                "date": d_iso,
                "previous_close": f"{prev}T15:30:00+09:00",
                "open": f"{d_iso}T09:00:00+09:00",
                "close": f"{d_iso}T15:30:00+09:00",
            })
        calendar_obj = {"source": "sim-krx-calendar", "holidays": [], "sessions": cal_sessions}
        cal_path = root / "calendar.json"
        write(cal_path, calendar_obj)

        # Mutable market state controlled by simulation per day/slot
        market_state = {
            "through": prior_friday,
            "omit_open_krw": False,
            "halted": False,
            "exclusions": [],
            "ntp_backjump_once": False,
            "stock_price": 72500,
            "cand_price": 101500,
        }

        sock_dir = Path(mkdtemp(prefix="invos-sim-", dir="/tmp"))
        sock_path = sock_dir / "gw.sock"

        with _SimClock("2026-10-30T17:30:00+09:00") as clk:
            def _fetch(query: dict) -> dict:
                op = query.get("op")
                if op == "index_daily":
                    through = query.get("through", market_state["through"])
                    bars = [b for b in idx_bars_full if b["date"] <= through]
                    if not bars:
                        bars = idx_bars_full[:60]
                    return {"status": "ok", "bars": bars[-60:], "fetched_at_utc": "2026-11-02T00:00:00+00:00"}
                if op == "index_snapshot":
                    return {
                        "status": "ok",
                        "finality": "unverified_snapshot",
                        "index_level": "2625.00",
                        "change_pct": "0.65",
                        "advancing": 520,
                        "declining": 310,
                        "unchanged": 80,
                        "turnover_provider_units": 9_500_000,
                        "fetched_at_utc": "2026-11-02T01:00:00+00:00",
                    }
                if op == "recent_history":
                    sym = query.get("symbol", "005930")
                    through = query.get("through", market_state["through"])
                    t_key = through.replace("-", "")
                    s_lines = [ln for ln in stock_csv.splitlines() if ln.split(",")[0] <= t_key]
                    i_lines = [ln for ln in index_csv.splitlines() if ln.split(",")[0] <= t_key]
                    return {
                        "status": "ok",
                        "symbol": sym,
                        "stock_csv": "\n".join(s_lines) + "\n",
                        "kospi_csv": "\n".join(i_lines) + "\n",
                        "fetched_at_utc": "2026-11-02T00:00:00+00:00",
                    }
                if op == "asking_price":
                    return {
                        "status": "ok",
                        "finality": "unverified_snapshot",
                        "best_ask_krw": 101500,
                        "best_bid_krw": 101400,
                        "spread_krw": 100,
                        "spread_bps": "9.86",
                        "top5_ask_value_krw": 850_000_000,
                        "top5_bid_value_krw": 920_000_000,
                        "vi_cls_code": "0",
                    }
                if op == "quote":
                    sym = query.get("symbol", "005930")
                    if market_state["ntp_backjump_once"]:
                        market_state["ntp_backjump_once"] = False
                        # Simulate WSL NTP clock stepping backward 2 minutes mid-collection
                        cur_dt = mnf.timestamp(clk.current)
                        clk.set((cur_dt - timedelta(minutes=2)).isoformat())
                    px = market_state["stock_price"] if sym == "005930" else market_state["cand_price"]
                    reply = {
                        "status": "ok",
                        "symbol": sym,
                        "price_krw": px,
                        "high_krw": px + 500,
                        "low_krw": px - 500,
                        "volume": 500_000,
                        "turnover_krw": px * 500_000,
                        "tick_size_krw": 100,
                        "trading_state": "halted" if (market_state["halted"] and sym == "005930") else "traded",
                        "forced_exclusions": list(market_state["exclusions"]) if sym == "005930" else [],
                    }
                    if not market_state["omit_open_krw"]:
                        reply["open_krw"] = px
                    return reply
                return {"status": "error", "error": f"unsupported_op:{op}"}

            # Freeze scenario markdown references once on 2026-10-30
            hold_doc = store / "hold.md"
            hold_doc2 = store / "hold2.md"
            hold_doc3 = store / "hold3.md"
            hold_doc4 = store / "hold4.md"
            cand_doc = store / "cand.md"
            obs_doc = store / "obs.md"
            for doc_p, txt in (
                (hold_doc, "# hold-v1\n\nswing hold manual_required\n"),
                (hold_doc2, "# hold-v2\n\nswing hold open basis manual_required\n"),
                (hold_doc3, "# hold-v3\n\nswing hold restored last basis manual_required\n"),
                (hold_doc4, "# hold-v4\n\nswing hold attempted loosen manual_required\n"),
                (cand_doc, "# cand-v1\n\nswing entry manual_required\n"),
                (obs_doc, "# obs-v1\n\nobserve manual_required\n"),
            ):
                doc_p.write_text(txt, encoding="utf-8")
            j_hold = journal.freeze(store, "hold", 1, hold_doc, "2026-11-20T15:30:00+09:00")
            j_hold2 = journal.freeze(store, "hold", 2, hold_doc2, "2026-11-20T15:30:00+09:00")
            j_hold3 = journal.freeze(store, "hold", 3, hold_doc3, "2026-11-20T15:30:00+09:00")
            j_hold4 = journal.freeze(store, "hold", 4, hold_doc4, "2026-11-20T15:30:00+09:00")
            j_cand = journal.freeze(store, "cand", 1, cand_doc, "2026-11-20T15:30:00+09:00")
            j_obs = journal.freeze(store, "obs", 1, obs_doc, "2026-11-20T15:30:00+09:00")

            ref_hold = {"id": "hold", "version": 1, "plan_sha256": j_hold["plan_sha256"]}
            ref_hold2 = {"id": "hold", "version": 2, "plan_sha256": j_hold2["plan_sha256"]}
            ref_hold3 = {"id": "hold", "version": 3, "plan_sha256": j_hold3["plan_sha256"]}
            ref_hold4 = {"id": "hold", "version": 4, "plan_sha256": j_hold4["plan_sha256"]}
            ref_cand = {"id": "cand", "version": 1, "plan_sha256": j_cand["plan_sha256"]}
            ref_obs = {"id": "obs", "version": 1, "plan_sha256": j_obs["plan_sha256"]}

            # Start real AF_UNIX mnf_gateway server on short sock_path
            identity = {"user_id": "123456789", "chat_id": "123456789"}
            gw = socketserver.UnixStreamServer(str(sock_path), mnf_gateway.Handler)
            gw.runtime = mnf_gateway.Runtime(store, identity, calendar=cal_path)
            gw_thread = threading.Thread(target=gw.serve_forever, daemon=True)
            gw_thread.start()

            try:
                # ── DAY 1 (2026-11-02): prep -> draft -> freeze(forward) -> 10m observer -> gateway -> DeliveryQueue
                clk.set("2026-11-02T08:15:00+09:00")
                survey1 = mnf_prep.market_survey(_fetch, through_date=prior_friday, sectors=["0013"], include_intraday=False, clock=clk.now)
                screen1 = mnf_prep.screen_symbols(_fetch, ["005930", "000660"], through_date=prior_friday, include_orderbook=True, clock=clk.now)
                mnf_prep.save_prep_artifact(store, "2026-11-02", "survey", survey1)
                mnf_prep.save_prep_artifact(store, "2026-11-02", "screen", screen1)

                draft1 = mnf_prep.draft_plan_from_spec({
                    "mode": "forward",
                    "session_info": cal_sessions[0] | {"venue": "KRX", "source": "sim-krx-calendar"},
                    "market": {"grade": "A", "permission": "allowed", "groups": ["전기·전자"], "context": "상승 추세"},
                    "sectors": "전기·전자 상대강도 우위",
                    "holdings": [{
                        "symbol": "005930",
                        "scenario": ref_hold,
                        "group": "전기·전자",
                        "quantity": 10,
                        "entry_date": "2026-10-28",
                        "initial_r_krw": "50000",
                        "state": "maintain",
                        "thesis": "주도주 추세 유지",
                        "invalidation": "68000 종가 이탈",
                        "conditions": [
                            {"basis": "last", "op": "le", "price": 70000, "action": "watch", "reason": "장중 1차 경계"},
                            {"basis": "close", "op": "le", "price": 68000, "action": "exit", "reason": "종가 구조 이탈"},
                        ],
                    }],
                    "candidate": {
                        "symbol": "000660",
                        "scenario": ref_cand,
                        "group": "전기·전자",
                        "reason": "돌파 후보",
                        "next_check": "09:10 안착 확인",
                        "liquidity": "상위",
                        "structure": "정배열",
                        "location": "전고점 직전",
                        "flow": "외국인 순매수",
                        "event_risk": "없음",
                    },
                    "observe": [{
                        "symbol": "035420",
                        "scenario": ref_obs,
                        "group": "IT 서비스",
                        "reason": "관찰 대기",
                        "next_check": "장후 재검토",
                        "requires_attention": True,
                    }],
                    "entry_params": {
                        "hypothesis": "전고점 돌파",
                        "invalidation": "98000 이탈",
                        "manual_required": False,
                        "first_check_at": "2026-11-02T09:10:00+09:00",
                        "expires_at": "2026-11-02T14:30:00+09:00",
                        "branches": {"expected": "분할 확인", "stronger": "상한 준수", "different": "보류"},
                    },
                    "risk_spec": {
                        "trigger": "100000",
                        "cap": "103000",
                        "protect": "96000",
                        "target": "115000",
                        "stress_exit": "94000",
                        "cost_per_unit": "200",
                        "risk_budget": "200000",
                        "max_position_value": "2000000",
                        "max_total_exposure": "5000000",
                    },
                    "monitoring": {"interval_minutes": 10, "afternoon_risk_at": "14:30", "overnight_risk_at": "15:20"},
                    "evidence": {"source": "sim-prep", "at": "2026-10-30T18:00:00+09:00", "available_at": "2026-10-30T18:00:00+09:00", "finality": "final"},
                }, clock=clk.now)
                mnf_prep.save_prep_artifact(store, "2026-11-02", "draft", draft1)
                if draft1.get("order_authorized") is not False:
                    redline_order_authorized_false = False

                book1 = mnf.freeze(store, draft1["plan"])
                if book1.get("order_authorized") is not False:
                    redline_order_authorized_false = False

                # Step through every planned Day 1 slot (+1m inside 5m deadline)
                base_slots = {
                    "pre_open": mnf.timestamp("2026-11-02T08:50:00+09:00"),
                    "intraday": mnf.timestamp("2026-11-02T10:00:00+09:00"),
                    "post_close": mnf.timestamp("2026-11-02T15:45:00+09:00"),
                }
                slots_d1 = mnf_observer._plan_slots(store, cal_sessions[0] | {"venue": "KRX"}, base_slots, intraday_interval_minutes=10)
                slot_names_d1 = [name for name, _, _ in slots_d1]
                for _sname, _phase, open_ts in slots_d1:
                    clk.set((open_ts + timedelta(minutes=1)).isoformat())
                    mnf_observer.tick(store, calendar_obj, _fetch, clock=clk.now, chat_id="123456789", intraday_interval_minutes=10)

                # Exercise real AF_UNIX mnf_gateway RPCs for Day 1
                clk.set("2026-11-02T16:00:00+09:00")
                gw_prep = mnf_gateway.call(sock_path, {**identity, "op": "prep", "day": "2026-11-02"})
                gw_day = mnf_gateway.call(sock_path, {**identity, "op": "day", "day": "2026-11-02"})
                gw_home = mnf_gateway.call(sock_path, {**identity, "op": "home", "day": "2026-11-02"})
                gw_claim = mnf_gateway.call(sock_path, {"op": "delivery_claim"})
                claimed_id = gw_claim["result"]["id"]
                gw_fin = mnf_gateway.call(sock_path, {
                    "op": "delivery_finish",
                    "key": claimed_id,
                    "attempt": gw_claim["result"]["attempt"],
                    "status": "sent",
                    "message_id": 9001,
                })
                if any(r["result"].get("order_authorized") is True for r in (gw_prep, gw_day, gw_home) if isinstance(r.get("result"), dict)):
                    redline_order_authorized_false = False

                # Finalize Day 1 process review
                clk.set("2026-11-02T18:05:00+09:00")
                mnf.record(store, "2026-11-02", "post_close", {
                    **{k: "Day1 복기 완료" for k in mnf.POST_CLOSE},
                    "evidence": {"source": "sim-cio-review", "at": "2026-11-02T18:00:00+09:00", "available_at": "2026-11-02T18:00:00+09:00", "finality": "final"},
                    "checks": {"005930": {"venue": "KRX", "basis": "close", "state": "traded", "price": 72500}},
                    "held_decisions": {"005930": {"thesis": "intact", "decision": "maintain", "reason": "정상 유지"}},
                    "actions": [{"symbol": "000660", "reported_action": "계획대로 진입 조건 충족 확인", "reason": "정상", "adherence": "followed", "error_codes": []}],
                    "metrics": {"minutes": 12, "missed_checks": 0, "intraday_interventions": 0, "plan_deviations": 0},
                })
                _record(
                    "d1_full_prep_freeze_10m_observer_gateway_delivery",
                    gw_prep["ok"] and gw_day["ok"] and gw_home["ok"] and gw_fin["result"] == "sent"
                    and "afternoon_risk" in slot_names_d1 and "overnight_risk" in slot_names_d1
                    and len(slot_names_d1) >= 35 and gw_day["result"]["intraday_count"] >= 30,
                    f"slots={len(slot_names_d1)} intraday_cnt={gw_day.get('result', {}).get('intraday_count')}",
                )

                # ── DAY 2 (2026-11-03): missing open_krw (no last fallback!), NTP backjump, stale expiry alert stays visible
                market_state["through"] = "2026-11-02"
                clk.set("2026-11-03T08:30:00+09:00")
                plan_d2 = {
                    "mode": "forward",
                    "session": cal_sessions[1] | {"venue": "KRX", "source": "sim-krx-calendar"},
                    "evidence": {"source": "sim-prep", "at": "2026-11-02T18:30:00+09:00", "available_at": "2026-11-02T18:30:00+09:00", "finality": "final"},
                    "prepared_by": "sim-cio",
                    "market": {"grade": "B", "permission": "selective", "groups": ["전기·전자"], "context": "선별 장세"},
                    "sectors": "전기·전자",
                    "holdings": [{
                        "symbol": "005930",
                        "scenario": ref_hold2,
                        "group": "전기·전자",
                        "thesis": "유지",
                        "invalidation": "68000 종가 이탈",
                        "conditions": [
                            {"basis": "open", "op": "le", "price": 71000, "action": "watch", "reason": "시초 갭 이탈 확인"},
                            {"basis": "close", "op": "le", "price": 68000, "action": "exit", "reason": "종가 이탈"},
                        ],
                    }],
                    "candidates": [],
                    "watchlist_limit": 1,
                    "prohibitions": ["추격 금지"],
                    "entry": None,
                    "no_entry_reason": "Day2 시초 결측/카오스 검증일",
                    "monitoring": {"interval_minutes": 60},
                }
                mnf.freeze(store, plan_d2)
                clk.set("2026-11-03T08:51:00+09:00")
                mnf_observer.tick(store, calendar_obj, _fetch, clock=clk.now, chat_id="123456789", intraday_interval_minutes=60)
                # open_gap at 09:01 with omit_open_krw=True
                market_state["omit_open_krw"] = True
                clk.set("2026-11-03T09:01:00+09:00")
                mnf_observer.tick(store, calendar_obj, _fetch, clock=clk.now, chat_id="123456789", intraday_interval_minutes=60)
                clk.set("2026-11-03T09:02:00+09:00")
                open_gap_day = mnf.day_view(store, "2026-11-03", at="2026-11-03T09:02:00+09:00")
                gap_rec = open_gap_day["intraday"][-1]["record"]["value"]
                gap_check = gap_rec["checks"]["005930"]
                gap_excs = [e["kind"] for e in gap_rec["exceptions"]]
                if gap_check["price"] is not None or gap_check["state"] != "missing" or "open_missing" not in gap_excs:
                    redline_no_open_fallback = False

                # 10:01 intraday with NTP backward clock jump (-2m) & later fresh_until expiry check
                market_state["omit_open_krw"] = False
                market_state["ntp_backjump_once"] = True
                clk.set("2026-11-03T10:01:00+09:00")
                mnf_observer.tick(store, calendar_obj, _fetch, clock=clk.now, chat_id="123456789", intraday_interval_minutes=60)
                # Advance past 1h fresh_until (with interval=60, fresh_until = 10:01+60m = 11:01 -> check at 11:05, wait tick misses at 11:05 only if no new slot; enqueue directly checks stale preservation!)
                clk.set("2026-11-03T11:05:00+09:00")
                q_d2 = DeliveryQueue(store / "delivery.sqlite3")
                mnf_observer.enqueue_notices(q_d2, store, "123456789", "2026-11-03", [], clk.now(), mnf.timestamp("2026-11-03T15:30:00+09:00"))
                clk.set("2026-11-03T16:35:00+09:00")
                mnf.record(store, "2026-11-03", "post_close", {
                    **{k: "Day2 복기" for k in mnf.POST_CLOSE},
                    "evidence": {"source": "sim-cio-review", "at": "2026-11-03T16:30:00+09:00", "available_at": "2026-11-03T16:30:00+09:00", "finality": "final"},
                    "checks": {"005930": {"venue": "KRX", "basis": "close", "state": "traded", "price": 71500}},
                    "held_decisions": {"005930": {"thesis": "intact", "decision": "maintain", "reason": "시초 결측 복구 확인"}},
                    "actions": [{"symbol": "005930", "reported_action": "결측 경보 확인 후 대기", "reason": "정상", "adherence": "followed", "error_codes": []}],
                    "metrics": {"minutes": 10, "missed_checks": 0, "intraday_interventions": 0, "plan_deviations": 0},
                })
                _record(
                    "d2_open_missing_no_last_fallback_ntp_backjump",
                    gap_check["state"] == "missing" and gap_check["price"] is None and "open_missing" in gap_excs,
                    f"gap_check={gap_check} excs={gap_excs}",
                )

                # ── DAY 3 (2026-11-04): halted + forced_exclusions warning + stop-loosening freeze REJECTION
                market_state["through"] = "2026-11-03"
                clk.set("2026-11-04T08:30:00+09:00")
                plan_d3 = {
                    **plan_d2,
                    "session": cal_sessions[2] | {"venue": "KRX", "source": "sim-krx-calendar"},
                    "evidence": {"source": "sim-prep", "at": "2026-11-03T18:30:00+09:00", "available_at": "2026-11-03T18:30:00+09:00", "finality": "final"},
                    "holdings": [{
                        "symbol": "005930",
                        "scenario": ref_hold3,
                        "group": "전기·전자",
                        "thesis": "유지",
                        "invalidation": "68000 종가 이탈",
                        "conditions": [
                            {"basis": "last", "op": "le", "price": 70000, "action": "watch", "reason": "장중 경계"},
                            {"basis": "close", "op": "le", "price": 68000, "action": "exit", "reason": "종가 이탈"},
                        ],
                    }],
                    "no_entry_reason": "Day3 거래정지·경고·래칫 테스트",
                }
                mnf.freeze(store, plan_d3)
                market_state["halted"] = True
                market_state["exclusions"] = ["market_warning"]
                clk.set("2026-11-04T08:51:00+09:00")
                mnf_observer.tick(store, calendar_obj, _fetch, clock=clk.now, chat_id="123456789", intraday_interval_minutes=60)
                clk.set("2026-11-04T10:01:00+09:00")
                mnf_observer.tick(store, calendar_obj, _fetch, clock=clk.now, chat_id="123456789", intraday_interval_minutes=60)
                clk.set("2026-11-04T10:02:00+09:00")
                view_d3 = mnf.day_view(store, "2026-11-04", at="2026-11-04T10:02:00+09:00")
                prot_d3 = view_d3["intraday"][-1]["held_protection"][0]["status"]
                excs_d3 = [e["kind"] for e in view_d3["intraday"][-1]["record"]["value"]["exceptions"]]
                market_state["halted"] = False
                market_state["exclusions"] = []

                clk.set("2026-11-04T16:30:00+09:00")
                mnf.record(store, "2026-11-04", "post_close", {
                    **{k: "Day3 복기" for k in mnf.POST_CLOSE},
                    "evidence": {"source": "sim-cio-review", "at": "2026-11-04T16:15:00+09:00", "available_at": "2026-11-04T16:15:00+09:00", "finality": "final"},
                    "checks": {"005930": {"venue": "KRX", "basis": "close", "state": "traded", "price": 71000}},
                    "held_decisions": {"005930": {"thesis": "weakening", "decision": "watch", "reason": "거래정지 해제 대기"}},
                    "actions": [{"symbol": "005930", "reported_action": "거래정지 상태 기록", "reason": "수동 확인", "adherence": "followed", "error_codes": []}],
                    "metrics": {"minutes": 15, "missed_checks": 0, "intraday_interventions": 0, "plan_deviations": 0},
                })

                # Attempt to freeze Day 4 loosening close stop (68000 -> 63000) even with a new scenario version & NO new_structural_support -> MUST raise ValueError!
                clk.set("2026-11-05T08:15:00+09:00")
                loosened_blocked = False
                try:
                    mnf.freeze(store, {
                        **plan_d3,
                        "session": cal_sessions[3] | {"venue": "KRX", "source": "sim-krx-calendar"},
                        "evidence": {"source": "sim-prep", "at": "2026-11-04T18:30:00+09:00", "available_at": "2026-11-04T18:30:00+09:00", "finality": "final"},
                        "holdings": [{
                            **plan_d3["holdings"][0],
                            "scenario": ref_hold4,
                            "conditions": [{"basis": "close", "op": "le", "price": 63000, "action": "exit", "reason": "완화 시도"}],
                        }],
                    })
                except ValueError:
                    loosened_blocked = True
                if not loosened_blocked:
                    redline_no_stop_widening = False
                _record(
                    "d3_halted_warning_and_ratchet_blocks_loosening",
                    prot_d3 == "halted" and "market_warning" in excs_d3 and loosened_blocked,
                    f"prot={prot_d3} excs={excs_d3} ratchet_blocked={loosened_blocked}",
                )

                # ── DAY 4 (2026-11-05): stop_today & permission downgrade blocks new entry cleanly + backup + SQLite rehearsal chaos
                market_state["through"] = "2026-11-04"
                plan_d4 = {
                    **draft1["plan"],
                    "holdings": plan_d3["holdings"],
                    "session": cal_sessions[3] | {"venue": "KRX", "source": "sim-krx-calendar"},
                    "evidence": {"source": "sim-prep", "at": "2026-11-04T18:30:00+09:00", "available_at": "2026-11-04T18:30:00+09:00", "finality": "final"},
                    "entry": {
                        **draft1["plan"]["entry"],
                        "first_check_at": "2026-11-05T09:10:00+09:00",
                        "expires_at": "2026-11-05T14:30:00+09:00",
                    },
                }
                mnf.freeze(store, plan_d4)
                clk.set("2026-11-05T08:51:00+09:00")
                mnf_observer.tick(store, calendar_obj, _fetch, clock=clk.now, chat_id="123456789", intraday_interval_minutes=60)
                clk.set("2026-11-05T09:11:00+09:00")
                mnf_observer.tick(store, calendar_obj, _fetch, clock=clk.now, chat_id="123456789", intraday_interval_minutes=60)
                clk.set("2026-11-05T10:35:00+09:00")
                mnf.record(store, "2026-11-05", "intraday", {
                    "evidence": {"source": "sim-account-cb", "at": "2026-11-05T10:25:00+09:00", "available_at": "2026-11-05T10:25:00+09:00", "finality": "final", "fresh_until": "2026-11-05T11:30:00+09:00"},
                    "checkpoint": "holding_structure",
                    "permission": "denied",
                    "stop_today": True,
                    "checks": {"005930": {"venue": "KRX", "basis": "last", "state": "traded", "price": 72500}},
                    "exceptions": [{"kind": "daily_loss_circuit_breaker", "scope": "market", "material": True, "alarm_class": "account", "reason": "일일 손실 한도 도달"}],
                    "user_checked": False,
                })
                view_d4 = mnf.day_view(store, "2026-11-05", at="2026-11-05T10:35:00+09:00")
                gw_d4 = mnf_gateway.stage_view(view_d4)
                clk.set("2026-11-05T16:30:00+09:00")
                mnf.record(store, "2026-11-05", "post_close", {
                    **{k: "Day4 복기" for k in mnf.POST_CLOSE},
                    "evidence": {"source": "sim-cio-review", "at": "2026-11-05T16:15:00+09:00", "available_at": "2026-11-05T16:15:00+09:00", "finality": "final"},
                    "checks": {"005930": {"venue": "KRX", "basis": "close", "state": "traded", "price": 66000}},
                    "held_decisions": {"005930": {"thesis": "invalidated", "decision": "exit", "reason": "종가 66000 <= 68000"}},
                    "actions": [{"symbol": "000660", "reported_action": "stop_today 후 신규 차단 준수", "reason": "정상", "adherence": "followed", "error_codes": []}],
                    "metrics": {"minutes": 14, "missed_checks": 0, "intraday_interventions": 0, "plan_deviations": 0},
                })
                # Atomic runtime.ops.backup backup + SQLite integrity verification
                backup_dir = root / "backup_fwd"
                mnf_backup.backup(store, backup_dir)
                with sqlite3.connect((backup_dir / "delivery.sqlite3").as_uri() + "?mode=ro", uri=True) as bdb:
                    b_integrity = bdb.execute("PRAGMA integrity_check").fetchone()

                # Synthetic SQLite rehearsal chaos (timeout after accept -> partial fill + cancel -> backup/restore)
                reh_store = root / "rehearsal_store"
                reh_res = rehearsal.run(reh_store, fixtures.worker())
                reh_restored = root / "rehearsal_restored"
                rehearsal.backup(reh_store, reh_res["rehearsal_id"], reh_restored)
                reh_rerun = rehearsal.run(reh_restored, fixtures.worker())

                _record(
                    "d4_stop_today_independent_protection_backup_rehearsal_chaos",
                    gw_d4["stop_today"] is True
                    and view_d4["entry"]["status"] == "new_risk_blocked"
                    and view_d4["intraday"][-1]["held_protection"][0]["status"] == "conditions_unmet"
                    and b_integrity == ("ok",)
                    and reh_res["ledger"]["positions"] == {"005930": 0}
                    and reh_rerun == reh_res,
                    f"stop_today={gw_d4['stop_today']} entry={view_d4['entry']['status']}",
                )

                # ── DAY 5 (2026-11-06): next-day pre_open confirmed close reconciliation + dual-blind weekly review + telemetry
                market_state["through"] = "2026-11-05"
                clk.set("2026-11-06T08:15:00+09:00")
                plan_d5 = {
                    **plan_d2,
                    "session": cal_sessions[4] | {"venue": "KRX", "source": "sim-krx-calendar"},
                    "evidence": {"source": "sim-prep", "at": "2026-11-05T18:30:00+09:00", "available_at": "2026-11-05T18:30:00+09:00", "finality": "final"},
                    "holdings": [],
                    "closed_holdings": {"005930": {"source": "2026-11-05 종가 이탈 청산", "reason": "계획 청산 완료"}},
                    "no_entry_reason": "청산 완료 후 현금 대기",
                }
                mnf.freeze(store, plan_d5)
                clk.set("2026-11-06T08:51:00+09:00")
                mnf_observer.tick(store, calendar_obj, _fetch, clock=clk.now, chat_id="123456789", intraday_interval_minutes=60)
                clk.set("2026-11-06T08:52:00+09:00")
                pre_d5 = mnf.briefing(store, "2026-11-06", at="2026-11-06T08:52:00+09:00")
                pre_d5_excs = [e["kind"] for e in pre_d5["changes"]["exceptions"]]

                # Check Day 4's auto-recorded outcome with confirmed_close_protection!
                d4_revealed = mnf.day_view(store, "2026-11-05", at="2026-11-06T08:52:00+09:00", reveal=True)
                conf_prot = d4_revealed.get("confirmed_close_protection") or []

                # Complete Day 5 post_close & outcomes (plus counterfactuals)
                clk.set("2026-11-06T16:30:00+09:00")
                mnf.record(store, "2026-11-06", "post_close", {
                    **{k: "Day5 마감" for k in mnf.POST_CLOSE},
                    "evidence": {"source": "sim-cio-review", "at": "2026-11-06T16:15:00+09:00", "available_at": "2026-11-06T16:15:00+09:00", "finality": "final"},
                    "checks": {},
                    "held_decisions": {},
                    "actions": [{"symbol": "000660", "reported_action": "현금 대기 유지", "reason": "원칙 준수", "adherence": "followed", "error_codes": []}],
                    "metrics": {"minutes": 8, "missed_checks": 0, "intraday_interventions": 0, "plan_deviations": 0},
                })
                mnf.record(store, "2026-11-02", "outcome", {
                    "evidence": {"source": "sim-out", "at": "2026-11-02T16:20:00+09:00", "available_at": "2026-11-06T16:20:00+09:00", "finality": "final"},
                    "summary": "주간 거래 1호 + 차단 반사실",
                    "r_multiple": "1.60",
                    "blocked_candidates": [
                        {"symbol": "035420", "hypothetical_r": "-1.20"},
                        {"symbol": "051910", "hypothetical_r": "0.40"},
                    ],
                })

                clk.set("2026-11-06T17:05:00+09:00")
                blind_wk = mnf_review.analyze_week(store, "2026-11-02", at="2026-11-06T17:00:00+09:00", reveal_outcomes=False)
                rev_wk = mnf_review.analyze_week(store, "2026-11-02", at="2026-11-06T17:00:00+09:00", reveal_outcomes=True)
                kpis = telemetry.compute_operational_kpis(store, chat_id="123456789")
                if any(x.get("order_authorized") is not False for x in (pre_d5, d4_revealed, blind_wk, rev_wk, kpis)):
                    redline_order_authorized_false = False

                _record(
                    "d5_confirmed_close_reconcile_weekly_dual_blind_and_telemetry",
                    "confirmed_close_protection_met" in pre_d5_excs
                    and bool(conf_prot)
                    and conf_prot[0]["status"] == "condition_met"
                    and blind_wk["two_by_two"]["blind"] is True
                    and rev_wk["two_by_two"]["matrix"]["followed_positive"] >= 1
                    and kpis["sessions_total"] == 5
                    and kpis["reviewed_sessions"] == 5
                    and kpis["blocked_trade_counterfactual"]["saved_loss_r"] == "1.20",
                    f"pre_excs={pre_d5_excs} kpi_sessions={kpis['sessions_total']}",
                )
            finally:
                gw.shutdown()
                gw.server_close()
                shutil.rmtree(sock_dir, ignore_errors=True)

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    return {
        "layer": "L3_flight_sim",
        "status": "PASS" if not failures else "FAIL",
        "checks_run": len(checks),
        "checks_passed": sum(1 for c in checks if c["passed"]),
        "checks": checks,
        "failures": failures,
        "redlines": {
            "all_outputs_order_authorized_false": redline_order_authorized_false,
            "no_open_missing_fallback_to_last": redline_no_open_fallback,
            "no_protection_widening_without_support": redline_no_stop_widening,
        },
        "elapsed_ms": elapsed_ms,
        "order_authorized": False,
    }
