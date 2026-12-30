"""Isolated external read-only ingest helpers for MNF Stage-1.

Runs separately from the AF_UNIX-restricted observer daemon, persisting
validated JSON snapshots under `<store>/mnf/prep/<day>/ingest.json`.
Never submits orders or accesses broker accounts.
"""

from __future__ import annotations

import argparse
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re

from runtime.ops import inputs as mnf_inputs
from runtime.core.common import locked, now, read, session, write

_SYMBOL = re.compile(r"[0-9]{6}")
ALLOWED_ENV_KEYS = frozenset({"KRX_API_KEY", "OPENDART_API_KEY", "ECOS_API_KEY", "FRED_API_KEY"})
DEFAULT_USER_ENV = Path.home() / ".config" / "investment-os" / "ingest.env"


def load_private_env_file(path: Path) -> dict[str, str]:
    """Load only allowlisted ingest keys from a private (0600, non-symlink) env file."""
    target = Path(path)
    if not target.exists() and not target.is_symlink():
        return {}
    if target.is_symlink() or not target.is_file():
        raise ValueError("ingest env file must be a regular non-symlink file")
    mode = target.stat().st_mode
    if mode & 0o077:
        raise ValueError("ingest env file must have 0600 permissions")
    values: dict[str, str] = {}
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        if key not in ALLOWED_ENV_KEYS:
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            val = val[1:-1]
        values[key] = val
    return values


def _extract_symbol(row: dict) -> str | None:
    short = row.get("ISU_SRT_CD")
    if isinstance(short, str) and _SYMBOL.fullmatch(short):
        return short
    isin = row.get("ISU_CD")
    if isinstance(isin, str):
        if _SYMBOL.fullmatch(isin):
            return isin
        if len(isin) == 12 and _SYMBOL.fullmatch(isin[3:9]):
            return isin[3:9]
    return None


def _parse_int_field(raw) -> int | None:
    if raw in (None, "", "-"):
        return None
    cleaned = str(raw).replace(",", "").strip()
    if re.fullmatch(r"[+-]?[0-9]{1,16}", cleaned):
        return int(cleaned)
    return None


def _parse_decimal_field(raw) -> Decimal | None:
    if raw in (None, "", "-"):
        return None
    cleaned = str(raw).replace(",", "").strip()
    try:
        val = Decimal(cleaned)
    except InvalidOperation:
        return None
    return val if val.is_finite() else None


