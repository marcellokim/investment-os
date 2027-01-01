"""Pure-stdlib read-only SQLite PIT reader for `runtime/analysis/` modules.

Opens `.local/datasets/krx-pit-5y/pit.sqlite3` strictly in read-only URI mode
(`?mode=ro`) and enforces `day <= data_cutoff`, `rcept_dt <= data_cutoff`, and
`available_date <= data_cutoff` on every query. Zero `lab/` imports.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
import sqlite3
from typing import Any

DEFAULT_PIT_DB = Path(__file__).resolve().parents[2] / ".local" / "datasets" / "krx-pit-5y" / "pit.sqlite3"
DEFAULT_DAILY_ML_DIR = Path(__file__).resolve().parents[2] / ".local" / "daily" / "ml_scores"
DEFAULT_INDEX_CODES: tuple[str, ...] = ("KS11", "KQ11", "US500", "IXIC", "SOXX")
_ML_JSON_CACHE: dict[str, tuple[int, dict[str, dict[str, Any]]]] = {}


def _validate_day(value: str) -> str:
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("data_cutoff must be YYYY-MM-DD")
    return value


def open_readonly(db_path: Path | None = None) -> sqlite3.Connection | None:
    """Open PIT SQLite DB read-only (`?mode=ro`). Returns None if missing."""
    target = Path(db_path) if db_path is not None else DEFAULT_PIT_DB
    if not target.is_file():
        return None
    uri = f"file:{target.resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    return conn


def latest_trading_day(conn: sqlite3.Connection, *, on_or_before: str | None = None) -> str | None:
    """Return the latest KRX trading day present in `daily_ohlcv`."""
    if on_or_before is not None:
        cutoff = _validate_day(on_or_before)
        row = conn.execute("SELECT MAX(day) AS d FROM daily_ohlcv WHERE day <= ?", (cutoff,)).fetchone()
    else:
        row = conn.execute("SELECT MAX(day) AS d FROM daily_ohlcv").fetchone()
    return str(row["d"]) if row and row["d"] else None


def _load_macro_as_of(conn: sqlite3.Connection, cutoff: str) -> dict[str, dict[str, Any]]:
    """Return latest, ~60d-prior, and ~365d-prior macro observations strictly `available_date <= cutoff`."""
    series_rows = conn.execute(
        "SELECT DISTINCT series_id FROM macro_pit WHERE available_date <= ? ORDER BY series_id",
        (cutoff,),
    ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for sr in series_rows:
        sid = str(sr["series_id"])
        obs = conn.execute(
            """SELECT obs_date, available_date, value, source, unit
               FROM macro_pit
               WHERE series_id = ? AND available_date <= ?
               ORDER BY obs_date DESC""",
            (sid, cutoff),
        ).fetchall()
        if not obs:
            continue
        latest = obs[0]
        latest_dt = date.fromisoformat(latest["obs_date"])
        prior_60 = None
        prior_365 = None
        for r in obs[1:]:
            age = (latest_dt - date.fromisoformat(r["obs_date"])).days
            if prior_60 is None and age >= 45:
                prior_60 = {"obs_date": r["obs_date"], "available_date": r["available_date"], "value": float(r["value"])}
            if prior_365 is None and age >= 320:
                prior_365 = {"obs_date": r["obs_date"], "available_date": r["available_date"], "value": float(r["value"])}
                break
        out[sid] = {
            "series_id": sid,
            "obs_date": latest["obs_date"],
            "available_date": latest["available_date"],
            "value": float(latest["value"]),
            "source": latest["source"],
            "unit": latest["unit"],
            "prior_60d": prior_60,
            "prior_365d": prior_365,
        }
    return out


def _load_indices_as_of(
    conn: sqlite3.Connection,
    cutoff: str,
    *,
    lookback_days: int = 80,
) -> dict[str, list[dict[str, Any]]]:
    indices: dict[str, list[dict[str, Any]]] = {}
    for code in DEFAULT_INDEX_CODES:
        rows = conn.execute(
            """SELECT day, open, high, low, close, volume, source
               FROM index_ohlcv
               WHERE index_code = ? AND day <= ?
               ORDER BY day DESC
               LIMIT ?""",
            (code, cutoff, int(lookback_days)),
        ).fetchall()
        if rows:
            indices[code] = [dict(r) for r in reversed(rows)]
    return indices


def _load_breadth_and_rotation_as_of(
    conn: sqlite3.Connection,
    cutoff: str,
    *,
    recent_days: int = 20,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    day_rows = conn.execute(
        "SELECT DISTINCT day FROM daily_ohlcv WHERE day <= ? ORDER BY day DESC LIMIT ?",
        (cutoff, int(recent_days)),
    ).fetchall()
    days = [str(r["day"]) for r in reversed(day_rows)]
    if not days:
        return [], []

    placeholders = ",".join("?" for _ in days)
    agg_rows = conn.execute(
        f"""SELECT
                day,
                SUM(CASE WHEN state='traded' AND change_krw > 0 THEN 1 ELSE 0 END) AS advancing,
                SUM(CASE WHEN state='traded' AND change_krw < 0 THEN 1 ELSE 0 END) AS declining,
                SUM(CASE WHEN state='traded' AND change_krw = 0 THEN 1 ELSE 0 END) AS unchanged,
                SUM(CASE WHEN state='traded' THEN turnover_krw ELSE 0 END) AS total_turnover_krw,
                COUNT(*) AS total_rows
            FROM daily_ohlcv
            WHERE day IN ({placeholders})
            GROUP BY day
            ORDER BY day""",
        days,
    ).fetchall()

    # Top-10 turnover share on the latest cutoff day for mega-cap distortion detection
    latest_day = days[-1]
    top10_row = conn.execute(
        """SELECT COALESCE(SUM(turnover_krw), 0) AS top10_turnover
           FROM (
               SELECT turnover_krw FROM daily_ohlcv
               WHERE day = ? AND state = 'traded'
               ORDER BY turnover_krw DESC
               LIMIT 10
           )""",
        (latest_day,),
    ).fetchone()
    top10_turnover = int(top10_row["top10_turnover"]) if top10_row else 0

    breadth_series: list[dict[str, Any]] = []
    for r in agg_rows:
        adv = int(r["advancing"] or 0)
        dec = int(r["declining"] or 0)
        active = adv + dec
        tot_to = int(r["total_turnover_krw"] or 0)
        entry: dict[str, Any] = {
            "day": r["day"],
            "advancing": adv,
            "declining": dec,
            "unchanged": int(r["unchanged"] or 0),
            "total_turnover_krw": tot_to,
            "breadth_ratio": (adv / active) if active > 0 else None,
        }
        if r["day"] == latest_day and tot_to > 0:
            entry["top10_turnover_share"] = top10_turnover / tot_to
        breadth_series.append(entry)

    # Leading sector by daily turnover over last 5 sessions for rotation lock detection
    last5 = days[-5:]
    p5 = ",".join("?" for _ in last5)
    sec_rows = conn.execute(
        f"""SELECT
                d.day,
                COALESCE(NULLIF(m.sector_name, ''), 'UNKNOWN') AS sector_name,
                SUM(d.turnover_krw) AS sec_turnover,
                AVG(d.change_pct) AS avg_chg_pct
            FROM daily_ohlcv d
            LEFT JOIN symbols_meta m ON m.symbol = d.symbol
            WHERE d.day IN ({p5}) AND d.state = 'traded' AND m.sector_name IS NOT NULL AND m.sector_name != ''
            GROUP BY d.day, sector_name
            ORDER BY d.day, sec_turnover DESC""",
        last5,
    ).fetchall()
    by_day_sec: dict[str, list[dict[str, Any]]] = {}
    for sr in sec_rows:
        by_day_sec.setdefault(sr["day"], []).append({
            "sector_name": sr["sector_name"],
            "turnover_krw": int(sr["sec_turnover"] or 0),
            "avg_change_pct": float(sr["avg_chg_pct"] or 0.0),
        })
    sector_leaders_history = [
        {"day": d, "top_sectors": by_day_sec.get(d, [])[:5]}
        for d in last5
    ]
    return breadth_series, sector_leaders_history


def load_market_inputs_as_of(
    conn: sqlite3.Connection,
    data_cutoff: str,
    *,
    lookback_days: int = 80,
) -> dict[str, Any]:
    """Load strictly PIT market, breadth, sector rotation, index, and macro inputs."""
    cutoff = _validate_day(data_cutoff)
    indices = _load_indices_as_of(conn, cutoff, lookback_days=lookback_days)
    breadth, sector_history = _load_breadth_and_rotation_as_of(conn, cutoff, recent_days=20)
    macro = _load_macro_as_of(conn, cutoff)
    return {
        "data_cutoff": cutoff,
        "indices": indices,
        "breadth_series": breadth,
        "sector_leaders_history": sector_history,
        "macro": macro,
        "source": "krx-pit-5y.sqlite3 (read-only)",
    }


def _compute_symbol_multiples(
    mktcap_krw: float | None,
    latest_fin: dict[str, Any] | None,
) -> dict[str, float | None]:
    if mktcap_krw is None or mktcap_krw <= 0 or not latest_fin:
        return {"per": None, "pbr": None, "psr": None}
    ni = latest_fin.get("net_income")
    eq = latest_fin.get("total_equity")
    rev = latest_fin.get("revenue")
    return {
        "per": (mktcap_krw / ni) if (ni is not None and ni > 0) else None,
        "pbr": (mktcap_krw / eq) if (eq is not None and eq > 0) else None,
        "psr": (mktcap_krw / rev) if (rev is not None and rev > 0) else None,
    }


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    mid = len(s) // 2
    if len(s) % 2 == 1:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2.0


def load_fundamental_inputs_as_of(
    conn: sqlite3.Connection,
    symbol: str,
    data_cutoff: str,
    *,
    precomputed_peer_medians: dict[str, dict[str, float | None]] | None = None,
    max_day_on_cutoff: str | None = None,
) -> dict[str, Any]:
    """Load strictly PIT symbol meta, financials (`rcept_dt <= cutoff`), dilution events, and peer medians."""
    cutoff = _validate_day(data_cutoff)
    meta_row = conn.execute("SELECT * FROM symbols_meta WHERE symbol = ?", (symbol,)).fetchone()
    meta = dict(meta_row) if meta_row else None

    fin_rows = conn.execute(
        """SELECT * FROM financials_pit
           WHERE symbol = ? AND rcept_dt <= ?
           ORDER BY bsns_year DESC, reprt_code DESC, rcept_dt DESC""",
        (symbol, cutoff),
    ).fetchall()
    financials = [dict(r) for r in fin_rows]

    ev_rows = conn.execute(
        """SELECT rcept_no, symbol, corp_code, event_type, rcept_dt, title, amount_krw, shares
           FROM corporate_events
           WHERE symbol = ? AND rcept_dt <= ?
           ORDER BY rcept_dt DESC""",
        (symbol, cutoff),
    ).fetchall()
    events = [dict(r) for r in ev_rows]

    price_row = conn.execute(
        """SELECT day, close, mktcap_krw, turnover_krw, state, list_shares
           FROM daily_ohlcv
           WHERE symbol = ? AND day <= ?
           ORDER BY day DESC
           LIMIT 1""",
        (symbol, cutoff),
    ).fetchone()
    latest_price = dict(price_row) if price_row else None

    # Peer median multiples (annual/latest filing with rcept_dt <= cutoff, same sector_name)
    peer_medians: dict[str, float | None] = {"per": None, "pbr": None, "psr": None, "peer_count": None}
    if meta and meta.get("sector_name") and isinstance(precomputed_peer_medians, dict) and meta["sector_name"] in precomputed_peer_medians:
        peer_medians = dict(precomputed_peer_medians[meta["sector_name"]])
    elif meta and meta.get("sector_name"):
        peer_rows = conn.execute(
            """SELECT p.symbol, d.mktcap_krw, f.net_income, f.total_equity, f.revenue
               FROM symbols_meta p
               JOIN (
                   SELECT symbol, mktcap_krw
                   FROM daily_ohlcv
                   WHERE day = (SELECT MAX(day) FROM daily_ohlcv WHERE day <= ?)
               ) d ON d.symbol = p.symbol
               JOIN (
                   SELECT symbol, net_income, total_equity, revenue,
                          ROW_NUMBER() OVER (
                              PARTITION BY symbol
                              ORDER BY bsns_year DESC, reprt_code DESC, rcept_dt DESC
                          ) AS rn
                   FROM financials_pit
                   WHERE rcept_dt <= ? AND reprt_code = '11011'
               ) f ON f.symbol = p.symbol AND f.rn = 1
               WHERE p.sector_name = ? AND p.symbol != ? AND d.mktcap_krw > 0""",
            (cutoff, cutoff, meta["sector_name"], symbol),
        ).fetchall()
        pers: list[float] = []
        pbrs: list[float] = []
        psrs: list[float] = []
        for pr in peer_rows:
            m = _compute_symbol_multiples(
                float(pr["mktcap_krw"]) if pr["mktcap_krw"] is not None else None,
                {"net_income": pr["net_income"], "total_equity": pr["total_equity"], "revenue": pr["revenue"]},
            )
            if m["per"] is not None and 0 < m["per"] < 200:
                pers.append(m["per"])
            if m["pbr"] is not None and 0 < m["pbr"] < 50:
                pbrs.append(m["pbr"])
            if m["psr"] is not None and 0 < m["psr"] < 50:
                psrs.append(m["psr"])
        peer_medians = {
            "per": _median(pers),
            "pbr": _median(pbrs),
            "psr": _median(psrs),
            "peer_count": len(peer_rows),
        }

    # Distinguish actual delisted-as-of-cutoff from symbols still active on cutoff day
    eff_max_day = max_day_on_cutoff if max_day_on_cutoff is not None else latest_trading_day(conn, on_or_before=cutoff)
    if meta is not None and eff_max_day is not None:
        meta["is_delisted_as_of_cutoff"] = bool(meta["last_seen_day"] and meta["last_seen_day"] < eff_max_day)

    return {
        "symbol": symbol,
        "data_cutoff": cutoff,
        "meta": meta,
        "financials": financials,
        "corporate_events": events,
        "latest_price": latest_price,
        "peer_medians": peer_medians,
        "source": "krx-pit-5y.sqlite3 (read-only)",
    }


def load_symbol_bars_as_of(
    conn: sqlite3.Connection,
    symbol: str,
    data_cutoff: str,
    *,
    lookback: int = 260,
) -> dict[str, Any]:
    """Load strictly causal split-adjusted OHLCV bars (`day <= data_cutoff`) and KS11 benchmark."""
    cutoff = _validate_day(data_cutoff)
    limit_n = max(1, int(lookback))
    rows = conn.execute(
        """SELECT day, adj_open, adj_high, adj_low, adj_close, volume, turnover_krw
           FROM daily_ohlcv
           WHERE symbol = ? AND day <= ? AND state = 'traded' AND adj_close IS NOT NULL AND adj_close > 0
           ORDER BY day DESC
           LIMIT ?""",
        (symbol, cutoff, limit_n),
    ).fetchall()
    bars = [
        {
            "date": r["day"],
            "open": float(r["adj_open"]) if r["adj_open"] is not None else float(r["adj_close"]),
            "high": float(r["adj_high"]) if r["adj_high"] is not None else float(r["adj_close"]),
            "low": float(r["adj_low"]) if r["adj_low"] is not None else float(r["adj_close"]),
            "close": float(r["adj_close"]),
            "volume": float(r["volume"] or 0),
            "turnover_krw": int(r["turnover_krw"] or 0),
        }
        for r in reversed(rows)
    ]

    idx_rows = conn.execute(
        """SELECT day, open, high, low, close, volume
           FROM index_ohlcv
           WHERE index_code = 'KS11' AND day <= ?
           ORDER BY day DESC
           LIMIT ?""",
        (cutoff, limit_n),
    ).fetchall()
    index_bars = [
        {
            "date": r["day"],
            "open": float(r["open"]) if r["open"] is not None else float(r["close"]),
            "high": float(r["high"]) if r["high"] is not None else float(r["close"]),
            "low": float(r["low"]) if r["low"] is not None else float(r["close"]),
            "close": float(r["close"]),
            "volume": float(r["volume"] or 0),
        }
        for r in reversed(idx_rows)
    ]

    meta_row = conn.execute("SELECT name, market, sector_name FROM symbols_meta WHERE symbol = ?", (symbol,)).fetchone()
    return {
        "symbol": symbol,
        "data_cutoff": cutoff,
        "meta": dict(meta_row) if meta_row else {},
        "bars": bars,
        "index_bars": index_bars,
        "source": "krx-pit-5y.sqlite3 (read-only)",
    }


def load_investor_flow_as_of(
    conn: sqlite3.Connection,
    symbol: str,
    data_cutoff: str,
    *,
    lookback: int = 20,
) -> list[dict[str, Any]]:
    """Load strictly causal daily investor net flows (`day <= data_cutoff`). Gracefully returns `[]` if table absent."""
    cutoff = _validate_day(data_cutoff)
    limit_n = max(1, int(lookback))
    try:
        rows = conn.execute(
            """SELECT day, foreign_net_qty, foreign_net_krw, inst_net_qty, inst_net_krw,
                      retail_net_qty, retail_net_krw, source
               FROM investor_flow_pit
               WHERE symbol = ? AND day <= ?
               ORDER BY day DESC
               LIMIT ?""",
            (symbol, cutoff, limit_n),
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    return [dict(r) for r in reversed(rows)]


def _load_latest_ml_json_as_of(
    data_cutoff: str,
    *,
    ml_dir: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Load latest causal daily ML JSON snapshot (`day <= data_cutoff`), cached by mtime."""
    target_dir = Path(ml_dir) if ml_dir is not None else DEFAULT_DAILY_ML_DIR
    if not target_dir.is_dir():
        return {}
    cands = sorted(
        (p for p in target_dir.glob("*.json") if len(p.stem) == 10 and p.stem <= data_cutoff),
        key=lambda p: p.stem,
        reverse=True,
    )
    if not cands:
        return {}
    best = cands[0]
    try:
        import json
        mtime = best.stat().st_mtime_ns
        key = str(best.resolve())
        cached = _ML_JSON_CACHE.get(key)
        if cached and cached[0] == mtime:
            return cached[1]
        raw = json.loads(best.read_text(encoding="utf-8"))
        rows = raw.get("rows") or raw.get("scores") or []
        ver = str(raw.get("model_version") or "lgbm_reg_v25")
        out: dict[str, dict[str, Any]] = {}
        if isinstance(rows, list):
            for r in rows:
                if not isinstance(r, dict) or not r.get("symbol"):
                    continue
                sym = str(r["symbol"])
                out[sym] = {
                    "day": str(r.get("day") or best.stem),
                    "symbol": sym,
                    "score": float(r.get("score") or 0.0),
                    "percentile": float(r.get("percentile") or 50.0),
                    "decile": int(r.get("decile") or 5),
                    "overheated_warn": int(bool(r.get("overheated_warn"))),
                    "model_version": str(r.get("model_version") or ver),
                }
        elif isinstance(rows, dict):
            for sym, r in rows.items():
                if isinstance(r, dict):
                    out[str(sym)] = {
                        "day": str(r.get("day") or best.stem),
                        "symbol": str(sym),
                        "score": float(r.get("score") or 0.0),
                        "percentile": float(r.get("percentile") or 50.0),
                        "decile": int(r.get("decile") or 5),
                        "overheated_warn": int(bool(r.get("overheated_warn"))),
                        "model_version": str(r.get("model_version") or ver),
                    }
        _ML_JSON_CACHE.clear()
        _ML_JSON_CACHE[key] = (mtime, out)
        return out
    except (OSError, ValueError, TypeError):
        return {}


