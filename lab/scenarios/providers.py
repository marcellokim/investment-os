"""One-shot KRX raw prices, pinned FDR daily prices and pykrx net buying."""

from csv import DictReader
from contextlib import redirect_stdout
from datetime import date
from importlib import import_module
from importlib.metadata import version
from io import StringIO
import re
import signal
import sys

from runtime.ops import inputs as mnf_inputs
from .data import FIELDS, MARKETS, SYMBOL, cutoff, now, numeric, packet, session, timestamp

BENCHMARKS = {"KOSPI": "ks11", "KOSDAQ": "kq11"}
KRX_PRICE = ("TDD_OPNPRC", "TDD_HGPRC", "TDD_LWPRC", "TDD_CLSPRC")
PRICE_BASIS = "dated FDR KRX cache snapshot; KRX regular-session raw fills; price-only"
ISIN = re.compile(r"[A-Z]{2}[0-9A-Z]{9}[0-9]")


def _query(source, call, *args, **kwargs):
    # The pinned pykrx HTTP wrapper omits request timeouts.
    def timed_out(signum, frame):
        raise TimeoutError(f"{source} request exceeded 25 seconds")

    previous = signal.signal(signal.SIGALRM, timed_out)
    signal.alarm(25)
    try:
        with redirect_stdout(sys.stderr):
            return call(*args, **kwargs)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def normalize_krx(market, day, rows):
    result = {}
    labels = {"KOSPI": {"KOSPI"}, "KOSDAQ": {"KOSDAQ", "KOSDAQ GLOBAL"}}
    for row in rows:
        symbol = row["ISU_CD"]
        if row["BAS_DD"] != day.replace("-", "") or not SYMBOL.fullmatch(symbol):
            raise ValueError(f"{day}: unexpected KRX row identity")
        if row.get("MKT_NM") not in labels[market] or symbol in result:
            raise ValueError(f"{day}: unexpected KRX market or duplicate instrument")
        prices = [mnf_inputs._integer(row.get(key)) for key in KRX_PRICE]
        volume = mnf_inputs._integer(row.get("ACC_TRDVOL"))
        state, bar = "missing", None
        if volume == 0 and all(p is None or p >= 0 for p in prices):
            state = "no_trade"
        elif volume is not None and volume > 0 and all(p is not None and p > 0 for p in prices):
            state = "traded"
            bar = dict(zip((*FIELDS, "volume"), (*prices, volume), strict=True))
        result[symbol] = {"symbol": symbol, "market": market, "state": state, "bar": bar}
    return result


def _archive(revision, path):
    if not mnf_inputs.GIT_REVISION.fullmatch(revision):
        raise ValueError("FDR archive requires a full Git commit SHA")
    uri = f"/FinanceData/fdr_krx_data_cache/{revision}/data/{path}"
    data = mnf_inputs.fetch(mnf_inputs.FDR_CACHE, uri)
    rows = DictReader(StringIO(data.decode("utf-8-sig")), strict=True)
    if not rows.fieldnames or len(rows.fieldnames) != len(set(rows.fieldnames)):
        raise ValueError("invalid FDR archive columns")
    return f"https://{mnf_inputs.FDR_CACHE}{uri}", data, list(rows)


def _archive_bar(row):
    try:
        values = {field: float(row[field.title()]) for field in (*FIELDS, "volume")}
    except ValueError:
        return None
    if all(numeric(v) for v in values.values()) and all(values[k] > 0 for k in FIELDS):
        return values
    return None


def fdr_daily(day, revision):
    url, body, rows = _archive(revision, f"listing/krx/{session(day)}.csv")
    listed, flags = {}, set()
    for row in rows:
        market = mnf_inputs.FDR_MARKETS.get(row["MarketId"])
        if market is None:
            continue
        short, isin = row["Code"], row["ISU_CD"]
        if not SYMBOL.fullmatch(short) or not ISIN.fullmatch(isin) or short in listed or isin in flags:
            raise ValueError(f"{day}: invalid or duplicate FDR archive instrument")
        flags.add(isin)
        listed[short] = (isin, market, _archive_bar(row))
    if {market for _, market, _ in listed.values()} != MARKETS:
        raise ValueError(f"{day}: FDR archive lacks one or both markets")
    return url, body, listed


def _index_rows(revision, days):
    result = {day: {} for day in days}
    for market, code in BENCHMARKS.items():
        for year in sorted({day[:4] for day in days}):
            url, _, rows = _archive(revision, f"index/year_{code}/{year}.csv")
            name = f"index:{market}"
            for row in rows:
                day = row["Date"]
                if day not in result:
                    continue
                if name in result[day]:
                    raise ValueError(f"{day}: duplicate FDR benchmark date")
                result[day][name] = {"url": url, "row": row}
    return result