def rank_krx_sectors_and_leaders(
    master_rows: dict[str, dict],
    krx_rows: list[dict],
    industry_names: dict[str, str],
    *,
    market: str = "KOSPI",
    min_turnover_krw: int = 0,
    top_sectors: int = 5,
    top_per_sector: int = 4,
) -> dict:
    """Join current KIS industry master with KRX daily trading rows to compress sectors & leaders."""
    if market not in {"KOSPI", "KOSDAQ"}:
        raise ValueError("market must be KOSPI or KOSDAQ")
    if type(min_turnover_krw) is not int or min_turnover_krw < 0:
        raise ValueError("min_turnover_krw must be a nonnegative integer")

    sectors: dict[str, dict] = {}
    matched = 0
    for row in krx_rows:
        sym = _extract_symbol(row)
        if not sym or sym not in master_rows:
            continue
        meta = master_rows[sym]
        ind_code = meta.get("industry_code", "0000")
        if ind_code == "0000":
            continue
        matched += 1
        turnover = _parse_int_field(row.get("ACC_TRDVAL")) or 0
        change = _parse_int_field(row.get("CMPPREVDD_PRC"))
        chg_pct = _parse_decimal_field(row.get("FLUC_RT"))
        close_px = _parse_int_field(row.get("TDD_CLSPRC"))

        bucket = sectors.setdefault(
            ind_code,
            {
                "industry_code": ind_code,
                "industry_name": industry_names.get(ind_code, f"업종-{ind_code}"),
                "advancing": 0,
                "declining": 0,
                "unchanged": 0,
                "total_turnover_krw": 0,
                "_items": [],
            },
        )
        bucket["total_turnover_krw"] += turnover
        if change is not None:
            if change > 0:
                bucket["advancing"] += 1
            elif change < 0:
                bucket["declining"] += 1
            else:
                bucket["unchanged"] += 1
        if turnover >= min_turnover_krw:
            bucket["_items"].append({
                "symbol": sym,
                "name": meta.get("name") or row.get("ISU_NM") or sym,
                "turnover_krw": turnover,
                "close_krw": close_px,
                "change_pct": f"{chg_pct:.2f}" if chg_pct is not None else None,
                "_sort_chg": chg_pct if chg_pct is not None else Decimal("-999"),
            })

    summarized = []
    for bucket in sectors.values():
        active = bucket["advancing"] + bucket["declining"]
        breadth_ratio = f"{Decimal(bucket['advancing']) / Decimal(active):.4f}" if active > 0 else "0.0000"
        leaders = sorted(
            bucket.pop("_items"),
            key=lambda item: (-item["turnover_krw"], -item["_sort_chg"], item["symbol"]),
        )[:top_per_sector]
        for leader in leaders:
            leader.pop("_sort_chg", None)
        summarized.append({
            **bucket,
            "stock_count": bucket["advancing"] + bucket["declining"] + bucket["unchanged"],
            "breadth_ratio": breadth_ratio,
            "leaders": leaders,
        })

    by_turnover = sorted(
        summarized,
        key=lambda item: (-item["total_turnover_krw"], -Decimal(item["breadth_ratio"]), item["industry_code"]),
    )[:top_sectors]
    by_breadth = sorted(
        summarized,
        key=lambda item: (-Decimal(item["breadth_ratio"]), -item["total_turnover_krw"], item["industry_code"]),
    )[:top_sectors]
    return {
        "market": market,
        "classification_finality": "current_master_joined_to_krx_daily",
        "matched_instruments": matched,
        "top_sectors_by_turnover": by_turnover,
        "top_sectors_by_breadth": by_breadth,
        "order_authorized": False,
    }


def collect_dart_exceptions(
    symbols: list[str] | tuple[str, ...],
    start_day: date,
    end_day: date,
    *,
    corp_map: dict[str, str],
    fetch_filings,
    fetched_at: str,
) -> list[dict]:
    """Fetch bounded OpenDART filing metadata and convert to material=None MNF exceptions."""
    exceptions = []
    seen = set()
    for symbol in symbols:
        if not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol) or symbol in seen:
            continue
        seen.add(symbol)
        corp_code = corp_map.get(symbol)
        if not corp_code:
            exceptions.append({
                "kind": "disclosure_lookup_missing",
                "scope": symbol,
                "material": None,
                "alarm_class": "state",
                "reason": f"OpenDART 고유번호 미매핑 ({symbol})",
                "observed_at": fetched_at,
            })
            continue
        try:
            reply = fetch_filings(corp_code, start_day, end_day)
        except (mnf_inputs.InputError, OSError, ValueError) as exc:
            exceptions.append({
                "kind": "disclosure_unavailable",
                "scope": symbol,
                "material": True,
                "alarm_class": "state",
                "reason": f"OpenDART 공시 조회 실패: {exc}",
                "observed_at": fetched_at,
            })
            continue
        for filing in reply.get("filings") or ():
            title = str(filing.get("title") or "").strip()
            receipt = str(filing.get("receipt") or "")
            filed = str(filing.get("filed_date") or "")
            is_amendment = "정정" in title or "첨부정정" in title
            exceptions.append({
                "kind": "correction" if is_amendment else "disclosure",
                "scope": symbol,
                "material": None,
                "alarm_class": "structure",
                "reason": f"{filed} {'정정공시' if is_amendment else '공시'}: {title}",
                "receipt": receipt,
                "filed_date": filed,
                "url": filing.get("url"),
                "observed_at": fetched_at,
            })
    return exceptions