def load_ml_score_as_of(
    conn: sqlite3.Connection,
    symbol: str,
    data_cutoff: str,
    *,
    daily_ml_dir: Path | None = None,
) -> dict[str, Any] | None:
    """Load latest causal ML cross-sectional score (`day <= data_cutoff`), SQLite + JSON fallback."""
    cutoff = _validate_day(data_cutoff)
    sql_row: dict[str, Any] | None = None
    try:
        row = conn.execute(
            """SELECT day, symbol, score, percentile, decile, overheated_warn, model_version
               FROM ml_rank_scores
               WHERE symbol = ? AND day <= ?
               ORDER BY day DESC,
                        CASE WHEN model_version = 'lgbm_reg_v25' THEN 0 ELSE 1 END
               LIMIT 1""",
            (symbol, cutoff),
        ).fetchone()
        if row:
            sql_row = dict(row)
    except sqlite3.OperationalError:
        sql_row = None

    json_map = _load_latest_ml_json_as_of(cutoff, ml_dir=daily_ml_dir)
    json_row = json_map.get(symbol)
    if json_row and (sql_row is None or str(json_row["day"]) > str(sql_row["day"])):
        return json_row
    return sql_row


def load_bulk_sector_peer_medians_as_of(
    conn: sqlite3.Connection,
    data_cutoff: str,
) -> dict[str, dict[str, float | None]]:
    """Compute peer median multiples for ALL sectors in ONE query (avoids 120x window scans)."""
    cutoff = _validate_day(data_cutoff)
    out: dict[str, dict[str, float | None]] = {}
    try:
        max_d = latest_trading_day(conn, on_or_before=cutoff)
        if not max_d:
            return out
        rows = conn.execute(
            """SELECT p.sector_name, d.mktcap_krw, f.net_income, f.total_equity, f.revenue
               FROM symbols_meta p
               JOIN (
                   SELECT symbol, mktcap_krw FROM daily_ohlcv WHERE day = ? AND mktcap_krw > 0
               ) d ON d.symbol = p.symbol
               JOIN (
                   SELECT symbol, net_income, total_equity, revenue,
                          ROW_NUMBER() OVER (
                              PARTITION BY symbol
                              ORDER BY bsns_year DESC, reprt_code DESC, rcept_dt DESC
                          ) AS rn
                   FROM financials_pit
                   WHERE rcept_dt <= ? AND reprt_code = '11011'
               ) f ON f.symbol = p.symbol AND f.rn = 1
               WHERE COALESCE(p.sector_name, '') != ''""",
            (max_d, cutoff),
        ).fetchall()
    except sqlite3.OperationalError:
        return out

    buckets: dict[str, dict[str, Any]] = {}
    for pr in rows:
        sec = str(pr["sector_name"])
        b = buckets.setdefault(sec, {"pers": [], "pbrs": [], "psrs": [], "cnt": 0})
        b["cnt"] += 1
        m = _compute_symbol_multiples(
            float(pr["mktcap_krw"]) if pr["mktcap_krw"] is not None else None,
            {"net_income": pr["net_income"], "total_equity": pr["total_equity"], "revenue": pr["revenue"]},
        )
        if m["per"] is not None and 0 < m["per"] < 200:
            b["pers"].append(m["per"])
        if m["pbr"] is not None and 0 < m["pbr"] < 50:
            b["pbrs"].append(m["pbr"])
        if m["psr"] is not None and 0 < m["psr"] < 50:
            b["psrs"].append(m["psr"])
    for sec, b in buckets.items():
        out[sec] = {
            "per": _median(b["pers"]),
            "pbr": _median(b["pbrs"]),
            "psr": _median(b["psrs"]),
            "peer_count": b["cnt"],
        }
    return out


