"""5-year full-universe KRX Point-in-Time (PIT) SQLite WAL dataset builder & Qlib exporter.

Lives strictly under `lab/` (never imported by `runtime/`). Zero broker write access.
Preserves delisted & managed symbols through their last trading date, keys OpenDART
financials/events strictly by `rcept_dt`, keys macro series by conservative `available_date`,
and computes exact integer-ratio backward split adjustments without rounding drift.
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
from zoneinfo import ZoneInfo

from runtime.ops import ingest as mnf_ingest
from runtime.ops import inputs as mnf_inputs

SEOUL = ZoneInfo("Asia/Seoul")
DEFAULT_DB_PATH = Path(".local/datasets/krx-pit-5y/pit.sqlite3")
DEFAULT_QLIB_DIR = Path(".local/datasets/krx-pit-5y/qlib_csv")
_SYMBOL_RE = re.compile(r"[0-9]{6}")

REPRT_CODES: tuple[str, ...] = ("11013", "11012", "11014", "11011")
FINANCIAL_SECTOR_KEYWORDS = ("은행", "보험", "증권", "금융", "카드", "캐피탈", "저축은행", "신탁")

_ACCOUNT_MAP: dict[str, tuple[str, ...]] = {
    "revenue": ("매출액", "영업수익", "수익(매출액)", "보험수익", "이자수익"),
    "operating_profit": ("영업이익", "영업이익(손실)", "영업손실"),
    "net_income": ("당기순이익", "당기순이익(손실)", "분기순이익", "반기순이익", "연결당기순이익"),
    "total_assets": ("자산총계",),
    "total_liabilities": ("부채총계",),
    "total_equity": ("자본총계",),
    "paid_in_capital": ("자본금",),
    "ocf": (
        "영업활동현금흐름",
        "영업활동으로 인한 현금흐름",
        "영업활동으로인한현금흐름",
        "영업에서 창출된 현금흐름",
    ),
    "accounts_receivable": ("매출채권", "매출채권 및 기타채권", "매출채권및기타유동채권", "매출채권 및 기타유동채권"),
    "inventory": ("재고자산",),
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS daily_ohlcv (
    day TEXT NOT NULL,
    symbol TEXT NOT NULL,
    market TEXT NOT NULL,
    name TEXT,
    section TEXT,
    open REAL,
    high REAL,
    low REAL,
    close REAL,
    change_krw REAL,
    change_pct REAL,
    volume INTEGER,
    turnover_krw INTEGER,
    mktcap_krw INTEGER,
    list_shares INTEGER,
    state TEXT NOT NULL,
    adj_factor REAL NOT NULL DEFAULT 1.0,
    adj_open REAL,
    adj_high REAL,
    adj_low REAL,
    adj_close REAL,
    PRIMARY KEY (symbol, day)
);
CREATE INDEX IF NOT EXISTS idx_daily_day_mkt ON daily_ohlcv (day, market);

CREATE TABLE IF NOT EXISTS index_ohlcv (
    day TEXT NOT NULL,
    index_code TEXT NOT NULL,
    open REAL,
    high REAL,
    low REAL,
    close REAL,
    volume INTEGER,
    source TEXT NOT NULL,
    PRIMARY KEY (index_code, day)
);

CREATE TABLE IF NOT EXISTS symbols_meta (
    symbol TEXT PRIMARY KEY,
    market TEXT NOT NULL,
    name TEXT,
    first_seen_day TEXT,
    last_seen_day TEXT,
    listed_date TEXT,
    is_delisted INTEGER NOT NULL DEFAULT 0,
    ever_managed INTEGER NOT NULL DEFAULT 0,
    corp_code TEXT,
    is_financial INTEGER NOT NULL DEFAULT 0,
    sector_code TEXT,
    sector_name TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS financials_pit (
    symbol TEXT NOT NULL,
    corp_code TEXT NOT NULL,
    bsns_year INTEGER NOT NULL,
    reprt_code TEXT NOT NULL,
    fs_div TEXT NOT NULL,
    rcept_no TEXT NOT NULL,
    rcept_dt TEXT NOT NULL,
    revenue REAL,
    operating_profit REAL,
    net_income REAL,
    total_assets REAL,
    total_liabilities REAL,
    total_equity REAL,
    paid_in_capital REAL,
    ocf REAL,
    accounts_receivable REAL,
    inventory REAL,
    audit_opinion TEXT,
    source_endpoint TEXT NOT NULL,
    PRIMARY KEY (symbol, bsns_year, reprt_code, fs_div, rcept_no)
);
CREATE INDEX IF NOT EXISTS idx_fin_sym_rcept ON financials_pit (symbol, rcept_dt);

CREATE TABLE IF NOT EXISTS corporate_events (
    rcept_no TEXT NOT NULL,
    symbol TEXT NOT NULL,
    corp_code TEXT NOT NULL,
    event_type TEXT NOT NULL,
    rcept_dt TEXT NOT NULL,
    title TEXT,
    amount_krw REAL,
    shares INTEGER,
    raw_json TEXT,
    PRIMARY KEY (rcept_no, event_type)
);
CREATE INDEX IF NOT EXISTS idx_ev_sym_rcept ON corporate_events (symbol, rcept_dt);

CREATE TABLE IF NOT EXISTS macro_pit (
    series_id TEXT NOT NULL,
    obs_date TEXT NOT NULL,
    available_date TEXT NOT NULL,
    value REAL NOT NULL,
    source TEXT NOT NULL,
    unit TEXT,
    PRIMARY KEY (series_id, obs_date)
);
CREATE INDEX IF NOT EXISTS idx_macro_avail ON macro_pit (series_id, available_date);

CREATE TABLE IF NOT EXISTS ingest_checkpoints (
    task_key TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    row_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    detail TEXT
);

CREATE TABLE IF NOT EXISTS investor_flow_pit (
    symbol TEXT NOT NULL,
    day TEXT NOT NULL,
    foreign_net_qty INTEGER,
    foreign_net_krw INTEGER,
    inst_net_qty INTEGER,
    inst_net_krw INTEGER,
    retail_net_qty INTEGER,
    retail_net_krw INTEGER,
    source TEXT NOT NULL,
    PRIMARY KEY (symbol, day)
);
CREATE INDEX IF NOT EXISTS idx_invflow_day ON investor_flow_pit (day);

CREATE TABLE IF NOT EXISTS ml_rank_scores (
    day TEXT NOT NULL,
    symbol TEXT NOT NULL,
    score REAL NOT NULL,
    percentile REAL NOT NULL,
    decile INTEGER NOT NULL,
    overheated_warn INTEGER NOT NULL DEFAULT 0,
    model_version TEXT NOT NULL,
    PRIMARY KEY (day, symbol, model_version)
);
CREATE INDEX IF NOT EXISTS idx_ml_sym_day ON ml_rank_scores (symbol, day);
"""


def _now_kst() -> str:
    return datetime.now(SEOUL).isoformat()


def _parse_num(raw) -> float | None:
    if raw in (None, "", "-", "."):
        return None
    cleaned = str(raw).replace(",", "").strip()
    if not cleaned or cleaned in {"-", "."}:
        return None
    try:
        val = float(cleaned)
    except ValueError:
        return None
    return val if val == val and val not in (float("inf"), float("-inf")) else None


def _parse_int(raw) -> int | None:
    val = _parse_num(raw)
    if val is None:
        return None
    return int(round(val))


def _extract_symbol(row: dict) -> str | None:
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


def _is_financial_sector(sector_name: str | None) -> int:
    if not sector_name:
        return 0
    return 1 if any(kw in sector_name for kw in FINANCIAL_SECTOR_KEYWORDS) else 0


def init_db(db_path: Path) -> sqlite3.Connection:
    """Create/open PIT SQLite database in WAL mode with all 7 schema tables."""
    target = Path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    return conn


def _get_checkpoint(conn: sqlite3.Connection, task_key: str) -> str | None:
    row = conn.execute("SELECT status FROM ingest_checkpoints WHERE task_key = ?", (task_key,)).fetchone()
    return str(row["status"]) if row else None