def collect_macro_snapshot(
    prior_date: date,
    *,
    ecos_key: str = "",
    inputs_mod=None,
    lookback_days: int = 45,
) -> dict:
    """Collect latest PIT-bounded FRED (keyless) and optional ECOS macro observations."""
    mod = inputs_mod or mnf_inputs
    start_date = prior_date - timedelta(days=lookback_days)
    fred_out: dict[str, dict] = {}
    ecos_out: dict[str, dict] = {}
    missing_fields: list[str] = []

    fred_fn = getattr(mod, "fred_series", None)
    if fred_fn is not None:
        for sid in getattr(mod, "FRED_DEFAULT_SERIES", mnf_inputs.FRED_DEFAULT_SERIES):
            try:
                res = fred_fn(sid, start_date, prior_date)
                obs = [r for r in (res.get("observations") or []) if r.get("available_date", r["date"]) <= prior_date.isoformat()]
                if obs:
                    fred_out[sid] = obs[-1]
                else:
                    missing_fields.append(f"fred:{sid}")
            except (mod.InputError, OSError, ValueError, KeyError) as exc:
                missing_fields.append(f"fred:{sid}")
                fred_out[sid] = {"status": "unavailable", "reason": str(exc)[:120]}

    ecos_fn = getattr(mod, "ecos_series", None)
    if not ecos_key:
        ecos_status = "missing_ecos_api_key"
        missing_fields.append("ecos:ECOS_API_KEY")
    elif ecos_fn is None:
        ecos_status = "unavailable"
        missing_fields.append("ecos:provider_missing")
    else:
        ok_ecos = 0
        specs = getattr(mod, "ECOS_DEFAULT_SERIES", mnf_inputs.ECOS_DEFAULT_SERIES)
        for sid, (stat_code, cycle, item_code, _desc) in specs.items():
            s_per = start_date.strftime("%Y%m%d" if cycle == "D" else "%Y%m")
            e_per = prior_date.strftime("%Y%m%d" if cycle == "D" else "%Y%m")
            try:
                res = ecos_fn(stat_code, cycle, s_per, e_per, item_code, ecos_key, series_id=sid)
                obs = [r for r in (res.get("observations") or []) if r.get("available_date", r["date"]) <= prior_date.isoformat()]
                if obs:
                    ecos_out[sid] = obs[-1]
                    ok_ecos += 1
                else:
                    missing_fields.append(f"ecos:{sid}")
            except (mod.InputError, OSError, ValueError, KeyError) as exc:
                missing_fields.append(f"ecos:{sid}")
                ecos_out[sid] = {"status": "unavailable", "reason": str(exc)[:120]}
        ecos_status = "ok" if ok_ecos == len(specs) else ("partial" if ok_ecos > 0 else "unavailable")

    return {
        "status": "ok" if (fred_out and ecos_status == "ok") else ("partial" if fred_out or ecos_out else "unavailable"),
        "as_of_date": prior_date.isoformat(),
        "fred": fred_out,
        "ecos_status": ecos_status,
        "ecos": ecos_out,
        "missing_fields": missing_fields,
        "order_authorized": False,
    }


def build_ingest_snapshot(
    day: str,
    *,
    krx_breadth: dict | None = None,
    sector_leaders: dict | None = None,
    dart_exceptions: list[dict] | tuple[dict, ...] = (),
    ecb_fx: dict | None = None,
    macro: dict | None = None,
    fetched_at: str | None = None,
) -> dict:
    """Assemble an immutable read-only external ingest artifact."""
    day_iso = session(day)
    avail = fetched_at or now()
    payload = {
        "status": "ok",
        "day": day_iso,
        "available_at": avail,
        "krx_breadth": krx_breadth,
        "sector_leaders": sector_leaders,
        "exceptions": list(dart_exceptions),
        "ecb_fx": ecb_fx,
        "macro": macro,
        "order_authorized": False,
    }
    json.dumps(payload, allow_nan=False)
    return payload


