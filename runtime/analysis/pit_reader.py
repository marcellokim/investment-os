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
DEFAULT_INDEX_CODES: tuple[str, ...] = ("KS11", "KQ11", "US500", "IXIC", "SOXX")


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
    if meta and meta.get("sector_name"):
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
    max_day_on_cutoff = latest_trading_day(conn, on_or_before=cutoff)
    if meta is not None and max_day_on_cutoff is not None:
        meta["is_delisted_as_of_cutoff"] = bool(meta["last_seen_day"] and meta["last_seen_day"] < max_day_on_cutoff)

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


def load_ml_score_as_of(
    conn: sqlite3.Connection,
    symbol: str,
    data_cutoff: str,
) -> dict[str, Any] | None:
    """Load latest causal ML cross-sectional score (`day <= data_cutoff`), preferring `lgbm_reg_v25`."""
    cutoff = _validate_day(data_cutoff)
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
    except sqlite3.OperationalError:
        return None
    return dict(row) if row else None