def load_bulk_symbol_bars_as_of(
    conn: sqlite3.Connection,
    symbols: list[str],
    data_cutoff: str,
    *,
    lookback: int = 260,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Load split-adjusted bars for many symbols + KS11 index bars in 2 queries."""
    cutoff = _validate_day(data_cutoff)
    if not symbols:
        return {}, []
    from datetime import timedelta
    start_iso = (date.fromisoformat(cutoff) - timedelta(days=int(lookback * 1.8) + 30)).isoformat()
    placeholders = ",".join("?" for _ in symbols)
    by_sym: dict[str, list[dict[str, Any]]] = {s: [] for s in symbols}
    rows = conn.execute(
        f"""SELECT symbol, day, adj_open, adj_high, adj_low, adj_close, volume, turnover_krw
            FROM daily_ohlcv
            WHERE symbol IN ({placeholders}) AND day <= ? AND day >= ?
              AND state = 'traded' AND adj_close IS NOT NULL AND adj_close > 0
            ORDER BY symbol ASC, day ASC""",
        (*symbols, cutoff, start_iso),
    ).fetchall()
    for r in rows:
        sym = str(r["symbol"])
        cl = float(r["adj_close"])
        by_sym.setdefault(sym, []).append({
            "date": str(r["day"]),
            "open": float(r["adj_open"]) if r["adj_open"] is not None else cl,
            "high": float(r["adj_high"]) if r["adj_high"] is not None else cl,
            "low": float(r["adj_low"]) if r["adj_low"] is not None else cl,
            "close": cl,
            "volume": float(r["volume"] or 0),
            "turnover_krw": float(r["turnover_krw"] or 0),
        })
    for sym in list(by_sym.keys()):
        if len(by_sym[sym]) > lookback:
            by_sym[sym] = by_sym[sym][-lookback:]

    idx_rows = conn.execute(
        """SELECT day, close FROM index_ohlcv
           WHERE index_code = 'KS11' AND day <= ? AND close > 0
           ORDER BY day DESC LIMIT 120""",
        (cutoff,),
    ).fetchall()
    idx_bars = [{"date": str(r["day"]), "close": float(r["close"])} for r in reversed(idx_rows)]
    return by_sym, idx_bars


def load_earnings_events_as_of(
    conn: sqlite3.Connection,
    symbol: str,
    data_cutoff: str,
    *,
    lookback_days: int = 45,
) -> dict[str, Any]:
    """Load latest strictly-prior earnings filing (`rcept_dt < data_cutoff`) and YoY OP comparison.

    Uses `rcept_dt < data_cutoff` (strictly less) so same-day announcement timing is never leaked.
    """
    cutoff = _validate_day(data_cutoff)
    cutoff_d = date.fromisoformat(cutoff)
    try:
        rows = conn.execute(
            """SELECT bsns_year, reprt_code, fs_div, rcept_no, rcept_dt, revenue, operating_profit
               FROM financials_pit
               WHERE symbol = ? AND rcept_dt < ? AND operating_profit IS NOT NULL
               ORDER BY rcept_dt DESC,
                        CASE WHEN fs_div = 'CFS' THEN 0 ELSE 1 END,
                        bsns_year DESC, reprt_code DESC
               LIMIT 12""",
            (symbol, cutoff),
        ).fetchall()
    except sqlite3.OperationalError:
        return {"available": False, "reason": "financials_table_missing"}

    if not rows:
        return {"available": False, "reason": "no_prior_filing"}

    latest = None
    for r in rows:
        rdt = str(r["rcept_dt"] or "")
        if len(rdt) != 10:
            continue
        age_days = (cutoff_d - date.fromisoformat(rdt)).days
        if 1 <= age_days <= max(1, int(lookback_days)):
            latest = r
            break
    if latest is None:
        return {"available": False, "reason": "no_recent_filing"}

    op = float(latest["operating_profit"])
    rev = float(latest["revenue"]) if latest["revenue"] is not None else None
    prev_year = int(latest["bsns_year"]) - 1
    reprt_code = str(latest["reprt_code"])
    fs_div = str(latest["fs_div"])
    latest_rdt = str(latest["rcept_dt"])

    prev_row = conn.execute(
        """SELECT operating_profit, revenue, rcept_dt
           FROM financials_pit
           WHERE symbol = ? AND bsns_year = ? AND reprt_code = ? AND fs_div = ?
             AND rcept_dt <= ? AND operating_profit IS NOT NULL
           ORDER BY rcept_dt DESC
           LIMIT 1""",
        (symbol, prev_year, reprt_code, fs_div, latest_rdt),
    ).fetchone()

    prev_op = float(prev_row["operating_profit"]) if prev_row and prev_row["operating_profit"] is not None else None
    prev_rev = float(prev_row["revenue"]) if prev_row and prev_row["revenue"] is not None else None
    op_yoy_pct: float | None = None
    op_turnaround = False
    if prev_op is not None:
        if prev_op > 0:
            op_yoy_pct = (op - prev_op) / abs(prev_op) * 100.0
        elif prev_op <= 0 and op > 0:
            op_turnaround = True
    rev_yoy_pct = ((rev - prev_rev) / abs(prev_rev) * 100.0) if (rev is not None and prev_rev is not None and prev_rev > 0) else None
    earnings_positive = bool(op > 0 and (op_turnaround or (op_yoy_pct is not None and op_yoy_pct >= 20.0)))

    return {
        "available": True,
        "rcept_dt": latest_rdt,
        "bsns_year": int(latest["bsns_year"]),
        "reprt_code": reprt_code,
        "fs_div": fs_div,
        "operating_profit": op,
        "prev_operating_profit": prev_op,
        "op_yoy_pct": round(op_yoy_pct, 2) if op_yoy_pct is not None else None,
        "rev_yoy_pct": round(rev_yoy_pct, 2) if rev_yoy_pct is not None else None,
        "op_turnaround_positive": op_turnaround,
        "earnings_positive": earnings_positive,
    }


def compute_daily_sector_rotation_map(
    conn: sqlite3.Connection,
    data_cutoff: str,
    *,
    lookback_days: int = 25,
) -> dict[str, Any]:
    """Precompute causal sector rotation stats (5d turnover rank, 20d return, breadth, leader) once per day."""
    cutoff = _validate_day(data_cutoff)
    need_days = max(21, int(lookback_days))
    try:
        day_rows = conn.execute(
            "SELECT DISTINCT day FROM daily_ohlcv WHERE day <= ? ORDER BY day DESC LIMIT ?",
            (cutoff, need_days),
        ).fetchall()
    except sqlite3.OperationalError:
        return {"available": False, "cutoff_day": cutoff, "sectors": {}, "symbol_map": {}}

    days = [str(r["day"]) for r in reversed(day_rows)]
    if len(days) < 21:
        return {"available": False, "cutoff_day": cutoff, "sectors": {}, "symbol_map": {}}

    eff_day = days[-1]
    base_20d = days[-21]
    last5_set = set(days[-5:])

    ks_rows = conn.execute(
        "SELECT day, close FROM index_ohlcv WHERE index_code = 'KS11' AND day IN (?, ?) AND close > 0",
        (base_20d, eff_day),
    ).fetchall()
    ks_map = {str(r["day"]): float(r["close"]) for r in ks_rows}
    ks_ret_20d = (
        (ks_map[eff_day] / ks_map[base_20d] - 1.0) * 100.0
        if (base_20d in ks_map and eff_day in ks_map and ks_map[base_20d] > 0)
        else 0.0
    )

    placeholders = ",".join("?" for _ in days[-21:])
    try:
        rows = conn.execute(
            f"""SELECT d.symbol, d.day, d.adj_close, d.close, d.turnover_krw, m.sector_name
                FROM daily_ohlcv d
                JOIN symbols_meta m ON m.symbol = d.symbol
                WHERE d.day IN ({placeholders})
                  AND d.state = 'traded'
                  AND COALESCE(m.sector_name, '') != ''
                  AND m.sector_name != '스팩'""",
            days[-21:],
        ).fetchall()
    except sqlite3.OperationalError:
        return {"available": False, "cutoff_day": cutoff, "sectors": {}, "symbol_map": {}}

    sym_sector: dict[str, str] = {}
    sym_closes: dict[str, list[tuple[str, float]]] = {}
    sym_to5: dict[str, float] = {}
    sec_to5: dict[str, float] = {}
    sec_syms_5d: dict[str, dict[str, float]] = {}

    for r in rows:
        sym = str(r["symbol"])
        d_s = str(r["day"])
        sec = str(r["sector_name"])
        px = float(r["adj_close"] if r["adj_close"] is not None else (r["close"] or 0.0))
        to_v = float(r["turnover_krw"] or 0.0)
        sym_sector[sym] = sec
        if px > 0:
            sym_closes.setdefault(sym, []).append((d_s, px))
        if d_s in last5_set:
            sym_to5[sym] = sym_to5.get(sym, 0.0) + to_v
            sec_to5[sec] = sec_to5.get(sec, 0.0) + to_v
            b = sec_syms_5d.setdefault(sec, {})
            b[sym] = b.get(sym, 0.0) + to_v

    # Compute per-symbol 20d return and SMA20 check on eff_day
    sym_sma20_ok: dict[str, bool] = {}
    sym_ret20: dict[str, float] = {}
    sec_rets: dict[str, list[float]] = {}
    sec_above: dict[str, list[int]] = {}
    for sym, series in sym_closes.items():
        if series[-1][0] != eff_day:
            continue
        vals = [p for _, p in series]
        last20 = vals[-20:]
        if len(last20) >= 20:
            sma20 = sum(last20) / 20.0
            above = 1 if last20[-1] >= sma20 else 0
            sym_sma20_ok[sym] = bool(above)
            sec_above.setdefault(sym_sector[sym], []).append(above)
        if series[0][0] == base_20d and series[0][1] > 0:
            ret_pct = (series[-1][1] / series[0][1] - 1.0) * 100.0
            sym_ret20[sym] = ret_pct
            sec_rets.setdefault(sym_sector[sym], []).append(ret_pct)

    ranked_secs = sorted(sec_to5.items(), key=lambda kv: (-kv[1], kv[0]))
    sectors_out: dict[str, dict[str, Any]] = {}
    for rank_idx, (sec, tot_to) in enumerate(ranked_secs, 1):
        rets = sec_rets.get(sec) or []
        abvs = sec_above.get(sec) or []
        sec_ret_20d = (sum(rets) / len(rets)) if rets else 0.0
        breadth_20 = (sum(abvs) / len(abvs)) if abvs else 0.0
        # Leader is #1 symbol by 5d turnover in sector
        leader_map = sec_syms_5d.get(sec) or {}
        leader_sym = max(leader_map.items(), key=lambda kv: (kv[1], kv[0]))[0] if leader_map else None
        leader_persists = bool(leader_sym and sym_sma20_ok.get(leader_sym, False))
        sectors_out[sec] = {
            "sector_name": sec,
            "sector_turnover_rank": rank_idx,
            "sector_turnover_5d_krw": tot_to,
            "sector_ret_20d_pct": round(sec_ret_20d, 3),
            "sector_breadth_above_sma20": round(breadth_20, 4),
            "leader_symbol": leader_sym,
            "leader_persists": leader_persists,
            "member_count": len(abvs),
        }

    symbol_map: dict[str, dict[str, Any]] = {}
    for sym, sec in sym_sector.items():
        if sec not in sectors_out or sym not in sym_ret20:
            continue
        sec_info = sectors_out[sec]
        rs_vs_ks11 = sym_ret20[sym] - ks_ret_20d
        symbol_map[sym] = {
            "available": True,
            **sec_info,
            "symbol_ret_20d_pct": round(sym_ret20[sym], 3),
            "ks11_ret_20d_pct": round(ks_ret_20d, 3),
            "symbol_rs_vs_ks11_20d_pct": round(rs_vs_ks11, 3),
        }

    return {
        "available": True,
        "cutoff_day": eff_day,
        "ks11_ret_20d_pct": round(ks_ret_20d, 3),
        "sectors": sectors_out,
        "symbol_map": symbol_map,
    }


def load_sector_rotation_context_as_of(
    conn: sqlite3.Connection,
    symbol: str,
    data_cutoff: str,
    *,
    lookback_days: int = 25,
    precomputed_map: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return strictly causal sector rotation context for a single symbol."""
    if isinstance(precomputed_map, dict) and precomputed_map.get("available"):
        hit = (precomputed_map.get("symbol_map") or {}).get(symbol)
        if isinstance(hit, dict):
            return hit
        return {"available": False, "reason": "symbol_sector_missing_or_insufficient"}

    cutoff = _validate_day(data_cutoff)
    meta_row = conn.execute("SELECT sector_name FROM symbols_meta WHERE symbol = ?", (symbol,)).fetchone()
    sec_name = str(meta_row["sector_name"] or "") if meta_row else ""
    if not sec_name or sec_name == "스팩":
        return {"available": False, "reason": "sector_missing_or_spac"}

    rot_map = compute_daily_sector_rotation_map(conn, cutoff, lookback_days=lookback_days)
    if not rot_map.get("available"):
        return {"available": False, "reason": "insufficient_history"}
    hit = (rot_map.get("symbol_map") or {}).get(symbol)
    if isinstance(hit, dict):
        return hit
    return {"available": False, "reason": "symbol_not_traded_in_window"}
