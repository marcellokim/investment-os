"""Weekday post-close top-N liquid KRX 1-minute bar archiver (pure stdlib).

Reads `minute_history` exclusively through the local read-only KIS market socket
(`/run/kis-investment-market.sock`) and stores deduplicated gzipped JSONL archives
under `.local/datasets/krx-minute-1m/<YYYY-MM-DD>/<symbol>.jsonl.gz`.
Never submits orders or accesses broker accounts.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
import gzip
import json
import os
from pathlib import Path
import re
import time
from typing import Callable
from zoneinfo import ZoneInfo

from runtime.broker.kis_market_service import ADDRESS as MARKET_SOCKET, request as market_request
from runtime.core.common import locked, now, read, session, write
from runtime.ops import ingest as mnf_ingest
from runtime.ops import inputs as mnf_inputs

SEOUL = ZoneInfo("Asia/Seoul")
DEFAULT_DAILY_STORE = Path(__file__).resolve().parents[2] / ".local" / "daily"
DEFAULT_OUT_DIR = Path(__file__).resolve().parents[2] / ".local" / "datasets" / "krx-minute-1m"
FALLBACK_WATCH_SYMBOLS = ("005930", "000660", "005380", "035420")
_SYMBOL_RE = re.compile(r"[0-9]{6}")
_HHMMSS_RE = re.compile(r"[0-9]{6}")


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


def _parse_int(raw) -> int:
    if raw in (None, "", "-"):
        return 0
    cleaned = str(raw).replace(",", "").strip()
    try:
        return int(float(cleaned))
    except ValueError:
        return 0


def _step_back_one_minute(hhmmss: str) -> str:
    if not _HHMMSS_RE.fullmatch(hhmmss):
        return "090000"
    hh, mm, ss = int(hhmmss[:2]), int(hhmmss[2:4]), int(hhmmss[4:6])
    dt = datetime(2026, 1, 1, hh, mm, ss) - timedelta(minutes=1)
    if dt.day != 1 or dt.strftime("%H%M%S") < "090000":
        return "090000"
    return dt.strftime("%H%M%S")


def select_top_liquid_symbols(
    day_iso: str,
    *,
    top_n: int = 200,
    explicit_symbols: list[str] | tuple[str, ...] | None = None,
    store: Path | None = None,
    env_file: Path | None = mnf_ingest.DEFAULT_USER_ENV,
    inputs_mod=None,
) -> tuple[list[str], str]:
    """Select top-N liquid symbols via explicit list -> KRX daily rows -> ingest.json -> fallback."""
    if explicit_symbols:
        clean = list(dict.fromkeys(s for s in explicit_symbols if _SYMBOL_RE.fullmatch(s)))
        return clean[:top_n], "explicit_symbols"

    mod = inputs_mod or mnf_inputs
    target_date = date.fromisoformat(day_iso)

    # Try KRX daily rows for exact full-market turnover ranking
    try:
        file_env = mnf_ingest.load_private_env_file(env_file) if env_file else {}
        krx_key = os.environ.get("KRX_API_KEY") or file_env.get("KRX_API_KEY", "")
    except ValueError:
        krx_key = ""
    if krx_key:
        ranked: list[tuple[int, str]] = []
        for mkt in ("KOSPI", "KOSDAQ"):
            try:
                rows = mod.krx_daily_rows(mkt, target_date, krx_key)
                for row in rows:
                    sym = _extract_symbol(row)
                    if sym:
                        ranked.append((_parse_int(row.get("ACC_TRDVAL")), sym))
            except Exception:
                continue
        if ranked:
            ranked.sort(key=lambda item: (-item[0], item[1]))
            seen: set[str] = set()
            out: list[str] = []
            for _turnover, sym in ranked:
                if sym not in seen:
                    seen.add(sym)
                    out.append(sym)
                if len(out) >= top_n:
                    break
            return out, "krx_daily_turnover"

    # Fallback: cached ingest.json leaders
    if store is not None:
        ingest_path = Path(store) / "mnf" / "prep" / day_iso / "ingest.json"
        if ingest_path.is_file():
            try:
                snap = read(ingest_path)
                sl = snap.get("sector_leaders") or {}
                items: list[tuple[int, str]] = []
                for mkt in ("KOSPI", "KOSDAQ"):
                    m_data = sl.get(mkt) or {}
                    for sec in m_data.get("top_sectors_by_turnover") or []:
                        for leader in sec.get("leaders") or []:
                            sym = leader.get("symbol")
                            if isinstance(sym, str) and _SYMBOL_RE.fullmatch(sym):
                                items.append((_parse_int(leader.get("turnover_krw")), sym))
                if items:
                    items.sort(key=lambda x: (-x[0], x[1]))
                    dedup = list(dict.fromkeys(sym for _, sym in items))
                    return dedup[:top_n], "cached_ingest_leaders"
            except (OSError, ValueError, TypeError):
                pass

    return list(FALLBACK_WATCH_SYMBOLS)[:top_n], "fallback_watch_symbols"


def fetch_full_day_minute_bars(
    symbol: str,
    day_iso: str,
    *,
    requester: Callable[[dict], dict],
    max_pages: int = 6,
    pace_seconds: float = 0.05,
) -> list[dict]:
    """Paginate backward from 15:30:00 to 09:00:00 deduplicating bars by time."""
    by_time: dict[str, dict] = {}
    hour = "153000"
    for page in range(max_pages):
        reply = requester({
            "op": "minute_history",
            "symbol": symbol,
            "hour": hour,
            "date": day_iso,
        })
        if not isinstance(reply, dict) or reply.get("status") != "ok":
            break
        bars = reply.get("bars") or []
        if not bars:
            break
        added = 0
        min_time = None
        for bar in bars:
            if not isinstance(bar, dict):
                continue
            b_date = str(bar.get("date") or "")
            if b_date and b_date != day_iso:
                continue
            b_time = str(bar.get("time") or "").strip()
            if not b_time:
                continue
            if b_time not in by_time:
                by_time[b_time] = bar
                added += 1
            norm = b_time.replace(":", "")
            if _HHMMSS_RE.fullmatch(norm):
                if min_time is None or norm < min_time:
                    min_time = norm
        if added == 0 or min_time is None or min_time <= "090000":
            break
        next_hour = _step_back_one_minute(min_time)
        if next_hour >= hour:
            break
        hour = next_hour
        if pace_seconds > 0 and page + 1 < max_pages:
            time.sleep(pace_seconds)

    return [by_time[t] for t in sorted(by_time.keys())]


def archive_minute_bars(
    day_iso: str,
    *,
    out_dir: Path = DEFAULT_OUT_DIR,
    store: Path = DEFAULT_DAILY_STORE,
    top_n: int = 200,
    explicit_symbols: list[str] | tuple[str, ...] | None = None,
    limit: int | None = None,
    dry_run: bool = False,
    env_file: Path | None = mnf_ingest.DEFAULT_USER_ENV,
    inputs_mod=None,
    socket_requester: Callable[[dict], dict] | None = None,
) -> dict:
    """Resolve liquid symbols and archive 1-minute bars to gzipped JSONL files."""
    day_iso = session(day_iso)
    req = socket_requester if socket_requester is not None else (lambda payload: market_request(MARKET_SOCKET, payload))

    symbols, source = select_top_liquid_symbols(
        day_iso,
        top_n=top_n,
        explicit_symbols=explicit_symbols,
        store=store,
        env_file=env_file,
        inputs_mod=inputs_mod,
    )
    if limit is not None and limit > 0:
        symbols = symbols[:limit]

    if dry_run:
        health = {}
        try:
            health = req({"op": "health"})
        except Exception as exc:
            health = {"status": "unavailable", "reason": str(exc)[:120]}
        return {
            "status": "dry_run",
            "day": day_iso,
            "symbol_source": source,
            "symbols_selected": len(symbols),
            "symbols_sample": symbols[:10],
            "market_socket_health": health,
            "order_authorized": False,
        }

    day_dir = Path(out_dir) / day_iso
    day_dir.mkdir(parents=True, exist_ok=True)
    saved = 0
    total_bars = 0
    errors: list[dict] = []

    for sym in symbols:
        try:
            bars = fetch_full_day_minute_bars(sym, day_iso, requester=req)
            if not bars:
                errors.append({"symbol": sym, "reason": "empty_bars"})
                continue
            target = day_dir / f"{sym}.jsonl.gz"
            tmp = day_dir / f".{sym}.jsonl.gz.tmp"
            with gzip.open(tmp, "wt", encoding="utf-8") as fh:
                for bar in bars:
                    fh.write(json.dumps(bar, ensure_ascii=False, separators=(",", ":")) + "\n")
            tmp.replace(target)
            saved += 1
            total_bars += len(bars)
        except Exception as exc:
            errors.append({"symbol": sym, "reason": str(exc)[:120]})

    manifest = {
        "status": "ok" if saved == len(symbols) else ("partial" if saved > 0 else "unavailable"),
        "day": day_iso,
        "symbol_source": source,
        "symbols_requested": len(symbols),
        "symbols_saved": saved,
        "total_bars": total_bars,
        "errors": errors[:50],
        "error_count": len(errors),
        "archived_at_kst": now(),
        "order_authorized": False,
    }
    with locked(day_dir):
        write(day_dir / "manifest.json", manifest)
    return manifest


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", default=datetime.now(SEOUL).date().isoformat())
    parser.add_argument("--store", type=Path, default=DEFAULT_DAILY_STORE)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--top-n", type=int, default=200)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--symbols", nargs="*", default=None)
    parser.add_argument("--env-file", type=Path, default=mnf_ingest.DEFAULT_USER_ENV)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force-holiday", action="store_true")
    args = parser.parse_args(argv)

    if not args.force_holiday:
        from runtime.ops import ux_state
        is_open, reason = ux_state.is_krx_open_day(args.day)
        if not is_open:
            print(json.dumps({
                "status": "market_closed_silent",
                "holiday_silent": True,
                "day": args.day,
                "reason": reason,
                "order_authorized": False,
            }, ensure_ascii=False, indent=2))
            return 0

    result = archive_minute_bars(
        args.day,
        out_dir=args.out,
        store=args.store,
        top_n=args.top_n,
        explicit_symbols=args.symbols,
        limit=args.limit,
        dry_run=args.dry_run,
        env_file=args.env_file,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] in {"ok", "partial", "dry_run", "market_closed_silent"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
