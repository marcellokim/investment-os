"""Weekday post-close PIT daily updater (`daily_ohlcv`, `index_ohlcv`, Top-300 `investor_flow_pit`, ML scores).

Pure Python 3.12 stdlib (`order_authorized: False`). Zero `lab/` imports.
Runs idempotently after market close (`16:05 KST` Mon-Fri) so future delisted
stocks retain full investor flow history without survivorship bias.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Any, Callable
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from runtime.analysis.pit_reader import DEFAULT_PIT_DB
from runtime.broker import ipc as _ipc
from runtime.broker.kis_exec_service import ADDRESS as EXEC_SOCKET
from runtime.broker.kis_market_service import ADDRESS as MARKET_SOCKET
from runtime.core.common import now, read, session
from runtime.ops import ingest as mnf_ingest
from runtime.ops import inputs as mnf_inputs
from runtime.ops import ml_ranker_bridge, ux_state

SEOUL = ZoneInfo("Asia/Seoul")
DEFAULT_DAILY_STORE = Path(__file__).resolve().parents[2] / ".local" / "daily"
_SYMBOL_RE = re.compile(r"[0-9]{6}")


def _extract_symbol(row: dict[str, Any]) -> str | None:
    for key in ("ISU_SRT_CD", "ISU_CD"):
        raw = row.get(key)
        if not isinstance(raw, str):
            continue
        raw = raw.strip()
        if _SYMBOL_RE.fullmatch(raw):
            return raw
        if len(raw) == 12 and _SYMBOL_RE.fullmatch(raw[3:9]):
            return raw[3:9]
    return None


def _parse_num(raw: Any) -> float | None:
    if raw in (None, "", "-", "N/A"):
        return None
    cleaned = str(raw).replace(",", "").strip()
    if not cleaned:
        return None
    try:
        val = float(cleaned)
    except ValueError:
        return None
    return val if val == val and abs(val) != float("inf") else None


def _parse_int(raw: Any) -> int | None:
    num = _parse_num(raw)
    return int(round(num)) if num is not None else None


def _krx_row_to_tuple(day_iso: str, market: str, row: dict[str, Any]) -> tuple | None:
    sym = _extract_symbol(row)
    if not sym:
        return None
    op = _parse_num(row.get("TDD_OPNPRC"))
    hi = _parse_num(row.get("TDD_HGPRC"))
    lo = _parse_num(row.get("TDD_LWPRC"))
    cl = _parse_num(row.get("TDD_CLSPRC"))
    chg = _parse_num(row.get("CMPPREVDD_PRC"))
    chg_pct = _parse_num(row.get("FLUC_RT"))
    vol = _parse_int(row.get("ACC_TRDVOL")) or 0
    val = _parse_int(row.get("ACC_TRDVAL")) or 0
    mktcap = _parse_int(row.get("MKTCAP"))
    shares = _parse_int(row.get("LIST_SHRS"))
    state = "no_trade" if vol == 0 else "traded"
    section = str(row.get("SECT_TP_NM") or "").strip()
    name = str(row.get("ISU_NM") or "").strip()
    return (
        day_iso, sym, market, name, section,
        op, hi, lo, cl, chg, chg_pct, vol, val, mktcap, shares,
        state, 1.0, op, hi, lo, cl,
    )


def _safe_socket(
    socket_path: str | Path,
    payload: dict[str, Any],
    *,
    caller: Callable[[str | Path, dict[str, Any]], dict[str, Any]] | None = None,
    timeout: float = 10.0,
) -> dict[str, Any]:
    try:
        if caller is not None:
            return caller(socket_path, payload)
        return _ipc.call_unix_socket(socket_path, payload, timeout=timeout, validate_status=True)
    except (OSError, ValueError, RuntimeError) as exc:
        return {"status": "unavailable", "reason": str(exc)[:120]}


def _fetch_naver_flow_recent(
    symbol: str,
    target_day: str,
    *,
    page_size: int = 10,
    timeout: float = 10.0,
    max_retries: int = 2,
) -> list[tuple]:
    """Pure-stdlib Naver mobile trend endpoint fallback for daily investor flow."""
    cursor = target_day.replace("-", "")
    url = f"https://m.stock.naver.com/api/stock/{symbol}/trend?bizdate={cursor}&pageSize={page_size}&page=1"
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 (InvestmentOS/2.7)"})
    data = None
    for attempt in range(max_retries):
        try:
            with urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read(131072).decode("utf-8", errors="replace"))
            break
        except Exception:
            if attempt + 1 < max_retries:
                time.sleep(0.25 * (attempt + 1))
    if not isinstance(data, list):
        return []
    out: list[tuple] = []
    for row in data:
        if not isinstance(row, dict):
            continue
        d_raw = str(row.get("bizdate") or "").strip()
        if len(d_raw) != 8 or not d_raw.isdigit():
            continue
        d_iso = f"{d_raw[:4]}-{d_raw[4:6]}-{d_raw[6:8]}"
        if d_iso > target_day:
            continue
        f_qty = _parse_int(row.get("foreignerPureBuyQuant"))
        i_qty = _parse_int(row.get("organPureBuyQuant"))
        r_qty = _parse_int(row.get("individualPureBuyQuant"))
        cl = _parse_num(row.get("closePrice"))
        f_krw = int(round(f_qty * cl)) if (f_qty is not None and cl is not None) else None
        i_krw = int(round(i_qty * cl)) if (i_qty is not None and cl is not None) else None
        r_krw = int(round(r_qty * cl)) if (r_qty is not None and cl is not None) else None
        out.append((symbol, d_iso, f_qty, f_krw, i_qty, i_krw, r_qty, r_krw, "naver_trend_api"))
    return out


def _fetch_kis_flow_recent(
    symbol: str,
    target_day: str,
    *,
    market_socket: str | Path = MARKET_SOCKET,
    caller=None,
) -> list[tuple] | None:
    """Try local KIS market socket `investor_flow`; return None when op unsupported/unavailable."""
    res = _safe_socket(market_socket, {"op": "investor_flow", "symbol": symbol, "limit": 5}, caller=caller)
    if res.get("status") != "ok":
        return None
    rows = res.get("rows") or res.get("daily") or (res.get("response") or {}).get("output") or []
    if not isinstance(rows, list) or not rows:
        return None
    out: list[tuple] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        # Support normalized keys (`date`, `institution_net_qty`, `*_net_value_krw`) AND raw KIS keys
        d_raw = str(row.get("stck_bsop_date") or row.get("date") or row.get("day") or "").strip().replace("-", "")
        if len(d_raw) != 8 or not d_raw.isdigit():
            continue
        d_iso = f"{d_raw[:4]}-{d_raw[4:6]}-{d_raw[6:8]}"
        if d_iso > target_day:
            continue
        f_qty = _parse_int(row.get("frgn_ntby_qty") if "frgn_ntby_qty" in row else row.get("foreign_net_qty"))
        f_krw = _parse_int(
            row.get("frgn_ntby_tr_pbmn")
            if "frgn_ntby_tr_pbmn" in row
            else (row.get("foreign_net_value_krw") if "foreign_net_value_krw" in row else row.get("foreign_net_krw"))
        )
        i_qty = _parse_int(
            row.get("orgn_ntby_qty")
            if "orgn_ntby_qty" in row
            else (row.get("institution_net_qty") if "institution_net_qty" in row else row.get("inst_net_qty"))
        )
        i_krw = _parse_int(
            row.get("orgn_ntby_tr_pbmn")
            if "orgn_ntby_tr_pbmn" in row
            else (row.get("institution_net_value_krw") if "institution_net_value_krw" in row else row.get("inst_net_krw"))
        )
        r_qty = _parse_int(row.get("prsn_ntby_qty") if "prsn_ntby_qty" in row else row.get("retail_net_qty"))
        r_krw = _parse_int(
            row.get("prsn_ntby_tr_pbmn")
            if "prsn_ntby_tr_pbmn" in row
            else (row.get("retail_net_value_krw") if "retail_net_value_krw" in row else row.get("retail_net_krw"))
        )
        # Raw KIS pbmn fields are in million KRW; normalized socket keys are already KRW
        if "frgn_ntby_tr_pbmn" in row and f_krw is not None and abs(f_krw) < 10_000_000:
            f_krw *= 1_000_000
        if "orgn_ntby_tr_pbmn" in row and i_krw is not None and abs(i_krw) < 10_000_000:
            i_krw *= 1_000_000
        if "prsn_ntby_tr_pbmn" in row and r_krw is not None and abs(r_krw) < 10_000_000:
            r_krw *= 1_000_000
        out.append((symbol, d_iso, f_qty, f_krw, i_qty, i_krw, r_qty, r_krw, "kis_investor_flow"))
    return out if out else None


def select_flow_target_symbols(
    conn: sqlite3.Connection,
    target_day: str,
    *,
    top_n: int = 300,
    store: Path | None = None,
    exec_socket: str | Path = EXEC_SOCKET,
    socket_caller=None,
) -> list[str]:
    """Select Top-N liquid symbols on `target_day` union held & promoted/watch symbols."""
    selected: list[str] = []
    seen: set[str] = set()

    def _add(sym: Any) -> None:
        s = str(sym or "").strip()
        if _SYMBOL_RE.fullmatch(s) and s not in seen:
            seen.add(s)
            selected.append(s)

    # 1. Held symbols from Gate D read-only balance
    acct = _safe_socket(exec_socket, {"op": "balance"}, caller=socket_caller)
    if acct.get("status") == "ok":
        for h in ((acct.get("response") or {}).get("output1") or []):
            if isinstance(h, dict):
                _add(h.get("pdno"))

    # 2. Promoted / watch symbols from today's pre_open.json
    if store is not None:
        pre_path = Path(store) / "daily" / target_day / "pre_open.json"
        if pre_path.is_file():
            try:
                pre = read(pre_path)
                for s in (pre.get("symbols") or []):
                    _add(s)
                scan = pre.get("universe_scan") or {}
                for grp in ("holdings", "promoted", "reference_only"):
                    for row in (scan.get(grp) or []):
                        if isinstance(row, dict):
                            _add(row.get("symbol"))
            except (OSError, ValueError):
                pass

    # 3. Top-N by turnover on target_day (fall back to latest day if target_day has no rows)
    rows = conn.execute(
        """SELECT d.symbol FROM daily_ohlcv d
           LEFT JOIN symbols_meta m ON m.symbol = d.symbol
           WHERE d.day = ?
             AND COALESCE(m.is_delisted, 0) = 0
           ORDER BY COALESCE(d.turnover_krw, 0) DESC, d.symbol ASC
           LIMIT ?""",
        (target_day, int(max(1, top_n))),
    ).fetchall()
    if not rows:
        latest = conn.execute("SELECT MAX(day) AS d FROM daily_ohlcv WHERE day <= ?", (target_day,)).fetchone()
        if latest and latest[0]:
            rows = conn.execute(
                """SELECT d.symbol FROM daily_ohlcv d
                   LEFT JOIN symbols_meta m ON m.symbol = d.symbol
                   WHERE d.day = ?
                     AND COALESCE(m.is_delisted, 0) = 0
                   ORDER BY COALESCE(d.turnover_krw, 0) DESC, d.symbol ASC
                   LIMIT ?""",
                (str(latest[0]), int(max(1, top_n))),
            ).fetchall()
    for r in rows:
        _add(r[0])
    return selected


def _record_checkpoint(conn: sqlite3.Connection, task_key: str, status: str, row_count: int, detail: str) -> None:
    conn.execute(
        """INSERT INTO ingest_checkpoints(task_key, status, row_count, updated_at, detail)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(task_key) DO UPDATE SET
               status=excluded.status,
               row_count=excluded.row_count,
               updated_at=excluded.updated_at,
               detail=excluded.detail""",
        (task_key, status, int(row_count), now(), detail[:240]),
    )


def run_daily_pit_update(
    *,
    day_iso: str | None = None,
    pit_db_path: Path = DEFAULT_PIT_DB,
    store: Path = DEFAULT_DAILY_STORE,
    env_file: Path | None = mnf_ingest.DEFAULT_USER_ENV,
    top_n: int = 300,
    dry_run: bool = False,
    skip_ml: bool = False,
    force_holiday: bool = False,
    inputs_mod=None,
    market_socket: str | Path = MARKET_SOCKET,
    exec_socket: str | Path = EXEC_SOCKET,
    socket_caller=None,
    flow_fetcher: Callable[[str, str], list[tuple]] | None = None,
    ml_scorer: Callable[[str], dict[str, Any]] | None = None,
    pause_s: float = 0.04,
) -> dict[str, Any]:
    """Append daily KRX OHLCV, indices, Top-N+held investor flow, and ML scores into `pit.sqlite3`."""
    observed = now()
    target_day = session(day_iso or observed[:10])
    if not force_holiday:
        is_open, reason = ux_state.is_krx_open_day(target_day, market_socket=market_socket, caller=socket_caller)
        if not is_open:
            return {
                "status": "market_closed_silent",
                "holiday_silent": True,
                "day": target_day,
                "reason": reason,
                "order_authorized": False,
            }

    db_path = Path(pit_db_path)
    if not db_path.is_file():
        return {"status": "unavailable", "day": target_day, "reason": "pit_db_missing", "order_authorized": False}

    mod = inputs_mod or mnf_inputs
    target_date = date.fromisoformat(target_day)
    try:
        file_env = mnf_ingest.load_private_env_file(env_file) if env_file else {}
        krx_key = os.environ.get("KRX_API_KEY") or file_env.get("KRX_API_KEY", "")
    except ValueError:
        krx_key = ""

    ohlcv_tuples: list[tuple] = []
    krx_errors: list[str] = []
    if krx_key:
        for mkt in ("KOSPI", "KOSDAQ"):
            try:
                rows = mod.krx_daily_rows(mkt, target_date, krx_key)
                for r in rows:
                    t = _krx_row_to_tuple(target_day, mkt, r)
                    if t is not None:
                        ohlcv_tuples.append(t)
            except Exception as exc:
                krx_errors.append(f"{mkt}:{type(exc).__name__}:{str(exc)[:80]}")
    else:
        krx_errors.append("KRX_API_KEY_missing")

    # Fetch KS11 / KQ11 indices from local read-only KIS socket
    index_tuples: list[tuple] = []
    index_errors: list[str] = []
    for idx_code, kis_code in (("KS11", "0001"), ("KQ11", "1001")):
        snap = _safe_socket(market_socket, {"op": "index_snapshot", "code": kis_code}, caller=socket_caller)
        if snap.get("status") == "ok":
            lv = _parse_num(snap.get("index_level"))
            op = _parse_num(snap.get("open_level") or snap.get("open") or lv)
            hi = _parse_num(snap.get("high_level") or snap.get("high") or lv)
            lo = _parse_num(snap.get("low_level") or snap.get("low") or lv)
            vol = _parse_int(snap.get("volume")) or 0
            if lv is not None and lv > 0:
                index_tuples.append((target_day, idx_code, op, hi, lo, lv, vol, "daily_kis"))
        else:
            index_errors.append(f"{idx_code}:{snap.get('reason') or snap.get('error', 'unavailable')}")

    # Select flow target symbols (read-only first in dry_run)
    if dry_run:
        ro_conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True, timeout=10.0)
        try:
            if ohlcv_tuples:
                # Rank fetched rows directly in memory for dry-run preview
                ranked = sorted(ohlcv_tuples, key=lambda t: (-(t[12] or 0), t[1]))
                flow_syms = [t[1] for t in ranked[: max(1, int(top_n))]]
            else:
                flow_syms = select_flow_target_symbols(
                    ro_conn, target_day, top_n=top_n, store=store, exec_socket=exec_socket, socket_caller=socket_caller
                )
        finally:
            ro_conn.close()
        return {
            "status": "dry_run",
            "day": target_day,
            "ohlcv_rows_fetched": len(ohlcv_tuples),
            "krx_errors": krx_errors,
            "index_rows_fetched": len(index_tuples),
            "index_errors": index_errors,
            "flow_target_count": len(flow_syms),
            "flow_target_sample": flow_syms[:10],
            "order_authorized": False,
        }

    # Commit updates atomically to SQLite
    conn = sqlite3.connect(str(db_path.resolve()), timeout=30.0)
    conn.execute("PRAGMA journal_mode=WAL")
    flow_rows_upserted = 0
    flow_syms_ok = 0
    flow_syms_err = 0
    kis_flow_supported = True
    try:
        if ohlcv_tuples:
            conn.executemany(
                """INSERT OR REPLACE INTO daily_ohlcv(
                       day, symbol, market, name, section,
                       open, high, low, close, change_krw, change_pct,
                       volume, turnover_krw, mktcap_krw, list_shares,
                       state, adj_factor, adj_open, adj_high, adj_low, adj_close
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                ohlcv_tuples,
            )
            ts_now = now()
            for t in ohlcv_tuples:
                day_iso_row, sym, mkt, name = t[0], t[1], t[2], t[3]
                conn.execute(
                    """INSERT INTO symbols_meta(symbol, market, name, first_seen_day, last_seen_day, is_delisted, updated_at)
                       VALUES (?, ?, ?, ?, ?, 0, ?)
                       ON CONFLICT(symbol) DO UPDATE SET
                           market = CASE WHEN COALESCE(excluded.market, '') != '' THEN excluded.market ELSE symbols_meta.market END,
                           name = CASE WHEN COALESCE(excluded.name, '') != '' THEN excluded.name ELSE symbols_meta.name END,
                           last_seen_day = CASE WHEN symbols_meta.last_seen_day IS NULL OR excluded.last_seen_day > symbols_meta.last_seen_day THEN excluded.last_seen_day ELSE symbols_meta.last_seen_day END,
                           is_delisted = 0,
                           updated_at = excluded.updated_at""",
                    (sym, mkt, name, day_iso_row, day_iso_row, ts_now),
                )

        if index_tuples:
            conn.executemany(
                """INSERT OR REPLACE INTO index_ohlcv(day, index_code, open, high, low, close, volume, source)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                index_tuples,
            )

        flow_syms = select_flow_target_symbols(
            conn, target_day, top_n=top_n, store=store, exec_socket=exec_socket, socket_caller=socket_caller
        )
        all_flow_rows: list[tuple] = []
        fallback_syms: list[str] = []
        if flow_fetcher is not None:
            for sym in flow_syms:
                try:
                    rows_s = flow_fetcher(sym, target_day)
                except Exception:
                    rows_s = None
                if rows_s:
                    all_flow_rows.extend(rows_s)
                    flow_syms_ok += 1
                else:
                    flow_syms_err += 1
        else:
            for sym in flow_syms:
                if kis_flow_supported:
                    rows_s = _fetch_kis_flow_recent(sym, target_day, market_socket=market_socket, caller=socket_caller)
                    if rows_s is not None:
                        all_flow_rows.extend(rows_s)
                        flow_syms_ok += 1
                        continue
                    kis_flow_supported = False
                fallback_syms.append(sym)
            if fallback_syms:
                def _fetch_one(s: str) -> list[tuple]:
                    res_f = _fetch_naver_flow_recent(s, target_day)
                    if pause_s > 0:
                        time.sleep(pause_s)
                    return res_f

                with ThreadPoolExecutor(max_workers=4) as pool:
                    futs = {pool.submit(_fetch_one, s): s for s in fallback_syms}
                    for fut in as_completed(futs):
                        try:
                            rows_f = fut.result()
                        except Exception:
                            rows_f = []
                        if rows_f:
                            all_flow_rows.extend(rows_f)
                            flow_syms_ok += 1
                        else:
                            flow_syms_err += 1

        if all_flow_rows:
            conn.executemany(
                """INSERT OR REPLACE INTO investor_flow_pit(
                       symbol, day, foreign_net_qty, foreign_net_krw,
                       inst_net_qty, inst_net_krw, retail_net_qty, retail_net_krw, source
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                all_flow_rows,
            )
            flow_rows_upserted = len(all_flow_rows)

        summary_detail = (
            f"ohlcv={len(ohlcv_tuples)} idx={len(index_tuples)} "
            f"flow_syms={flow_syms_ok}/{len(flow_syms)} flow_rows={flow_rows_upserted}"
        )
        status = "ok" if (ohlcv_tuples or index_tuples or flow_rows_upserted) else "partial_empty"
        _record_checkpoint(conn, f"daily_pit_update:{target_day}", status, len(ohlcv_tuples) + flow_rows_upserted, summary_detail)
        conn.commit()
    finally:
        conn.close()

    ml_res: dict[str, Any] = {"status": "skipped"}
    if not skip_ml and ohlcv_tuples:
        try:
            scorer = ml_scorer or ml_ranker_bridge.ensure_daily_ml_scores
            ml_res = scorer(target_day)
        except Exception as exc:
            ml_res = {"status": "unavailable", "reason": str(exc)[:120], "order_authorized": False}

    return {
        "status": "ok" if (ohlcv_tuples or index_tuples or flow_rows_upserted) else "partial_empty",
        "day": target_day,
        "ohlcv_rows": len(ohlcv_tuples),
        "krx_errors": krx_errors,
        "index_rows": len(index_tuples),
        "index_errors": index_errors,
        "flow_target_count": len(flow_syms),
        "flow_symbols_ok": flow_syms_ok,
        "flow_symbols_err": flow_syms_err,
        "flow_rows_upserted": flow_rows_upserted,
        "ml_scores": ml_res,
        "observed_at": observed,
        "order_authorized": False,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", default=None)
    parser.add_argument("--pit-db", type=Path, default=DEFAULT_PIT_DB)
    parser.add_argument("--store", type=Path, default=DEFAULT_DAILY_STORE)
    parser.add_argument("--env-file", type=Path, default=mnf_ingest.DEFAULT_USER_ENV)
    parser.add_argument("--top-n", type=int, default=300)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--skip-ml", action="store_true")
    parser.add_argument("--force-holiday", action="store_true")
    args = parser.parse_args(argv)
    res = run_daily_pit_update(
        day_iso=args.day,
        pit_db_path=args.pit_db,
        store=args.store,
        env_file=args.env_file,
        top_n=args.top_n,
        dry_run=args.dry_run,
        skip_ml=args.skip_ml,
        force_holiday=args.force_holiday,
    )
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