def _set_checkpoint(conn: sqlite3.Connection, task_key: str, status: str, row_count: int = 0, detail: str = "") -> None:
    conn.execute(
        """INSERT INTO ingest_checkpoints(task_key, status, row_count, updated_at, detail)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(task_key) DO UPDATE SET
               status=excluded.status,
               row_count=excluded.row_count,
               updated_at=excluded.updated_at,
               detail=excluded.detail""",
        (task_key, status, int(row_count), _now_kst(), detail[:240]),
    )


def _iter_weekdays(start: date, end: date) -> list[date]:
    days: list[date] = []
    cur = start
    while cur <= end:
        if cur.weekday() < 5:
            days.append(cur)
        cur += timedelta(days=1)
    return days


def _krx_row_to_tuple(day_iso: str, market: str, row: dict) -> tuple | None:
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


def _fetch_krx_day_market(market: str, d: date, krx_key: str, *, inputs_mod, max_retries: int = 3) -> tuple[str, str, str, list[tuple], str]:
    day_iso = d.isoformat()
    for attempt in range(max_retries):
        try:
            rows = inputs_mod.krx_daily_rows(market, d, krx_key)
            tuples = [t for r in rows if (t := _krx_row_to_tuple(day_iso, market, r)) is not None]
            return day_iso, market, "ok", tuples, ""
        except inputs_mod.InputError as exc:
            msg = str(exc)
            if exc.status == "unavailable" and "no rows" in msg.casefold():
                return day_iso, market, "holiday", [], "no_rows"
            if exc.status == "access_required":
                return day_iso, market, "access_required", [], msg
            if attempt + 1 < max_retries:
                time.sleep(0.5 * (2 ** attempt))
                continue
            return day_iso, market, "error", [], msg
        except Exception as exc:
            if attempt + 1 < max_retries:
                time.sleep(0.5 * (2 ** attempt))
                continue
            return day_iso, market, "error", [], str(exc)[:180]
    return day_iso, market, "error", [], "max_retries"


