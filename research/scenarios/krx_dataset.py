"""Pure-stdlib PIT KRX multi-year dataset builder and purged OOS pattern selector.

Eliminates survivorship bias by preserving later-delisted symbols through their
last trading date, marks halted/no-trade days explicitly per `data.validate`,
enforces an embargo gap between IS and OOS windows, and emits deterministic
`enabled_patterns` decisions with `order_authorized: False`.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from research import mnf_patterns
from research.scenarios import data as scenario_data


def _next_weekday_iso(day_iso: str) -> str:
    cur = date.fromisoformat(day_iso) + timedelta(days=1)
    while cur.weekday() >= 5:
        cur += timedelta(days=1)
    return cur.isoformat()


def build_krx_pit_snapshots(
    daily_bars_by_symbol: dict[str, list[dict]],
    *,
    index_bars: dict[str, list[dict]],
    investor_flows_by_symbol: dict[str, dict[str, dict]] | None = None,
    suspended_by_day: dict[str, set[str]] | None = None,
    delisted_by_symbol: dict[str, str] | None = None,
    market_by_symbol: dict[str, str] | None = None,
    retrieved_at: str | None = None,
    kind: str = "korean",
) -> dict[str, dict]:
    """Assemble strict `research.scenarios.data.validate`-compatible PIT daily snapshots."""
    if kind not in {"korean", "synthetic"}:
        raise ValueError("kind must be 'korean' or 'synthetic'")
    if not daily_bars_by_symbol or not index_bars:
        raise ValueError("daily_bars_by_symbol and index_bars are required")

    flows_src = investor_flows_by_symbol or {}
    suspended = suspended_by_day or {}
    delisted = delisted_by_symbol or {}
    markets = market_by_symbol or {}

    bars_idx: dict[str, dict[str, dict]] = {}
    all_days_set: set[str] = set()
    for sym, rows in daily_bars_by_symbol.items():
        if not scenario_data.SYMBOL.fullmatch(sym):
            raise ValueError(f"invalid symbol: {sym}")
        by_day: dict[str, dict] = {}
        for row in rows:
            d_iso = scenario_data.session(row["date"])
            by_day[d_iso] = {
                "open": row["open"],
                "high": row["high"],
                "low": row["low"],
                "close": row["close"],
                "volume": row["volume"],
            }
            all_days_set.add(d_iso)
        bars_idx[sym] = by_day

    idx_map: dict[str, dict[str, dict]] = {}
    for idx_name, rows in index_bars.items():
        key = idx_name if idx_name.startswith("index:") else f"index:{idx_name}"
        by_day = {}
        for row in rows:
            d_iso = scenario_data.session(row["date"])
            by_day[d_iso] = {
                "open": row["open"],
                "high": row["high"],
                "low": row["low"],
                "close": row["close"],
                "volume": row["volume"],
            }
            all_days_set.add(d_iso)
        idx_map[key] = by_day

    days = sorted(all_days_set)
    if not days:
        raise ValueError("no trading days available")

    now_iso = retrieved_at or scenario_data.now()
    snapshots: dict[str, dict] = {}
    for i, day in enumerate(days):
        next_day = days[i + 1] if i + 1 < len(days) else _next_weekday_iso(day)
        next_0800 = scenario_data.cutoff(next_day, "08:00").isoformat()
        same_1800 = scenario_data.cutoff(day, "18:00").isoformat()
        halted_today = suspended.get(day, set())

        krx_rows: dict[str, dict] = {}
        fdr_rows: dict[str, dict] = {}
        flow_rows: dict[str, dict] = {}

        for sym in sorted(bars_idx):
            delist_day = delisted.get(sym)
            if delist_day is not None and day > delist_day:
                continue
            mkt = markets.get(sym, "KOSPI")
            if sym in halted_today:
                krx_rows[sym] = {"symbol": sym, "market": mkt, "state": "halted", "bar": None}
                continue
            bar = bars_idx[sym].get(day)
            if bar is None:
                continue
            if bar["volume"] == 0:
                krx_rows[sym] = {"symbol": sym, "market": mkt, "state": "no_trade", "bar": None}
            else:
                krx_rows[sym] = {"symbol": sym, "market": mkt, "state": "traded", "bar": dict(bar)}
                fdr_rows[sym] = dict(bar)
            sym_flow = flows_src.get(sym, {}).get(day)
            if sym_flow is not None:
                flow_rows[sym] = {
                    "foreign_net": int(sym_flow["foreign_net"]),
                    "institution_net": int(sym_flow["institution_net"]),
                }

        for idx_key, by_day in idx_map.items():
            idx_bar = by_day.get(day)
            if idx_bar is not None:
                fdr_rows[idx_key] = dict(idx_bar)

        snap = {
            "day": day,
            "kind": kind,
            "krx": scenario_data.packet(krx_rows, now_iso, available=now_iso, assumed=next_0800),
            "fdr": scenario_data.packet(fdr_rows, now_iso, available=now_iso, assumed=next_0800),
            "pykrx": scenario_data.packet(flow_rows, now_iso, available=now_iso, assumed=same_1800),
        }
        scenario_data.validate(day, snap)
        snapshots[day] = snap
    return snapshots


def _summarize_trades(trades: list[Decimal]) -> dict:
    if not trades:
        return {
            "trades": 0,
            "win_rate": "0.0000",
            "avg_return_pct": "0.0000",
            "ex_top2_return_pct": "0.0000",
        }
    wins = sum(1 for r in trades if r > 0)
    avg_ret = sum(trades, Decimal("0")) / Decimal(len(trades))
    trimmed = sorted(trades)[:-2] if len(trades) > 2 else []
    ex_top2 = (sum(trimmed, Decimal("0")) / Decimal(len(trimmed))) if trimmed else Decimal("0")
    return {
        "trades": len(trades),
        "win_rate": f"{Decimal(wins) / Decimal(len(trades)):.4f}",
        "avg_return_pct": f"{avg_ret:.4f}",
        "ex_top2_return_pct": f"{ex_top2:.4f}",
    }


def evaluate_patterns_oos(
    bars_by_symbol: dict[str, list[dict]],
    *,
    split_ratio: float = 0.7,
    hold_bars: int = 5,
    cost_bps: Decimal = Decimal("25"),
    min_oos_trades: int = 5,
    min_oos_expectancy_pct: Decimal = Decimal("0.0"),
) -> dict:
    """Evaluate MNF P01-P08 causally with a purged embargo gap between IS and OOS."""
    if not (0.3 <= split_ratio <= 0.9):
        raise ValueError("split_ratio must be in [0.3, 0.9]")
    if type(hold_bars) is not int or hold_bars < 1:
        raise ValueError("hold_bars must be a positive integer")
    cost_pct = Decimal(str(cost_bps)) / Decimal("100")

    all_days = sorted({row["date"] for rows in bars_by_symbol.values() for row in rows})
    if len(all_days) < 40:
        raise ValueError("need at least 40 unique trading days for IS/embargo/OOS evaluation")
    split_idx = int(len(all_days) * split_ratio)
    is_end_day = all_days[max(0, split_idx - hold_bars - 1)]
    oos_start_day = all_days[min(len(all_days) - 1, split_idx)]

    pattern_ids = tuple(mnf_patterns.PATTERN_IDS)
    is_returns: dict[str, list[Decimal]] = {pid: [] for pid in pattern_ids}
    oos_returns: dict[str, list[Decimal]] = {pid: [] for pid in pattern_ids}

    for sym, bars in sorted(bars_by_symbol.items()):
        _ = sym
        n = len(bars)
        for i in range(20, n - hold_bars - 1):
            signal_day = bars[i]["date"]
            # Embargo gap: drop signals whose forward label overlaps the IS/OOS boundary.
            if is_end_day < signal_day < oos_start_day:
                continue
            entry_px = Decimal(str(bars[i + 1]["open"]))
            exit_px = Decimal(str(bars[i + hold_bars]["close"]))
            if entry_px <= 0:
                continue
            net_ret_pct = (exit_px / entry_px - Decimal("1")) * Decimal("100") - cost_pct
            win_start = max(0, i - 140)
            win = bars[win_start:i + 1]
            res = mnf_patterns.evaluate_all_patterns(win, end=len(win) - 1)
            bucket = is_returns if signal_day <= is_end_day else oos_returns
            for pid, detail in res["patterns"].items():
                if pid in bucket and detail.get("matched") is True:
                    bucket[pid].append(net_ret_pct)

    metrics: dict[str, dict] = {}
    enabled: list[str] = []
    disabled: dict[str, str] = {}
    for pid in pattern_ids:
        is_m = _summarize_trades(is_returns[pid])
        oos_m = _summarize_trades(oos_returns[pid])
        oos_avg = Decimal(oos_m["avg_return_pct"])
        if oos_m["trades"] < min_oos_trades:
            status = "disabled"
            disabled[pid] = f"insufficient_oos_trades:{oos_m['trades']}<{min_oos_trades}"
        elif oos_avg <= Decimal(str(min_oos_expectancy_pct)):
            status = "disabled"
            disabled[pid] = f"non_positive_oos_expectancy:{oos_avg}"
        else:
            status = "enabled"
            enabled.append(pid)
        metrics[pid] = {"status": status, "is": is_m, "oos": oos_m}

    return {
        "status": "ok",
        "is_end_day": is_end_day,
        "oos_start_day": oos_start_day,
        "purged_embargo_bars": hold_bars,
        "cost_bps": str(cost_bps),
        "enabled_patterns": enabled,
        "disabled_patterns": disabled,
        "patterns": metrics,
        "order_authorized": False,
    }


def save_krx_dataset_bundle(
    store_root: Path,
    snapshots: dict[str, dict],
    *,
    coverage: dict,
    oos_report: dict | None = None,
) -> dict:
    """Publish snapshots via `research.scenarios.data.publish` and persist optional OOS report."""
    dataset_id = scenario_data.publish(store_root, snapshots, coverage=coverage)
    report_path = None
    if oos_report is not None:
        if oos_report.get("order_authorized") is not False:
            raise ValueError("oos_report requires order_authorized=False")
        report_path = Path(store_root) / "datasets" / f"{dataset_id}.oos_patterns.json"
        scenario_data.write(report_path, oos_report)
    return {
        "status": "ok",
        "dataset_id": dataset_id,
        "sessions": len(snapshots),
        "enabled_patterns": list(oos_report.get("enabled_patterns", ())) if oos_report else [],
        "oos_report_path": str(report_path) if report_path else None,
        "order_authorized": False,
    }


DEFAULT_KRX_30_UNIVERSE: tuple[tuple[str, str], ...] = (
    ("005930", "KOSPI"), ("000660", "KOSPI"), ("005380", "KOSPI"), ("000270", "KOSPI"),
    ("035420", "KOSPI"), ("035720", "KOSPI"), ("051910", "KOSPI"), ("006400", "KOSPI"),
    ("068270", "KOSPI"), ("207940", "KOSPI"), ("105560", "KOSPI"), ("055550", "KOSPI"),
    ("086790", "KOSPI"), ("005490", "KOSPI"), ("012330", "KOSPI"), ("012450", "KOSPI"),
    ("009540", "KOSPI"), ("329180", "KOSPI"), ("042660", "KOSPI"), ("034020", "KOSPI"),
    ("010140", "KOSPI"), ("066570", "KOSPI"), ("003550", "KOSPI"), ("032830", "KOSPI"),
    ("015760", "KOSPI"), ("017670", "KOSPI"), ("030200", "KOSPI"), ("096770", "KOSPI"),
    ("247540", "KOSDAQ"), ("086520", "KOSDAQ"),
)


def _df_to_bars(df) -> tuple[list[dict], int]:
    bars: list[dict] = []
    skipped = 0
    for idx, row in df.iterrows():
        try:
            d_iso = idx.date().isoformat()
            o = float(row["Open"])
            h = float(row["High"])
            low = float(row["Low"])
            c = float(row["Close"])
            v = float(row["Volume"])
            if not (all(scenario_data.numeric(x) and x > 0 for x in (o, h, low, c))
                    and scenario_data.numeric(v) and v >= 0):
                skipped += 1
                continue
            if not (low <= min(o, c) <= max(o, c) <= h):
                skipped += 1
                continue
            bars.append({"date": d_iso, "open": o, "high": h, "low": low, "close": c, "volume": v})
        except (KeyError, TypeError, ValueError, AttributeError):
            skipped += 1
    bars.sort(key=lambda r: r["date"])
    return bars, skipped


def fetch_fdr_krx_dataset(
    universe: list[tuple[str, str]] | tuple[tuple[str, str], ...] = DEFAULT_KRX_30_UNIVERSE,
    *,
    start: str = "2024-01-02",
    end: str = "2026-12-28",
) -> tuple[dict[str, list[dict]], dict[str, list[dict]], dict[str, str], dict]:
    """Lazy-import FinanceDataReader to fetch multi-year KRX OHLCV bars and KS11/KQ11 indices."""
    import FinanceDataReader as fdr  # noqa: PLC0415

    bars_by_symbol: dict[str, list[dict]] = {}
    market_by_symbol: dict[str, str] = {}
    skipped_rows = 0
    failed_symbols: list[str] = []

    for sym, mkt in universe:
        try:
            df = fdr.DataReader(sym, start, end)
            if df is None or len(df) == 0:
                failed_symbols.append(sym)
                continue
            bars, sk = _df_to_bars(df)
            skipped_rows += sk
            if bars:
                bars_by_symbol[sym] = bars
                market_by_symbol[sym] = mkt
            else:
                failed_symbols.append(sym)
        except Exception:
            failed_symbols.append(sym)

    index_bars: dict[str, list[dict]] = {}
    for code, name in (("KS11", "KOSPI"), ("KQ11", "KOSDAQ")):
        df = fdr.DataReader(code, start, end)
        bars, sk = _df_to_bars(df)
        skipped_rows += sk
        if bars:
            index_bars[name] = bars

    stats = {
        "requested_symbols": len(universe),
        "fetched_symbols": len(bars_by_symbol),
        "failed_symbols": failed_symbols,
        "skipped_anomalous_rows": skipped_rows,
        "index_codes": sorted(index_bars),
    }
    return bars_by_symbol, index_bars, market_by_symbol, stats


def main(argv=None) -> int:
    import argparse  # noqa: PLC0415
    import json  # noqa: PLC0415

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="fetch 1-3y KRX dataset via FDR and run purged P01-P08 OOS selection")
    b.add_argument("--store", type=Path, required=True)
    b.add_argument("--start", default="2024-01-02")
    b.add_argument("--end", default="2026-12-28")
    b.add_argument("--split-ratio", type=float, default=0.7)
    b.add_argument("--hold-bars", type=int, default=5)
    b.add_argument("--cost-bps", default="25")
    b.add_argument("--min-oos-trades", type=int, default=10)
    args = parser.parse_args(argv)

    if args.cmd == "build":
        bars_map, idx_map, mkt_map, fetch_stats = fetch_fdr_krx_dataset(start=args.start, end=args.end)
        if not bars_map or "KOSPI" not in idx_map:
            print(json.dumps({"status": "error", "reason": "insufficient_fdr_data", "fetch": fetch_stats}, ensure_ascii=False))
            return 1
        retrieved = scenario_data.now()
        snaps = build_krx_pit_snapshots(
            bars_map,
            index_bars=idx_map,
            market_by_symbol=mkt_map,
            retrieved_at=retrieved,
            kind="korean",
        )
        oos = evaluate_patterns_oos(
            bars_map,
            split_ratio=args.split_ratio,
            hold_bars=args.hold_bars,
            cost_bps=Decimal(str(args.cost_bps)),
            min_oos_trades=args.min_oos_trades,
        )
        oos["fetch_stats"] = fetch_stats
        oos["retrieved_at_kst"] = retrieved
        coverage = {
            "calendar": f"FDR-KRX-{args.start}-to-{args.end}",
            "price_basis": "FDR adjusted daily OHLCV (current 30 large-cap universe; price-only)",
        }
        bundle = save_krx_dataset_bundle(args.store.resolve(), snaps, coverage=coverage, oos_report=oos)
        print(json.dumps({**bundle, "fetch": fetch_stats, "oos": oos}, ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