def save_ingest_snapshot(store: Path, day: str, snapshot: dict) -> Path:
    """Persist external ingest artifact for pre-open observer consumption without gateway calls."""
    day_iso = session(day)
    if not isinstance(snapshot, dict) or snapshot.get("order_authorized") is not False:
        raise ValueError("ingest snapshot requires order_authorized=False")
    json.dumps(snapshot, allow_nan=False)
    prep_dir = Path(store) / "mnf" / "prep" / day_iso
    with locked(prep_dir):
        target = prep_dir / "ingest.json"
        write(target, snapshot)
    return target


def _resolve_session_args(args) -> tuple[str, str, list[str]] | None:
    store = args.store.resolve()
    symbols = list(args.symbols or ())
    if args.calendar is not None:
        cal = read(args.calendar)
        day_iso = session(args.day) if args.day else now()[:10]
        matched = next((row for row in cal.get("sessions", ()) if row.get("date") == day_iso), None)
        if matched is None:
            print(json.dumps({"status": "skipped_not_enrolled", "day": day_iso, "order_authorized": False},
                             ensure_ascii=False))
            return None
        prior_iso = session(args.prior_session) if args.prior_session else session(matched["previous_close"][:10])
        if not symbols:
            plan_path = store / "mnf" / "days" / day_iso / "plan.json"
            if plan_path.is_file():
                plan = read(plan_path).get("plan") or {}
                found = [row["symbol"] for row in plan.get("holdings", ()) if isinstance(row.get("symbol"), str)]
                entry = plan.get("entry")
                if isinstance(entry, dict) and isinstance(entry.get("symbol"), str):
                    found.append(entry["symbol"])
                for cand in plan.get("candidates", ()):
                    if cand.get("role") != "excluded" and isinstance(cand.get("symbol"), str):
                        found.append(cand["symbol"])
                symbols = list(dict.fromkeys(found))
        return day_iso, prior_iso, symbols
    if not args.day or not args.prior_session:
        raise ValueError("provide --calendar or both --day and --prior-session")
    return session(args.day), session(args.prior_session), symbols


def collect_sector_leaders(
    prior_date: date,
    krx_key: str,
    *,
    inputs_mod=None,
    markets: tuple[str, ...] = ("KOSPI", "KOSDAQ"),
    min_turnover_krw: int = 0,
) -> dict:
    """Fetch KIS industry catalog + KRX daily rows and rank top sectors/leaders."""
    mod = inputs_mod or mnf_inputs
    if not krx_key:
        return {"status": "unavailable", "reason": "missing_krx_api_key", "order_authorized": False}
    result: dict[str, object] = {}
    ok_count = 0
    for market in markets:
        try:
            master_rows, industry_names = mod.kis_industry_catalog(market)
            krx_rows = mod.krx_daily_rows(market, prior_date, krx_key)
            ranked = rank_krx_sectors_and_leaders(
                master_rows,
                krx_rows,
                industry_names,
                market=market,
                min_turnover_krw=min_turnover_krw,
            )
            result[market] = {"status": "ok", **ranked}
            ok_count += 1
        except (mod.InputError, ValueError, OSError) as exc:
            result[market] = {"status": "unavailable", "reason": str(exc)[:160], "order_authorized": False}
    status = "ok" if ok_count == len(markets) else ("partial" if ok_count > 0 else "unavailable")
    return {"status": status, "observed_date": prior_date.isoformat(), **result, "order_authorized": False}