def backfill_krx_daily(
    conn: sqlite3.Connection,
    start: date,
    end: date,
    krx_key: str,
    *,
    workers: int = 4,
    inputs_mod=None,
    markets: tuple[str, ...] = ("KOSPI", "KOSDAQ"),
) -> dict:
    """Backfill daily full-universe KOSPI+KOSDAQ rows with resumable checkpoints."""
    mod = inputs_mod or mnf_inputs
    if not krx_key:
        return {"status": "skipped_missing_key", "tasks_done": 0, "rows_written": 0}

    pending: list[tuple[str, date]] = []
    for d in _iter_weekdays(start, end):
        for mkt in markets:
            ck = f"krx:{mkt}:{d.isoformat()}"
            if _get_checkpoint(conn, ck) in {"ok", "holiday"}:
                continue
            pending.append((mkt, d))

    if not pending:
        return {"status": "up_to_date", "tasks_done": 0, "rows_written": 0}

    tasks_done = 0
    rows_written = 0
    holidays = 0
    errors: list[str] = []
    access_aborted = False
    batch_count = 0

    max_workers = max(1, min(int(workers), 8))
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {
            pool.submit(_fetch_krx_day_market, mkt, d, krx_key, inputs_mod=mod): (mkt, d)
            for mkt, d in pending
        }
        for fut in as_completed(futures):
            day_iso, mkt, status, tuples, detail = fut.result()
            ck = f"krx:{mkt}:{day_iso}"
            if status == "ok":
                conn.executemany(
                    """INSERT OR REPLACE INTO daily_ohlcv(
                        day, symbol, market, name, section,
                        open, high, low, close, change_krw, change_pct,
                        volume, turnover_krw, mktcap_krw, list_shares,
                        state, adj_factor, adj_open, adj_high, adj_low, adj_close
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    tuples,
                )
                _set_checkpoint(conn, ck, "ok", len(tuples), "")
                rows_written += len(tuples)
                tasks_done += 1
            elif status == "holiday":
                _set_checkpoint(conn, ck, "holiday", 0, detail)
                holidays += 1
                tasks_done += 1
            elif status == "access_required":
                _set_checkpoint(conn, ck, "access_required", 0, detail)
                errors.append(f"{ck}:{detail}")
                access_aborted = True
            else:
                _set_checkpoint(conn, ck, "error", 0, detail)
                errors.append(f"{ck}:{detail}")

            batch_count += 1
            if batch_count % 40 == 0:
                conn.commit()
                print(
                    f"[krx] progress {tasks_done}/{len(pending)} ok+hol, rows={rows_written}, errors={len(errors)}",
                    flush=True,
                )
            if access_aborted:
                for rest in futures:
                    rest.cancel()
                break

    conn.commit()
    return {
        "status": "access_required" if access_aborted else ("ok" if not errors else "partial"),
        "tasks_pending": len(pending),
        "tasks_done": tasks_done,
        "holidays": holidays,
        "rows_written": rows_written,
        "error_count": len(errors),
        "errors_sample": errors[:10],
    }


def refresh_symbols_meta(conn: sqlite3.Connection, *, inputs_mod=None, use_kis_catalog: bool = True) -> int:
    """Rebuild `symbols_meta` preserving delisted (`last_seen_day < max_day`) and managed flags."""
    mod = inputs_mod or mnf_inputs
    max_row = conn.execute("SELECT MAX(day) AS max_day FROM daily_ohlcv").fetchone()
    max_day = max_row["max_day"] if max_row else None
    if not max_day:
        return 0

    catalog_map: dict[str, tuple[str, str]] = {}
    if use_kis_catalog and hasattr(mod, "kis_industry_catalog"):
        for mkt in ("KOSPI", "KOSDAQ"):
            try:
                m_rows, ind_names = mod.kis_industry_catalog(mkt)
                for sym, meta in m_rows.items():
                    code = meta.get("industry_code", "0000")
                    catalog_map[sym] = (code, ind_names.get(code, ""))
            except Exception:
                continue

    agg_rows = conn.execute(
        """SELECT
               symbol,
               MAX(market) AS market,
               MAX(name) AS name,
               MIN(day) AS first_seen_day,
               MAX(day) AS last_seen_day,
               MAX(CASE WHEN section LIKE '%관리%' OR section LIKE '%환기%' THEN 1 ELSE 0 END) AS ever_managed
           FROM daily_ohlcv
           GROUP BY symbol"""
    ).fetchall()

    now_iso = _now_kst()
    upserts = []
    for r in agg_rows:
        sym = r["symbol"]
        is_delisted = 1 if r["last_seen_day"] < max_day else 0
        sec_code, sec_name = catalog_map.get(sym, (None, None))
        is_fin = _is_financial_sector(sec_name)
        upserts.append((
            sym, r["market"], r["name"], r["first_seen_day"], r["last_seen_day"],
            is_delisted, r["ever_managed"], sec_code, sec_name, is_fin, now_iso,
        ))

    conn.executemany(
        """INSERT INTO symbols_meta(
               symbol, market, name, first_seen_day, last_seen_day,
               is_delisted, ever_managed, sector_code, sector_name, is_financial, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(symbol) DO UPDATE SET
               market=excluded.market,
               name=excluded.name,
               first_seen_day=excluded.first_seen_day,
               last_seen_day=excluded.last_seen_day,
               is_delisted=excluded.is_delisted,
               ever_managed=excluded.ever_managed,
               sector_code=COALESCE(excluded.sector_code, symbols_meta.sector_code),
               sector_name=COALESCE(excluded.sector_name, symbols_meta.sector_name),
               is_financial=CASE WHEN excluded.sector_name IS NOT NULL THEN excluded.is_financial ELSE symbols_meta.is_financial END,
               updated_at=excluded.updated_at""",
        upserts,
    )
    conn.commit()
    return len(upserts)


def recompute_adjustments(conn: sqlite3.Connection) -> dict:
    """Compute zero-drift backward split adjustments using exact integer `close_t - change_t`."""
    symbols = [r["symbol"] for r in conn.execute("SELECT DISTINCT symbol FROM daily_ohlcv ORDER BY symbol").fetchall()]
    updated_rows = 0
    split_events = 0

    for sym in symbols:
        rows = conn.execute(
            """SELECT day, open, high, low, close, change_krw, state
               FROM daily_ohlcv
               WHERE symbol = ?
               ORDER BY day DESC""",
            (sym,),
        ).fetchall()
        if not rows:
            continue

        factor = 1.0
        next_traded_close: float | None = None
        next_traded_chg: float | None = None
        updates: list[tuple] = []

        for r in rows:
            cl = r["close"]
            chg = r["change_krw"]
            state = r["state"]
            if state == "traded" and cl is not None and cl > 0:
                if next_traded_close is not None and next_traded_chg is not None:
                    ref_prev = next_traded_close - next_traded_chg
                    if ref_prev == cl:
                        ratio = 1.0
                    elif ref_prev > 0:
                        cand = ref_prev / cl
                        if 0.02 <= cand <= 50.0:
                            ratio = cand
                            if abs(ratio - 1.0) > 1e-6:
                                split_events += 1
                        else:
                            ratio = 1.0
                    else:
                        ratio = 1.0
                    factor *= ratio
                next_traded_close = cl
                next_traded_chg = chg

            adj_o = r["open"] * factor if r["open"] is not None else None
            adj_h = r["high"] * factor if r["high"] is not None else None
            adj_l = r["low"] * factor if r["low"] is not None else None
            adj_c = cl * factor if cl is not None else None
            updates.append((factor, adj_o, adj_h, adj_l, adj_c, sym, r["day"]))

        conn.executemany(
            """UPDATE daily_ohlcv
               SET adj_factor=?, adj_open=?, adj_high=?, adj_low=?, adj_close=?
               WHERE symbol=? AND day=?""",
            updates,
        )
        updated_rows += len(updates)

    conn.commit()
    return {"symbols": len(symbols), "rows_updated": updated_rows, "split_events": split_events}


def backfill_indices(conn: sqlite3.Connection, start: date, end: date, *, codes: tuple[str, ...] = ("KS11", "KQ11", "US500", "IXIC", "SOXX")) -> dict:
    """Backfill domestic & US benchmark indices via FinanceDataReader (lazy import)."""
    try:
        import FinanceDataReader as fdr  # noqa: PLC0415
    except Exception as exc:
        return {"status": "skipped_fdr_unavailable", "reason": type(exc).__name__, "rows_written": 0}

    written = 0
    per_code: dict[str, int] = {}
    for code in codes:
        try:
            df = fdr.DataReader(code, start.isoformat(), end.isoformat())
            if df is None or len(df) == 0:
                per_code[code] = 0
                continue
            batch = []
            for idx, row in df.iterrows():
                day_iso = idx.date().isoformat()
                op = _parse_num(row.get("Open"))
                hi = _parse_num(row.get("High"))
                lo = _parse_num(row.get("Low"))
                cl = _parse_num(row.get("Close"))
                vol = _parse_int(row.get("Volume")) or 0
                if cl is None or cl <= 0:
                    continue
                batch.append((day_iso, code, op, hi, lo, cl, vol, "FDR"))
            conn.executemany(
                """INSERT OR REPLACE INTO index_ohlcv(day, index_code, open, high, low, close, volume, source)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                batch,
            )
            _set_checkpoint(conn, f"index:{code}:{end.isoformat()}", "ok", len(batch), "")
            per_code[code] = len(batch)
            written += len(batch)
        except Exception as exc:
            _set_checkpoint(conn, f"index:{code}:{end.isoformat()}", "error", 0, str(exc)[:160])
            per_code[code] = 0
    conn.commit()
    return {"status": "ok" if written > 0 else "partial", "rows_written": written, "by_code": per_code}


def backfill_macro(
    conn: sqlite3.Connection,
    start: date,
    end: date,
    *,
    ecos_key: str = "",
    inputs_mod=None,
) -> dict:
    """Backfill 12 keyless FRED CSV series and optional 6 BOK ECOS series with conservative available_date."""
    mod = inputs_mod or mnf_inputs
    fred_written = 0
    fred_errors: list[str] = []
    for sid in mod.FRED_DEFAULT_SERIES:
        try:
            res = mod.fred_series(sid, start, end)
            batch = [
                (sid, obs["date"], obs["available_date"], float(obs["value"]), "FRED", None)
                for obs in res.get("observations") or []
            ]
            if batch:
                conn.executemany(
                    """INSERT OR REPLACE INTO macro_pit(series_id, obs_date, available_date, value, source, unit)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    batch,
                )
            _set_checkpoint(conn, f"macro:FRED:{sid}", "ok", len(batch), "")
            fred_written += len(batch)
        except Exception as exc:
            _set_checkpoint(conn, f"macro:FRED:{sid}", "error", 0, str(exc)[:160])
            fred_errors.append(f"{sid}:{exc}")

    ecos_written = 0
    ecos_errors: list[str] = []
    if not ecos_key:
        ecos_status = "skipped_missing_key"
        _set_checkpoint(conn, "macro:ECOS:status", "skipped_missing_key", 0, "ECOS_API_KEY not set")
    else:
        for sid, (stat_code, cycle, item_code, _desc) in mod.ECOS_DEFAULT_SERIES.items():
            s_per = start.strftime("%Y%m%d" if cycle == "D" else "%Y%m")
            e_per = end.strftime("%Y%m%d" if cycle == "D" else "%Y%m")
            try:
                res = mod.ecos_series(stat_code, cycle, s_per, e_per, item_code, ecos_key, series_id=sid)
                unit = res.get("unit")
                batch = [
                    (sid, obs["date"], obs["available_date"], float(obs["value"]), "ECOS", unit)
                    for obs in res.get("observations") or []
                ]
                if batch:
                    conn.executemany(
                        """INSERT OR REPLACE INTO macro_pit(series_id, obs_date, available_date, value, source, unit)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        batch,
                    )
                _set_checkpoint(conn, f"macro:ECOS:{sid}", "ok", len(batch), "")
                ecos_written += len(batch)
            except Exception as exc:
                _set_checkpoint(conn, f"macro:ECOS:{sid}", "error", 0, str(exc)[:160])
                ecos_errors.append(f"{sid}:{exc}")
        ecos_status = "ok" if not ecos_errors else ("partial" if ecos_written > 0 else "error")

    conn.commit()
    return {
        "fred_status": "ok" if not fred_errors else "partial",
        "fred_rows": fred_written,
        "fred_errors": fred_errors,
        "ecos_status": ecos_status,
        "ecos_rows": ecos_written,
        "ecos_errors": ecos_errors,
    }


def _map_account_field(account_nm: str, sj_div: str) -> str | None:
    clean = account_nm.replace(" ", "").strip()
    for field, names in _ACCOUNT_MAP.items():
        if field == "ocf" and sj_div not in {"CF", ""}:
            continue
        if field in {"revenue", "operating_profit", "net_income"} and sj_div not in {"IS", "CIS", ""}:
            continue
        if field in {"total_assets", "total_liabilities", "total_equity", "paid_in_capital", "accounts_receivable", "inventory"} and sj_div not in {"BS", ""}:
            continue
        for candidate in names:
            c_clean = candidate.replace(" ", "")
            if clean == c_clean:
                return field
    for field, names in _ACCOUNT_MAP.items():
        if field == "ocf" and sj_div == "CF":
            if "영업활동" in clean and "현금흐름" in clean:
                return "ocf"
        elif field == "accounts_receivable" and sj_div == "BS" and clean.startswith("매출채권"):
            return "accounts_receivable"
        elif field == "inventory" and sj_div == "BS" and clean.startswith("재고자산"):
            return "inventory"
        elif field == "net_income" and sj_div in {"IS", "CIS"} and clean.startswith(("당기순이익", "분기순이익", "반기순이익")):
            return "net_income"
    return None


def _aggregate_dart_rows(rows: list[dict], corp_to_symbol: dict[str, str]) -> list[tuple]:
    grouped: dict[tuple, dict] = {}
    for row in rows:
        corp = row.get("corp_code", "")
        sym = row.get("stock_code") or corp_to_symbol.get(corp, "")
        if not _SYMBOL_RE.fullmatch(sym):
            continue
        year_s = row.get("bsns_year", "")
        if not year_s.isdigit():
            continue
        key = (sym, int(year_s), row.get("reprt_code", ""), row.get("fs_div", ""), row.get("rcept_no", ""))
        entry = grouped.setdefault(
            key,
            {
                "corp_code": corp,
                "rcept_dt": row.get("rcept_dt", ""),
                "source_endpoint": row.get("source_endpoint", ""),
            },
        )
        field = _map_account_field(row.get("account_nm", ""), row.get("sj_div", ""))
        if field and field not in entry:
            val = _parse_num(row.get("thstrm_amount"))
            if val is not None:
                entry[field] = val

    out: list[tuple] = []
    for (sym, yr, reprt, fs_div, rcept_no), e in grouped.items():
        if not e.get("rcept_dt"):
            continue
        out.append((
            sym, e["corp_code"], yr, reprt, fs_div, rcept_no, e["rcept_dt"],
            e.get("revenue"), e.get("operating_profit"), e.get("net_income"),
            e.get("total_assets"), e.get("total_liabilities"), e.get("total_equity"),
            e.get("paid_in_capital"), e.get("ocf"), e.get("accounts_receivable"),
            e.get("inventory"), None, e["source_endpoint"],
        ))
    return out


def backfill_dart_multi(
    conn: sqlite3.Connection,
    dart_key: str,
    *,
    years: tuple[int, ...] = (2021, 2022, 2023, 2024, 2025, 2026),
    inputs_mod=None,
    chunk_size: int = 100,
) -> dict:
    """Batch-backfill OpenDART fnlttMultiAcnt across all symbols in `symbols_meta`."""
    mod = inputs_mod or mnf_inputs
    if not dart_key:
        return {"status": "skipped_missing_key", "rows_written": 0}

    corp_table = mod.dart_corp_table(dart_key)
    sym_rows = [r["symbol"] for r in conn.execute("SELECT symbol FROM symbols_meta ORDER BY symbol").fetchall()]
    corp_to_symbol: dict[str, str] = {}
    updates = []
    for sym in sym_rows:
        info = corp_table.get(sym)
        if info:
            corp_to_symbol[info["corp_code"]] = sym
            updates.append((info["corp_code"], sym))
    if updates:
        conn.executemany("UPDATE symbols_meta SET corp_code=? WHERE symbol=?", updates)
        conn.commit()

    all_corps = sorted(corp_to_symbol.keys())
    chunks = [all_corps[i:i + chunk_size] for i in range(0, len(all_corps), chunk_size)]
    requests_made = 0
    rows_written = 0
    errors: list[str] = []

    for yr in years:
        for reprt in REPRT_CODES:
            for idx, chunk in enumerate(chunks):
                ck = f"dart:multi:{yr}:{reprt}:{idx}"
                if _get_checkpoint(conn, ck) == "ok":
                    continue
                try:
                    raw_rows = mod.dart_multi_account(chunk, yr, reprt, dart_key)
                    requests_made += 1
                    agg = _aggregate_dart_rows(raw_rows, corp_to_symbol)
                    if agg:
                        conn.executemany(
                            """INSERT INTO financials_pit(
                                symbol, corp_code, bsns_year, reprt_code, fs_div, rcept_no, rcept_dt,
                                revenue, operating_profit, net_income, total_assets, total_liabilities,
                                total_equity, paid_in_capital, ocf, accounts_receivable, inventory,
                                audit_opinion, source_endpoint
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(symbol, bsns_year, reprt_code, fs_div, rcept_no) DO UPDATE SET
                                revenue=COALESCE(excluded.revenue, financials_pit.revenue),
                                operating_profit=COALESCE(excluded.operating_profit, financials_pit.operating_profit),
                                net_income=COALESCE(excluded.net_income, financials_pit.net_income),
                                total_assets=COALESCE(excluded.total_assets, financials_pit.total_assets),
                                total_liabilities=COALESCE(excluded.total_liabilities, financials_pit.total_liabilities),
                                total_equity=COALESCE(excluded.total_equity, financials_pit.total_equity),
                                paid_in_capital=COALESCE(excluded.paid_in_capital, financials_pit.paid_in_capital),
                                ocf=COALESCE(financials_pit.ocf, excluded.ocf),
                                accounts_receivable=COALESCE(financials_pit.accounts_receivable, excluded.accounts_receivable),
                                inventory=COALESCE(financials_pit.inventory, excluded.inventory),
                                audit_opinion=COALESCE(financials_pit.audit_opinion, excluded.audit_opinion)""",
                            agg,
                        )
                    _set_checkpoint(conn, ck, "ok", len(agg), "")
                    rows_written += len(agg)
                except mod.InputError as exc:
                    requests_made += 1
                    _set_checkpoint(conn, ck, exc.status, 0, str(exc)[:160])
                    errors.append(f"{ck}:{exc}")
                    if exc.status == "access_required":
                        conn.commit()
                        return {"status": "access_required", "requests_made": requests_made, "rows_written": rows_written, "errors": errors[:10]}
                if requests_made % 25 == 0:
                    conn.commit()
                    print(f"[dart-multi] requests={requests_made} rows={rows_written} errors={len(errors)}", flush=True)

    conn.commit()
    return {
        "status": "ok" if not errors else "partial",
        "matched_corps": len(all_corps),
        "requests_made": requests_made,
        "rows_written": rows_written,
        "error_count": len(errors),
        "errors_sample": errors[:10],
    }


def backfill_dart_detail(
    conn: sqlite3.Connection,
    dart_key: str,
    *,
    start: date,
    end: date,
    top_n: int = 250,
    max_requests: int = 2500,
    years: tuple[int, ...] = (2022, 2023, 2024, 2025, 2026),
    inputs_mod=None,
) -> dict:
    """Budget-capped resumable backfill of OCF/AR/inventory + dilution events for top-N liquid symbols."""
    mod = inputs_mod or mnf_inputs
    if not dart_key:
        return {"status": "skipped_missing_key", "requests_made": 0, "fin_rows": 0, "event_rows": 0}

    top_rows = conn.execute(
        """SELECT d.symbol, m.corp_code, AVG(d.turnover_krw) AS avg_turnover
           FROM daily_ohlcv d
           JOIN symbols_meta m ON m.symbol = d.symbol
           WHERE d.state = 'traded' AND m.corp_code IS NOT NULL AND m.corp_code != ''
           GROUP BY d.symbol
           ORDER BY avg_turnover DESC
           LIMIT ?""",
        (int(top_n),),
    ).fetchall()

    requests_made = 0
    fin_rows = 0
    event_rows = 0
    errors: list[str] = []

    for r in top_rows:
        sym, corp = r["symbol"], r["corp_code"]
        corp_map = {corp: sym}
        for yr in years:
            for reprt in REPRT_CODES:
                if requests_made >= max_requests:
                    conn.commit()
                    return {
                        "status": "budget_reached",
                        "requests_made": requests_made,
                        "fin_rows": fin_rows,
                        "event_rows": event_rows,
                        "error_count": len(errors),
                    }
                ck = f"dart:detail:{sym}:{yr}:{reprt}"
                if _get_checkpoint(conn, ck) == "ok":
                    continue
                try:
                    raw_rows = mod.dart_single_account_all(corp, yr, reprt, "CFS", dart_key)
                    requests_made += 1
                    if not raw_rows and requests_made < max_requests:
                        raw_rows = mod.dart_single_account_all(corp, yr, reprt, "OFS", dart_key)
                        requests_made += 1
                    agg = _aggregate_dart_rows(raw_rows, corp_map)
                    if agg:
                        conn.executemany(
                            """INSERT INTO financials_pit(
                                symbol, corp_code, bsns_year, reprt_code, fs_div, rcept_no, rcept_dt,
                                revenue, operating_profit, net_income, total_assets, total_liabilities,
                                total_equity, paid_in_capital, ocf, accounts_receivable, inventory,
                                audit_opinion, source_endpoint
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(symbol, bsns_year, reprt_code, fs_div, rcept_no) DO UPDATE SET
                                ocf=COALESCE(excluded.ocf, financials_pit.ocf),
                                accounts_receivable=COALESCE(excluded.accounts_receivable, financials_pit.accounts_receivable),
                                inventory=COALESCE(excluded.inventory, financials_pit.inventory),
                                revenue=COALESCE(financials_pit.revenue, excluded.revenue),
                                operating_profit=COALESCE(financials_pit.operating_profit, excluded.operating_profit),
                                net_income=COALESCE(financials_pit.net_income, excluded.net_income),
                                total_assets=COALESCE(financials_pit.total_assets, excluded.total_assets),
                                total_liabilities=COALESCE(financials_pit.total_liabilities, excluded.total_liabilities),
                                total_equity=COALESCE(financials_pit.total_equity, excluded.total_equity),
                                paid_in_capital=COALESCE(financials_pit.paid_in_capital, excluded.paid_in_capital)""",
                            agg,
                        )
                        fin_rows += len(agg)
                    _set_checkpoint(conn, ck, "ok", len(agg), "")
                except mod.InputError as exc:
                    requests_made += 1
                    _set_checkpoint(conn, ck, exc.status, 0, str(exc)[:160])
                    errors.append(f"{ck}:{exc}")
                    if exc.status == "access_required":
                        conn.commit()
                        return {"status": "access_required", "requests_made": requests_made, "fin_rows": fin_rows, "event_rows": event_rows}

        if requests_made + 3 <= max_requests:
            ev_ck = f"dart:dil:{sym}:{start.isoformat()}:{end.isoformat()}"
            if _get_checkpoint(conn, ev_ck) != "ok":
                try:
                    evs = mod.dart_dilution_events(corp, start, end, dart_key)
                    requests_made += 3
                    batch = [
                        (
                            ev["rcept_no"], sym, corp, ev["event_type"], ev["rcept_dt"],
                            str((ev.get("raw") or {}).get("ic_mthn") or ev["event_type"]),
                            None, None, json.dumps(ev.get("raw") or {}, ensure_ascii=False),
                        )
                        for ev in evs
                    ]
                    if batch:
                        conn.executemany(
                            """INSERT OR REPLACE INTO corporate_events(
                                rcept_no, symbol, corp_code, event_type, rcept_dt,
                                title, amount_krw, shares, raw_json
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                            batch,
                        )
                        event_rows += len(batch)
                    _set_checkpoint(conn, ev_ck, "ok", len(batch), "")
                except mod.InputError as exc:
                    requests_made += 1
                    _set_checkpoint(conn, ev_ck, exc.status, 0, str(exc)[:160])
                    errors.append(f"{ev_ck}:{exc}")

        if requests_made % 100 == 0:
            conn.commit()

    conn.commit()
    return {
        "status": "ok" if not errors else "partial",
        "requests_made": requests_made,
        "fin_rows": fin_rows,
        "event_rows": event_rows,
        "error_count": len(errors),
        "errors_sample": errors[:10],
    }


def query_financials_as_of(conn: sqlite3.Connection, symbol: str, as_of_day: str) -> list[dict]:
    """Strict PIT query: returns ONLY financials whose `rcept_dt <= as_of_day`."""
    rows = conn.execute(
        """SELECT * FROM financials_pit
           WHERE symbol = ? AND rcept_dt <= ?
           ORDER BY rcept_dt DESC, bsns_year DESC, reprt_code DESC""",
        (symbol, as_of_day),
    ).fetchall()
    return [dict(r) for r in rows]


def query_macro_as_of(conn: sqlite3.Connection, series_id: str, as_of_day: str) -> dict | None:
    """Strict PIT query: returns latest macro observation with `available_date <= as_of_day`."""
    row = conn.execute(
        """SELECT * FROM macro_pit
           WHERE series_id = ? AND available_date <= ?
           ORDER BY obs_date DESC
           LIMIT 1""",
        (series_id, as_of_day),
    ).fetchone()
    return dict(row) if row else None


def export_qlib(conn: sqlite3.Connection, out_dir: Path) -> dict:
    """Export adjusted daily bars, calendar, and delisting-preserving instrument spans for Qlib."""
    out = Path(out_dir)
    csv_dir = out / "features_csv"
    cal_dir = out / "calendars"
    inst_dir = out / "instruments"
    for d in (csv_dir, cal_dir, inst_dir):
        d.mkdir(parents=True, exist_ok=True)

    days = [r["day"] for r in conn.execute("SELECT DISTINCT day FROM daily_ohlcv ORDER BY day").fetchall()]
    (cal_dir / "day.txt").write_text("\n".join(days) + ("\n" if days else ""), encoding="utf-8")

    meta_rows = conn.execute(
        "SELECT symbol, first_seen_day, last_seen_day FROM symbols_meta ORDER BY symbol"
    ).fetchall()
    inst_lines = [f"{r['symbol']}\t{r['first_seen_day']}\t{r['last_seen_day']}" for r in meta_rows if r["first_seen_day"] and r["last_seen_day"]]
    (inst_dir / "all.txt").write_text("\n".join(inst_lines) + ("\n" if inst_lines else ""), encoding="utf-8")

    symbols_exported = 0
    for r in meta_rows:
        sym = r["symbol"]
        bars = conn.execute(
            """SELECT day, adj_open, adj_high, adj_low, adj_close, volume, adj_factor, turnover_krw
               FROM daily_ohlcv
               WHERE symbol = ? AND adj_close IS NOT NULL AND adj_close > 0
               ORDER BY day""",
            (sym,),
        ).fetchall()
        if not bars:
            continue
        lines = ["date,open,high,low,close,volume,factor,turnover"]
        for b in bars:
            lines.append(
                f"{b['day']},{b['adj_open']},{b['adj_high']},{b['adj_low']},{b['adj_close']},{b['volume']},{b['adj_factor']},{b['turnover_krw']}"
            )
        (csv_dir / f"{sym}.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        symbols_exported += 1

    return {
        "status": "ok",
        "out_dir": str(out),
        "calendar_days": len(days),
        "instruments": len(inst_lines),
        "csv_files": symbols_exported,
        "order_authorized": False,
    }


def db_stats(conn: sqlite3.Connection) -> dict:
    """Return concise summary counts for the PIT SQLite database."""
    daily_count = conn.execute("SELECT COUNT(*) FROM daily_ohlcv").fetchone()[0]
    day_range = conn.execute("SELECT MIN(day), MAX(day), COUNT(DISTINCT day) FROM daily_ohlcv").fetchone()
    sym_total = conn.execute("SELECT COUNT(*) FROM symbols_meta").fetchone()[0]
    sym_delisted = conn.execute("SELECT COUNT(*) FROM symbols_meta WHERE is_delisted = 1").fetchone()[0]
    sym_managed = conn.execute("SELECT COUNT(*) FROM symbols_meta WHERE ever_managed = 1").fetchone()[0]
    sym_fin = conn.execute("SELECT COUNT(*) FROM symbols_meta WHERE is_financial = 1").fetchone()[0]
    idx_count = conn.execute("SELECT COUNT(*) FROM index_ohlcv").fetchone()[0]
    fin_count = conn.execute("SELECT COUNT(*) FROM financials_pit").fetchone()[0]
    fin_ocf = conn.execute("SELECT COUNT(*) FROM financials_pit WHERE ocf IS NOT NULL").fetchone()[0]
    ev_count = conn.execute("SELECT COUNT(*) FROM corporate_events").fetchone()[0]
    macro_count = conn.execute("SELECT COUNT(*) FROM macro_pit").fetchone()[0]
    macro_series = conn.execute("SELECT COUNT(DISTINCT series_id) FROM macro_pit").fetchone()[0]
    return {
        "status": "ok",
        "daily_ohlcv_rows": daily_count,
        "min_day": day_range[0],
        "max_day": day_range[1],
        "trading_days": day_range[2],
        "symbols_total": sym_total,
        "symbols_delisted": sym_delisted,
        "symbols_ever_managed": sym_managed,
        "symbols_financial": sym_fin,
        "index_ohlcv_rows": idx_count,
        "financials_pit_rows": fin_count,
        "financials_with_ocf": fin_ocf,
        "corporate_events_rows": ev_count,
        "macro_pit_rows": macro_count,
        "macro_distinct_series": macro_series,
        "order_authorized": False,
    }


def _parse_signed_int(raw) -> int | None:
    if raw in (None, "", "-", "."):
        return None
    cleaned = str(raw).replace(",", "").strip()
    if not cleaned:
        return None
    try:
        return int(cleaned)
    except ValueError:
        try:
            return int(float(cleaned))
        except ValueError:
            return None


def _fetch_naver_investor_flow_symbol(
    symbol: str,
    *,
    start_day: str,
    end_day: str,
    page_size: int = 60,
    max_pages: int = 25,
    pause_s: float = 0.05,
) -> list[tuple]:
    from urllib.request import Request, urlopen

    cursor = end_day.replace("-", "")
    seen: dict[str, tuple] = {}
    for _ in range(max_pages):
        url = f"https://m.stock.naver.com/api/stock/{symbol}/trend?bizdate={cursor}&pageSize={page_size}&page=1"
        req = Request(url, headers={"User-Agent": "Mozilla/5.0 (InvestmentOS/2.4)"})
        try:
            with urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read(262144).decode("utf-8", errors="replace"))
        except Exception:
            break
        if not isinstance(data, list) or not data:
            break
        oldest_raw = ""
        added = 0
        for row in data:
            if not isinstance(row, dict):
                continue
            d_raw = str(row.get("bizdate") or "").strip()
            if len(d_raw) != 8 or not d_raw.isdigit():
                continue
            if not oldest_raw or d_raw < oldest_raw:
                oldest_raw = d_raw
            d_iso = f"{d_raw[:4]}-{d_raw[4:6]}-{d_raw[6:8]}"
            if d_iso < start_day or d_iso > end_day or d_iso in seen:
                continue
            f_qty = _parse_signed_int(row.get("foreignerPureBuyQuant"))
            i_qty = _parse_signed_int(row.get("organPureBuyQuant"))
            r_qty = _parse_signed_int(row.get("individualPureBuyQuant"))
            cl = _parse_num(row.get("closePrice"))
            f_krw = int(round(f_qty * cl)) if (f_qty is not None and cl is not None) else None
            i_krw = int(round(i_qty * cl)) if (i_qty is not None and cl is not None) else None
            r_krw = int(round(r_qty * cl)) if (r_qty is not None and cl is not None) else None
            seen[d_iso] = (symbol, d_iso, f_qty, f_krw, i_qty, i_krw, r_qty, r_krw, "naver_trend_api")
            added += 1
        if not oldest_raw:
            break
        oldest_iso = f"{oldest_raw[:4]}-{oldest_raw[4:6]}-{oldest_raw[6:8]}"
        if oldest_iso <= start_day or (added == 0 and len(data) < page_size):
            break
        next_cursor = (date.fromisoformat(oldest_iso) - timedelta(days=1)).strftime("%Y%m%d")
        if next_cursor >= cursor:
            break
        cursor = next_cursor
        if pause_s > 0:
            time.sleep(pause_s)
    return [seen[k] for k in sorted(seen.keys())]


def backfill_investor_flow(
    conn: sqlite3.Connection,
    *,
    start_day: str = "2022-01-01",
    end_day: str | None = None,
    top_n: int = 300,
    workers: int = 6,
    force: bool = False,
) -> dict[str, object]:
    """Backfill 5-year post-close foreign/institution/retail net flows for top-N liquid KRX stocks."""
    max_d_row = conn.execute("SELECT MAX(day) FROM daily_ohlcv").fetchone()
    eff_end = end_day or (str(max_d_row[0]) if max_d_row and max_d_row[0] else datetime.now(SEOUL).date().isoformat())

    # Pick top-N non-delisted symbols by recent 20-day median/avg turnover
    recent_days = [
        str(r[0])
        for r in conn.execute("SELECT DISTINCT day FROM daily_ohlcv WHERE day <= ? ORDER BY day DESC LIMIT 20", (eff_end,)).fetchall()
    ]
    if not recent_days:
        return {"status": "no_ohlcv", "symbols": 0, "rows": 0}
    min_recent = recent_days[-1]
    sym_rows = conn.execute(
        """SELECT d.symbol, AVG(COALESCE(d.turnover_krw, 0)) AS avg_to
           FROM daily_ohlcv d
           JOIN symbols_meta m ON m.symbol = d.symbol
           WHERE d.day >= ? AND d.day <= ?
             AND COALESCE(m.is_delisted, 0) = 0
           GROUP BY d.symbol
           ORDER BY avg_to DESC
           LIMIT ?""",
        (min_recent, eff_end, int(top_n)),
    ).fetchall()
    target_syms = [str(r[0]) for r in sym_rows]

    done_keys: set[str] = set()
    if not force:
        for (tk,) in conn.execute(
            "SELECT task_key FROM ingest_checkpoints WHERE task_key LIKE 'invflow:%' AND status = 'ok'"
        ).fetchall():
            done_keys.add(str(tk).split(":", 1)[1])
    todo = [s for s in target_syms if s not in done_keys]
    print(f"[invflow] targets={len(target_syms)} done={len(target_syms)-len(todo)} todo={len(todo)} range={start_day}..{eff_end}", flush=True)

    total_rows = 0
    ok_syms = 0
    failed_syms: list[str] = []
    started = time.time()

    with ThreadPoolExecutor(max_workers=max(1, min(workers, 8))) as pool:
        futs = {
            pool.submit(_fetch_naver_investor_flow_symbol, sym, start_day=start_day, end_day=eff_end): sym
            for sym in todo
        }
        for idx, fut in enumerate(as_completed(futs), 1):
            sym = futs[fut]
            try:
                rows = fut.result()
            except Exception as exc:
                failed_syms.append(f"{sym}:{type(exc).__name__}")
                continue
            if rows:
                conn.executemany(
                    """INSERT OR REPLACE INTO investor_flow_pit
                       (symbol, day, foreign_net_qty, foreign_net_krw, inst_net_qty, inst_net_krw, retail_net_qty, retail_net_krw, source)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    rows,
                )
                conn.execute(
                    """INSERT OR REPLACE INTO ingest_checkpoints (task_key, status, row_count, updated_at, detail)
                       VALUES (?, 'ok', ?, ?, ?)""",
                    (f"invflow:{sym}", len(rows), _now_kst(), f"{start_day}..{eff_end}"),
                )
                total_rows += len(rows)
                ok_syms += 1
            else:
                failed_syms.append(f"{sym}:empty")
            if idx % 25 == 0 or idx == len(todo):
                conn.commit()
                elapsed = time.time() - started
                print(f"[invflow] {idx}/{len(todo)} ok={ok_syms} fail={len(failed_syms)} rows={total_rows:,} elapsed={elapsed:.1f}s", flush=True)
    conn.commit()
    db_rows = int(conn.execute("SELECT COUNT(*) FROM investor_flow_pit").fetchone()[0] or 0)
    db_syms = int(conn.execute("SELECT COUNT(DISTINCT symbol) FROM investor_flow_pit").fetchone()[0] or 0)
    return {
        "status": "ok",
        "range": f"{start_day}..{eff_end}",
        "top_n": len(target_syms),
        "newly_fetched_symbols": ok_syms,
        "newly_inserted_rows": total_rows,
        "failed_count": len(failed_syms),
        "failed_sample": failed_syms[:10],
        "total_db_rows": db_rows,
        "total_db_symbols": db_syms,
        "order_authorized": False,
    }


KSIC_TO_KRX_SECTOR: dict[str, str] = {
    "01": "농림·광업", "02": "농림·광업", "03": "농림·광업", "05": "농림·광업",
    "06": "농림·광업", "07": "농림·광업", "08": "농림·광업", "09": "농림·광업",
    "10": "음식료·담배", "11": "음식료·담배", "12": "음식료·담배",
    "13": "섬유·의류", "14": "섬유·의류", "15": "섬유·의류",
    "16": "종이·목재", "17": "종이·목재", "18": "종이·목재",
    "19": "화학", "20": "화학", "22": "화학",
    "21": "제약",
    "23": "비금속",
    "24": "금속", "25": "금속",
    "26": "전기·전자", "28": "전기·전자",
    "27": "의료·정밀기기",
    "29": "기계·장비",
    "30": "운송장비·부품", "31": "운송장비·부품",
    "32": "기타제조", "33": "기타제조", "34": "기타제조",
    "35": "전기가스", "36": "전기가스",
    "37": "환경·폐기물", "38": "환경·폐기물", "39": "환경·폐기물",
    "41": "건설", "42": "건설",
    "45": "유통", "46": "유통", "47": "유통",
    "49": "운송·창고", "50": "운송·창고", "51": "운송·창고", "52": "운송·창고",
    "55": "숙박·음식", "56": "숙박·음식",
    "58": "IT서비스·미디어", "59": "IT서비스·미디어", "60": "IT서비스·미디어",
    "61": "IT서비스·미디어", "62": "IT서비스·미디어", "63": "IT서비스·미디어",
    "64": "금융",
    "65": "보험",
    "66": "증권",
    "68": "부동산·리츠",
    "70": "서비스·지주", "71": "서비스·지주", "72": "서비스·지주", "73": "서비스·지주",
    "74": "서비스·지주", "75": "서비스·지주", "76": "서비스·지주",
    "85": "서비스·교육·레저", "86": "서비스·교육·레저", "87": "서비스·교육·레저",
    "90": "서비스·교육·레저", "91": "서비스·교육·레저", "95": "서비스·교육·레저", "96": "서비스·교육·레저",
}


def map_ksic_to_krx_sector(induty_code: str | None, name: str | None = None) -> str:
    """Map OpenDART KSIC `induty_code` (+ name hints for SPAC/REIT) to KRX sector taxonomy."""
    nm = str(name or "")
    code = str(induty_code or "").strip()
    if "스팩" in nm or code == "64992":
        return "스팩"
    if "리츠" in nm:
        return "부동산·리츠"
    if code.startswith(("6612", "6611", "6619")) or code.startswith("661"):
        return "증권"
    if len(code) >= 2 and code[:2] in KSIC_TO_KRX_SECTOR:
        return KSIC_TO_KRX_SECTOR[code[:2]]
    if "지주" in nm or "홀딩스" in nm:
        return "서비스·지주"
    return "기타"


def _preferred_inherit_sectors(conn: sqlite3.Connection) -> int:
    """Inherit sector_code/sector_name/is_financial from common share (XXXXX0) to preferred shares."""
    rows = conn.execute(
        """SELECT symbol, name FROM symbols_meta
           WHERE COALESCE(sector_name, '') = '' AND LENGTH(symbol) = 6 AND SUBSTR(symbol, 6, 1) != '0'"""
    ).fetchall()
    common_rows = conn.execute(
        "SELECT symbol, sector_code, sector_name, is_financial FROM symbols_meta WHERE COALESCE(sector_name, '') != ''"
    ).fetchall()
    common_map = {str(r["symbol"]): (r["sector_code"], r["sector_name"], r["is_financial"]) for r in common_rows}
    updates = []
    now_iso = _now_kst()
    for r in rows:
        sym = str(r["symbol"])
        base_sym = sym[:5] + "0"
        if base_sym in common_map:
            sc, sn, isf = common_map[base_sym]
            updates.append((sc, sn, int(isf or 0), now_iso, sym))
    if updates:
        conn.executemany(
            "UPDATE symbols_meta SET sector_code=?, sector_name=?, is_financial=?, updated_at=? WHERE symbol=?",
            updates,
        )
        conn.commit()
    return len(updates)


def _sector_coverage_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for label, where_sql in (
        ("delisted", "is_delisted = 1"),
        ("active", "is_delisted = 0"),
        ("overall", "1 = 1"),
    ):
        row = conn.execute(
            f"""SELECT COUNT(*) AS tot,
                       SUM(CASE WHEN COALESCE(sector_name, '') != '' THEN 1 ELSE 0 END) AS ok
                FROM symbols_meta WHERE {where_sql}"""
        ).fetchone()
        tot = int(row["tot"] or 0)
        ok = int(row["ok"] or 0)
        out[f"{label}_total"] = tot
        out[f"{label}_with_sector"] = ok
        out[f"{label}_coverage_pct"] = round(ok / tot * 100.0, 2) if tot > 0 else 0.0
    return out


def backfill_sectors_from_opendart(
    conn: sqlite3.Connection,
    dart_key: str,
    *,
    max_workers: int = 6,
    inputs_mod=None,
) -> dict[str, Any]:
    """Backfill missing `symbols_meta.sector_name` via SPAC/REIT tags, preferred inheritance & OpenDART `company.json`."""
    mod = inputs_mod or mnf_inputs
    now_iso = _now_kst()
    before_stats = _sector_coverage_stats(conn)

    # Pass 1a: SPAC / REIT tagging (zero API calls)
    spac_n = conn.execute(
        """UPDATE symbols_meta
           SET sector_code = 'SPAC', sector_name = '스팩', is_financial = 0, updated_at = ?
           WHERE COALESCE(sector_name, '') = '' AND name LIKE '%스팩%'""",
        (now_iso,),
    ).rowcount
    reit_n = conn.execute(
        """UPDATE symbols_meta
           SET sector_code = 'REIT', sector_name = '부동산·리츠', is_financial = 0, updated_at = ?
           WHERE COALESCE(sector_name, '') = '' AND name LIKE '%리츠%'""",
        (now_iso,),
    ).rowcount
    conn.commit()

    # Pass 1b: Preferred-share inheritance from already-filled common shares
    pref_pass1 = _preferred_inherit_sectors(conn)

    # Pass 2: OpenDART company.json for remaining missing symbols with corp_code
    done_keys = {
        str(r[0])
        for r in conn.execute(
            "SELECT task_key FROM ingest_checkpoints WHERE task_key LIKE 'dart:company:%' AND status IN ('ok', 'nodata')"
        ).fetchall()
    }
    todo_rows = conn.execute(
        """SELECT symbol, corp_code, name, sector_code
           FROM symbols_meta
           WHERE COALESCE(sector_name, '') = ''
             AND corp_code IS NOT NULL AND corp_code != ''
           ORDER BY is_delisted DESC, symbol"""
    ).fetchall()
    todo = [dict(r) for r in todo_rows if f"dart:company:{r['symbol']}" not in done_keys]
    print(f"[sector-backfill] pass1 spac={spac_n} reit={reit_n} pref={pref_pass1} | dart_todo={len(todo)}", flush=True)

    dart_updated = 0
    dart_nodata = 0
    errors: list[str] = []
    quota_aborted = False
    started = time.time()

    if todo and dart_key:
        def _fetch_one(row: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            return row, mod.dart_company_overview(str(row["corp_code"]), dart_key)

        workers = max(1, min(int(max_workers), 6))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_fetch_one, row) for row in todo]
            for idx, fut in enumerate(as_completed(futs), 1):
                try:
                    row, ov = fut.result()
                except Exception as exc:
                    msg = f"{type(exc).__name__}:{exc}"
                    errors.append(msg)
                    if "020" in msg or "quota" in msg.lower() or "한도" in msg:
                        quota_aborted = True
                        for rest in futs:
                            rest.cancel()
                        break
                    continue

                sym = str(row["symbol"])
                ck = f"dart:company:{sym}"
                ind_code = str(ov.get("induty_code") or "").strip()
                if ov.get("status") == "013" or not ind_code:
                    mapped = map_ksic_to_krx_sector(ind_code, row.get("name"))
                    if mapped != "기타":
                        conn.execute(
                            "UPDATE symbols_meta SET sector_name=?, is_financial=?, updated_at=? WHERE symbol=?",
                            (mapped, _is_financial_sector(mapped), _now_kst(), sym),
                        )
                        dart_updated += 1
                        _set_checkpoint(conn, ck, "ok", 1, f"name_fallback:{mapped}")
                    else:
                        dart_nodata += 1
                        _set_checkpoint(conn, ck, "nodata", 0, f"status={ov.get('status')}")
                else:
                    mapped = map_ksic_to_krx_sector(ind_code, row.get("name"))
                    old_sc = str(row.get("sector_code") or "")
                    new_sc = old_sc if (old_sc and old_sc != "0000") else f"KSIC:{ind_code}"
                    conn.execute(
                        "UPDATE symbols_meta SET sector_code=?, sector_name=?, is_financial=?, updated_at=? WHERE symbol=?",
                        (new_sc, mapped, _is_financial_sector(mapped), _now_kst(), sym),
                    )
                    dart_updated += 1
                    _set_checkpoint(conn, ck, "ok", 1, f"{ind_code}->{mapped}")

                if idx % 50 == 0 or idx == len(todo):
                    conn.commit()
                    elapsed = time.time() - started
                    print(
                        f"[sector-backfill] {idx}/{len(todo)} ok={dart_updated} nodata={dart_nodata} err={len(errors)} elapsed={elapsed:.1f}s",
                        flush=True,
                    )
        conn.commit()

    # Pass 3: Re-run preferred inheritance after common stocks filled
    pref_pass3 = _preferred_inherit_sectors(conn)
    after_stats = _sector_coverage_stats(conn)

    return {
        "status": "quota_aborted" if quota_aborted else ("ok" if not errors else "partial"),
        "quota_aborted": quota_aborted,
        "spac_tagged": spac_n,
        "reit_tagged": reit_n,
        "preferred_inherited_pass1": pref_pass1,
        "preferred_inherited_pass3": pref_pass3,
        "dart_todo": len(todo),
        "dart_updated": dart_updated,
        "dart_nodata": dart_nodata,
        "error_count": len(errors),
        "errors_sample": errors[:10],
        "before": before_stats,
        "after": after_stats,
        "order_authorized": False,
    }