def _flow_frame(frame, wanted):
    result = {}
    if frame.index.has_duplicates:
        raise ValueError("pykrx returned duplicate sessions")
    for day, row in frame.iterrows():
        day = day.date().isoformat()
        if day not in wanted:
            continue
        values = [row["외국인합계"], row["기관합계"]]
        if all(re.fullmatch(r"[+-]?[0-9]+", str(v)) for v in values):
            result[day] = dict(zip(("foreign_net", "institution_net"), map(int, values), strict=True))
    return result


def collect(days, next_session, symbols, key, *, fdr_revision, halted=None):
    """Use an independently verified calendar and optional suspension evidence."""
    if not days or sorted(set(days)) != days or session(next_session) <= session(days[-1]):
        raise ValueError("supply sorted, unique trading sessions and the following session")
    if timestamp(now()) < cutoff(next_session, "08:00"):
        raise ValueError("last KRX session is still before its published update time")
    if not symbols or len(set(symbols)) != len(symbols) or not all(SYMBOL.fullmatch(s) for s in symbols):
        raise ValueError("supply a unique list of six-character KRX short codes")
    if not mnf_inputs.GIT_REVISION.fullmatch(fdr_revision):
        raise ValueError("FDR archive requires a full Git commit SHA")
    halted = halted or {}
    universe, daily, flows, flow_original = {}, {}, {}, {}
    index_rows = _index_rows(fdr_revision, days)
    panel = {code: {} for code in symbols}
    for day, next_day in zip(days, days[1:] + [next_session], strict=True):
        session(day)
        original, listed = {}, {}
        for market in sorted(MARKETS):
            raw, rows = mnf_inputs._krx_capture(market, date.fromisoformat(day), key)
            original[market] = raw.hex()
            normalized = normalize_krx(market, day, rows)
            if listed.keys() & normalized.keys():
                raise ValueError(f"{day}: duplicate KRX symbol across markets")
            listed.update(normalized)
        retrieved = now()
        assumed = cutoff(next_day, "08:00").isoformat()
        url, body, archive = fdr_daily(day, fdr_revision)
        prices, dated, mismatches = {}, {}, []
        for code, krx in listed.items():
            source = archive.get(code)
            isin = code
            if source is not None:
                isin, market, bar = source
                if market != krx["market"]:
                    raise ValueError(f"{day}: KRX/FDR market mismatch for {code}")
                if code in panel:
                    panel[code][day] = isin
                    if bar is not None and krx["state"] == "traded":
                        if all(bar[k] == krx["bar"][k] for k in FIELDS):
                            prices[isin] = bar
                        else:
                            mismatches.append(code)
            if code in halted.get(day, {}):
                evidence = halted[day][code]
                if not evidence or krx["state"] not in {"no_trade", "missing"}:
                    raise ValueError(f"{day}: inconsistent trading halt evidence")
                krx.update(state="halted", halt_source=evidence)
            dated[isin] = krx
        for name, source in index_rows[day].items():
            bar = _archive_bar(source["row"])
            if bar is not None:
                prices[name] = bar
        universe[day] = packet(dated, retrieved, available=retrieved, assumed=assumed,
                               original={"encoding": "hex", "market_responses": original})
        retrieved = now()
        daily[day] = packet(prices, retrieved, available=retrieved, assumed=assumed,
                            original={"revision": fdr_revision, "url": url, "encoding": "hex",
                                      "daily_archive": body.hex(), "index_rows": index_rows[day],
                                      "raw_price_mismatches": mismatches})
        flows[day], flow_original[day] = {}, {}
    stock = _query("pykrx", import_module, "pykrx.stock")
    ticker = import_module("pykrx.website.krx.market.ticker")
    start, end = days[0].replace("-", ""), days[-1].replace("-", "")
    for code, dates in panel.items():
        if not dates:
            continue
        resolved = _query("pykrx", ticker.get_stock_ticker_isin, code)
        context = {day for day, isin in dates.items() if isinstance(resolved, str) and resolved == isin}
        if not context:
            continue
        frame = _query("pykrx", stock.get_market_trading_value_by_date, start, end, code, on="순매수")
        for stamp, row in frame.iterrows():
            day = stamp.date().isoformat()
            if day in context:
                flow_original[day][dates[day]] = {str(k): str(v) for k, v in row.items()}
        for day, values in _flow_frame(frame, context).items():
            flows[day][dates[day]] = values
    flow_retrieved = now()
    if any(panel.values()) and not any(flows.values()):
        raise mnf_inputs.InputError("unavailable", "pykrx returned no usable dated investor-flow rows")
    return {day: {"day": day, "kind": "korean", "krx": universe[day], "fdr": daily[day],
                  "pykrx": packet(flows[day], flow_retrieved, available=flow_retrieved, assumed=cutoff(day, "18:00").isoformat(),
                                  original={"library_version": version("pykrx"), "units": "net KRW",
                                            "library_rows": flow_original[day]})}
            for day in days}