def run_ingest(
    store: Path,
    day_iso: str,
    prior_iso: str,
    *,
    symbols: list[str] | tuple[str, ...] = (),
    fx: list[str] | tuple[str, ...] = ("USD",),
    env_file: Path | None = DEFAULT_USER_ENV,
    include_macro: bool = False,
    inputs_mod=None,
    fetched_at: str | None = None,
) -> tuple[Path, dict]:
    """Execute isolated read-only external ingest (KRX breadth + sector_leaders + DART + ECB)."""
    mod = inputs_mod or mnf_inputs
    day_iso = session(day_iso)
    prior_iso = session(prior_iso)
    prior_date = date.fromisoformat(prior_iso)
    target_symbols = list(symbols)
    file_env = load_private_env_file(env_file) if env_file else {}
    fetched = fetched_at or now()

    krx_res = None
    sector_leaders = None
    krx_key = os.environ.get("KRX_API_KEY") or file_env.get("KRX_API_KEY", "")
    if krx_key:
        try:
            krx_res = mod.krx_verify(prior_date, krx_key)
        except mod.InputError as exc:
            krx_res = exc.result()
        sector_leaders = collect_sector_leaders(prior_date, krx_key, inputs_mod=mod)
    else:
        sector_leaders = {"status": "unavailable", "reason": "missing_krx_api_key", "order_authorized": False}

    dart_excs: list[dict] = []
    dart_key = os.environ.get("OPENDART_API_KEY") or file_env.get("OPENDART_API_KEY", "")
    if target_symbols and dart_key:
        corp_map = {}
        for sym in target_symbols:
            try:
                corp_map[sym] = mod.dart_corp(sym, dart_key)["corp_code"]
            except mod.InputError:
                continue
        dart_excs = collect_dart_exceptions(
            target_symbols,
            prior_date - timedelta(days=3),
            date.fromisoformat(day_iso),
            corp_map=corp_map,
            fetch_filings=lambda corp, s, e: mod.dart_filings(corp, s, e, dart_key),
            fetched_at=fetched,
        )

    fx_map = {}
    for ccy in fx:
        try:
            fx_map[ccy] = mod.ecb_fx(ccy, prior_date)
        except mod.InputError as exc:
            fx_map[ccy] = exc.result()

    macro_snap = None
    if include_macro and (hasattr(mod, "fred_series") or hasattr(mod, "ecos_series")):
        ecos_key = os.environ.get("ECOS_API_KEY") or file_env.get("ECOS_API_KEY", "")
        macro_snap = collect_macro_snapshot(prior_date, ecos_key=ecos_key, inputs_mod=mod)

    snap = build_ingest_snapshot(
        day_iso,
        krx_breadth=krx_res,
        sector_leaders=sector_leaders,
        dart_exceptions=dart_excs,
        ecb_fx=fx_map,
        macro=macro_snap,
        fetched_at=fetched,
    )
    out_path = save_ingest_snapshot(store.resolve(), day_iso, snap)
    return out_path, snap


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True, type=Path)
    parser.add_argument("--calendar", type=Path, help="enrolled exchange calendar JSON")
    parser.add_argument("--day", help="target session date YYYY-MM-DD")
    parser.add_argument("--prior-session", help="latest completed trading date YYYY-MM-DD")
    parser.add_argument("--symbols", nargs="*", default=[], help="six-digit KRX symbols for OpenDART checks")
    parser.add_argument("--fx", nargs="*", default=["USD"], help="ECB currency codes vs EUR")
    parser.add_argument("--macro", action="store_true", help="include keyless FRED and optional ECOS macro snapshot")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_USER_ENV,
                        help="optional private 0600 env file with KRX_API_KEY / OPENDART_API_KEY")
    args = parser.parse_args(argv)

    try:
        resolved = _resolve_session_args(args)
        if resolved is None:
            return 0
        day_iso, prior_iso, target_symbols = resolved
        out_path, snap = run_ingest(
            args.store.resolve(),
            day_iso,
            prior_iso,
            symbols=target_symbols,
            fx=args.fx,
            include_macro=args.macro,
            env_file=args.env_file,
        )
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps({
        "status": "ok",
        "path": str(out_path),
        "exceptions": len(snap.get("exceptions") or ()),
        "sector_leaders_status": (snap.get("sector_leaders") or {}).get("status"),
        "order_authorized": False,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