def _load_keys(env_file: Path | None) -> tuple[str, str, str]:
    file_env = mnf_ingest.load_private_env_file(env_file) if env_file else {}
    krx_key = os.environ.get("KRX_API_KEY") or file_env.get("KRX_API_KEY", "")
    dart_key = os.environ.get("OPENDART_API_KEY") or file_env.get("OPENDART_API_KEY", "")
    ecos_key = os.environ.get("ECOS_API_KEY") or file_env.get("ECOS_API_KEY", "")
    return krx_key, dart_key, ecos_key


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    for name in ("backfill", "update"):
        p = sub.add_parser(name)
        p.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
        p.add_argument("--env-file", type=Path, default=mnf_ingest.DEFAULT_USER_ENV)
        p.add_argument("--start", default="2022-01-01" if name == "backfill" else "")
        p.add_argument("--end", default=datetime.now(SEOUL).date().isoformat())
        p.add_argument("--workers", type=int, default=4)
        p.add_argument("--detail-top-n", type=int, default=250)
        p.add_argument("--max-dart-requests", type=int, default=2500)
        p.add_argument("--skip-dart", action="store_true")
        p.add_argument("--skip-macro", action="store_true")
        p.add_argument("--skip-indices", action="store_true")

    ep = sub.add_parser("export-qlib")
    ep.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    ep.add_argument("--out", type=Path, default=DEFAULT_QLIB_DIR)

    sp = sub.add_parser("stats")
    sp.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)

    ip = sub.add_parser("investor-flow")
    ip.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    ip.add_argument("--top-n", type=int, default=300)
    ip.add_argument("--start", default="2022-01-01")
    ip.add_argument("--end", default="")
    ip.add_argument("--workers", type=int, default=6)
    ip.add_argument("--force", action="store_true")

    bsp = sub.add_parser("backfill-sectors")
    bsp.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    bsp.add_argument("--env-file", type=Path, default=mnf_ingest.DEFAULT_USER_ENV)
    bsp.add_argument("--workers", type=int, default=6)

    args = parser.parse_args(argv)
    conn = init_db(args.db)
    try:
        if args.cmd == "stats":
            print(json.dumps(db_stats(conn), ensure_ascii=False, indent=2))
            return 0
        if args.cmd == "backfill-sectors":
            _krx_key, dart_key, _ecos_key = _load_keys(args.env_file)
            print(json.dumps(backfill_sectors_from_opendart(
                conn,
                dart_key,
                max_workers=args.workers,
            ), ensure_ascii=False, indent=2))
            return 0
        if args.cmd == "investor-flow":
            print(json.dumps(backfill_investor_flow(
                conn,
                start_day=args.start,
                end_day=(args.end or None),
                top_n=args.top_n,
                workers=args.workers,
                force=args.force,
            ), ensure_ascii=False, indent=2))
            return 0
        if args.cmd == "export-qlib":
            print(json.dumps(export_qlib(conn, args.out), ensure_ascii=False, indent=2))
            return 0

        krx_key, dart_key, ecos_key = _load_keys(args.env_file)
        end_d = date.fromisoformat(args.end)
        if args.cmd == "update" and not args.start:
            max_day = conn.execute("SELECT MAX(day) FROM daily_ohlcv").fetchone()[0]
            start_d = (date.fromisoformat(max_day) - timedelta(days=5)) if max_day else (end_d - timedelta(days=30))
        else:
            start_d = date.fromisoformat(args.start)

        summary: dict[str, object] = {"cmd": args.cmd, "start": start_d.isoformat(), "end": end_d.isoformat()}
        print(f"[pit] KRX daily backfill {start_d}..{end_d}", flush=True)
        summary["krx"] = backfill_krx_daily(conn, start_d, end_d, krx_key, workers=args.workers)
        summary["symbols_meta"] = refresh_symbols_meta(conn)
        summary["adjustments"] = recompute_adjustments(conn)

        if not args.skip_indices:
            print("[pit] FDR index backfill", flush=True)
            summary["indices"] = backfill_indices(conn, start_d, end_d)
        if not args.skip_macro:
            print("[pit] FRED/ECOS macro backfill", flush=True)
            summary["macro"] = backfill_macro(conn, start_d, end_d, ecos_key=ecos_key)
        if not args.skip_dart:
            dart_multi_years = tuple(range(max(2015, start_d.year - 1), end_d.year + 1))
            dart_detail_years = tuple(range(max(2015, start_d.year), end_d.year + 1))
            print(f"[pit] OpenDART multi-account PIT backfill years={dart_multi_years[0]}..{dart_multi_years[-1]}", flush=True)
            summary["dart_multi"] = backfill_dart_multi(conn, dart_key, years=dart_multi_years)
            if args.detail_top_n > 0 and args.max_dart_requests > 0:
                print(f"[pit] OpenDART detail backfill top_n={args.detail_top_n}", flush=True)
                summary["dart_detail"] = backfill_dart_detail(
                    conn,
                    dart_key,
                    start=start_d,
                    end=end_d,
                    top_n=args.detail_top_n,
                    max_requests=args.max_dart_requests,
                    years=dart_detail_years,
                )
        summary["stats"] = db_stats(conn)
        summary["order_authorized"] = False
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
