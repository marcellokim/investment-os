"""One-stop read-only daily operations pipeline (pre-open / intraday / post-close).

Pure Python 3.12 stdlib. Never submits orders; every output carries `order_authorized: False`.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
import json
from pathlib import Path
from typing import Callable

from runtime.broker import ipc as _ipc
from runtime.broker.kis_exec_service import ADDRESS as EXEC_SOCKET
from runtime.broker.kis_market_service import ADDRESS as MARKET_SOCKET
from runtime.broker.kis_transport import redact_secrets_and_pii
from runtime.core.common import SEOUL, is_vi_active, locked, now, read, session, timestamp, write
from runtime.ops import ingest as mnf_ingest
from runtime.ops import notify as mnf_notify

DEFAULT_DAILY_STORE = Path(__file__).resolve().parents[2] / ".local" / "daily"
DEFAULT_WS_SNAPSHOT = Path(__file__).resolve().parents[2] / ".local" / "ws" / "snapshot.json"
DEFAULT_WATCH_SYMBOLS = ("005930", "000660", "005380", "035420")


def previous_weekday(day_iso: str) -> str:
    """Return the most recent prior weekday (Mon-Fri) as ISO YYYY-MM-DD."""
    cursor = date.fromisoformat(session(day_iso)) - timedelta(days=1)
    while cursor.weekday() >= 5:
        cursor -= timedelta(days=1)
    return cursor.isoformat()


def _safe_socket_call(
    socket_path: str | Path,
    payload: dict,
    *,
    caller: Callable[[str | Path, dict], dict] | None = None,
    timeout: float = 15.0,
) -> dict:
    try:
        if caller is not None:
            reply = caller(socket_path, payload)
        else:
            reply = _ipc.call_unix_socket(socket_path, payload, timeout=timeout, validate_status=True)
        return redact_secrets_and_pii(reply)  # defense-in-depth double scrub
    except (OSError, ValueError, RuntimeError) as exc:
        return {"status": "unavailable", "reason": str(exc)[:160], "order_authorized": False}


def _read_account_balance(exec_socket: str | Path, *, caller=None) -> dict:
    res = _safe_socket_call(exec_socket, {"op": "balance"}, caller=caller)
    if res.get("status") != "ok":
        return {"status": "unavailable", "reason": res.get("reason") or res.get("error", "exec_unavailable"), "order_authorized": False}
    resp = res.get("response") or {}
    summary = (resp.get("output2") or [{}])[0] if isinstance(resp.get("output2"), list) else {}
    holdings = resp.get("output1") if isinstance(resp.get("output1"), list) else []
    return {
        "status": "ok",
        "cash_krw": summary.get("dnca_tot_amt"),
        "total_eval_krw": summary.get("tot_evlu_amt"),
        "holding_count": len(holdings),
        "holdings": [
            {
                "symbol": row.get("pdno"),
                "name": row.get("prdt_name"),
                "qty": row.get("hldg_qty"),
                "avg_price_krw": row.get("pchs_avg_pric"),
                "eval_pnl_pct": row.get("evlu_pfls_rt"),
            }
            for row in holdings[:30]
            if isinstance(row, dict)
        ],
        "observed_at": now(),
        "order_authorized": False,
    }


def _read_daily_fills(exec_socket: str | Path, start_yyyymmdd: str, end_yyyymmdd: str, *, caller=None) -> dict:
    res = _safe_socket_call(
        exec_socket,
        {"op": "daily_fills", "start_date": start_yyyymmdd, "end_date": end_yyyymmdd},
        caller=caller,
    )
    if res.get("status") != "ok":
        return {"status": "unavailable", "reason": res.get("reason") or res.get("error", "exec_unavailable"), "order_authorized": False}
    resp = res.get("response") or {}
    rows = resp.get("output1") if isinstance(resp.get("output1"), list) else []
    summary = resp.get("output2") if isinstance(resp.get("output2"), dict) else {}
    return {
        "status": "ok",
        "row_count": len(rows),
        "tot_ord_qty": summary.get("tot_ord_qty"),
        "tot_ccld_qty": summary.get("tot_ccld_qty"),
        "tot_ccld_amt": summary.get("tot_ccld_amt"),
        "rows": [
            {
                "odno": r.get("odno"),
                "orgn_odno": r.get("orgn_odno"),
                "symbol": r.get("pdno"),
                "name": r.get("prdt_name"),
                "side": r.get("sll_buy_dvsn_cd_name"),
                "ord_qty": r.get("ord_qty"),
                "ccld_qty": r.get("tot_ccld_qty"),
                "rmn_qty": r.get("rmn_qty"),
                "ord_unpr": r.get("ord_unpr"),
            }
            for r in rows[:40]
            if isinstance(r, dict)
        ],
        "observed_at": now(),
        "order_authorized": False,
    }


def _read_market_indices(market_socket: str | Path, *, caller=None) -> dict:
    indices = {}
    for name, code in (("KOSPI", "0001"), ("KOSDAQ", "1001")):
        snap = _safe_socket_call(market_socket, {"op": "index_snapshot", "code": code}, caller=caller)
        indices[name] = snap if snap.get("status") == "ok" else {"status": "unavailable", "reason": snap.get("reason") or snap.get("error", "unavailable")}
    return indices


def _read_symbol_quotes(market_socket: str | Path, symbols: tuple[str, ...] | list[str], *, caller=None) -> list[dict]:
    items = []
    for sym in symbols:
        q = _safe_socket_call(market_socket, {"op": "quote", "symbol": sym}, caller=caller)
        if q.get("status") == "ok":
            items.append({
                "symbol": sym,
                "status": "ok",
                "price_krw": q.get("price_krw"),
                "change_pct": q.get("change_pct"),
                "volume": q.get("volume"),
                "vi_active": is_vi_active(q.get("vi_cls_code")),
            })
        else:
            items.append({"symbol": sym, "status": "unavailable", "reason": q.get("reason") or q.get("error", "unavailable")})
    return items


WS_STALE_SECONDS = 300


def _compute_snapshot_freshness(data: dict, *, reference_at: str | None = None) -> tuple[int | None, bool]:
    raw_ts = (
        data.get("updated_at")
        or data.get("updated_at_kst")
        or data.get("last_seen_event_at")
        or data.get("last_event_at")
    )
    if not isinstance(raw_ts, str) or not raw_ts.strip():
        return None, True
    try:
        ref_dt = timestamp(reference_at or now())
        upd_dt = timestamp(raw_ts)
    except ValueError:
        return None, True
    age = max(0, int((ref_dt - upd_dt).total_seconds()))
    return age, age > WS_STALE_SECONDS


def _read_ws_snapshot(ws_snapshot_path: Path | None, *, reference_at: str | None = None) -> dict:
    if ws_snapshot_path is None or not Path(ws_snapshot_path).is_file():
        return {"status": "unavailable", "reason": "ws_snapshot_missing", "age_seconds": None, "stale": True, "order_authorized": False}
    try:
        data = read(Path(ws_snapshot_path))
        age_seconds, stale = _compute_snapshot_freshness(data, reference_at=reference_at)
        return {"status": "ok", **data, "age_seconds": age_seconds, "stale": stale, "order_authorized": False}
    except (OSError, ValueError) as exc:
        return {"status": "unavailable", "reason": str(exc)[:160], "age_seconds": None, "stale": True, "order_authorized": False}


def _persist_daily(store: Path, day_iso: str, stem: str, payload: dict, markdown: str) -> dict[str, str]:
    target_dir = Path(store) / "daily" / day_iso
    json_path = target_dir / f"{stem}.json"
    md_path = target_dir / f"{stem}.md"
    with locked(target_dir):
        write(json_path, payload)
        md_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = md_path.with_suffix(".md.tmp")
        tmp.write_text(markdown, encoding="utf-8")
        tmp.replace(md_path)
    return {"json": str(json_path), "markdown": str(md_path)}


def _format_pre_open_md(report: dict) -> str:
    lines = [
        f"# Investment OS · 장전 브리핑 · {report['day']}",
        f"- 관측 시각: {report['observed_at']} (Asia/Seoul)",
        f"- 직전 거래일: {report['prior_session']}",
        "",
        "## 지수 현황",
    ]
    for mkt, info in (report.get("indices") or {}).items():
        if info.get("status") == "ok":
            lines.append(f"- {mkt}: {info.get('index_level')} ({info.get('change_pct')}%)")
        else:
            lines.append(f"- {mkt}: 조회 불가 ({info.get('reason', 'unavailable')})")

    sl = report.get("sector_leaders") or {}
    lines.extend(["", f"## 업종·주도주 스캔 ({sl.get('status', 'unavailable')})"])
    for mkt in ("KOSPI", "KOSDAQ"):
        sec = sl.get(mkt) or {}
        if sec.get("status") == "ok":
            top = sec.get("top_sectors_by_turnover") or []
            if top:
                summary = ", ".join(
                    f"{row['industry_name']}({row['breadth_ratio']})"
                    for row in top[:3]
                )
                lines.append(f"- {mkt}: {summary}")
        else:
            lines.append(f"- {mkt}: 미수집 ({sec.get('reason', 'unavailable')})")

    acct = report.get("account") or {}
    lines.extend(["", "## 계좌 (Gate D 읽기전용)"])
    if acct.get("status") == "ok":
        lines.append(f"- 예수금: {acct.get('cash_krw')}원 · 평가합계: {acct.get('total_eval_krw')}원 · 보유 {acct.get('holding_count')}종목")
    else:
        lines.append(f"- 조회 불가 ({acct.get('reason', 'unavailable')})")

    excs = report.get("dart_exceptions") or []
    lines.extend(["", f"## OpenDART 공시 ({len(excs)}건)"])
    for exc in excs[:5]:
        lines.append(f"- [{exc.get('scope')}] {exc.get('reason')}")
    lines.extend(["", "주문 권한 없음 (`order_authorized: false`)"])
    return "\n".join(lines) + "\n"


def _format_intraday_md(report: dict) -> str:
    ws_snap = report.get("ws_snapshot") or {}
    ws_status = ws_snap.get("status", "unavailable")
    if ws_status == "ok":
        age = ws_snap.get("age_seconds")
        if age is None:
            ws_label = "ok (시각 미확인 · stale)"
        elif ws_snap.get("stale"):
            ws_label = f"ok (지연 {age // 60}분 · stale)"
        else:
            ws_label = f"ok (실시간 · {age}초 전)"
    else:
        ws_label = ws_status
    lines = [
        f"# Investment OS · 장중 점검 · {report['day']} {report['observed_at'][11:16]} KST",
        f"- WS 스냅샷: {ws_label}",
        "",
        "## 관심 종목 시세/VI",
    ]
    for q in report.get("quotes") or ():
        if q.get("status") == "ok":
            vi = " · VI 발동" if q.get("vi_active") else ""
            lines.append(f"- {q['symbol']}: {q.get('price_krw')}원 ({q.get('change_pct')}%){vi}")
        else:
            lines.append(f"- {q['symbol']}: 조회 불가 ({q.get('reason', 'unavailable')})")
    fills = report.get("daily_fills") or {}
    lines.extend(["", "## 당일 주문·체결 (Gate D 읽기전용)"])
    if fills.get("status") == "ok":
        lines.append(f"- 총 주문 {fills.get('tot_ord_qty')}주 · 체결 {fills.get('tot_ccld_qty')}주 · 건수 {fills.get('row_count')}건")
    else:
        lines.append(f"- 조회 불가 ({fills.get('reason', 'unavailable')})")
    lines.extend(["", "주문 권한 없음 (`order_authorized: false`)"])
    return "\n".join(lines) + "\n"


def _format_post_close_md(report: dict) -> str:
    lines = [
        f"# Investment OS · 장후 복기 초안 · {report['day']}",
        f"- 관측 시각: {report['observed_at']} (Asia/Seoul)",
        "",
        "## 마감 지수",
    ]
    for mkt, info in (report.get("indices") or {}).items():
        if info.get("status") == "ok":
            lines.append(f"- {mkt}: {info.get('index_level')} ({info.get('change_pct')}%)")
        else:
            lines.append(f"- {mkt}: 조회 불가 ({info.get('reason', 'unavailable')})")
    acct = report.get("account") or {}
    fills = report.get("daily_fills") or {}
    lines.extend(["", "## 확정 대사 (Gate D 읽기전용)"])
    if acct.get("status") == "ok":
        lines.append(f"- 잔고 예수금: {acct.get('cash_krw')}원 · 평가합계: {acct.get('total_eval_krw')}원 · 보유 {acct.get('holding_count')}종목")
    else:
        lines.append(f"- 잔고 조회 불가 ({acct.get('reason', 'unavailable')})")
    if fills.get("status") == "ok":
        lines.append(f"- 당일 주문 {fills.get('tot_ord_qty')}주 · 체결 {fills.get('tot_ccld_qty')}주 · 건수 {fills.get('row_count')}건")
    else:
        lines.append(f"- 체결 조회 불가 ({fills.get('reason', 'unavailable')})")
    lines.extend(["", "주문 권한 없음 (`order_authorized: false`)"])
    return "\n".join(lines) + "\n"


def _collect_pit_analysis(
    cutoff: str,
    symbols: list[str],
    *,
    pit_db_path: Path | None = None,
) -> tuple[dict | None, list[dict]]:
    from runtime.analysis.fundamental import analyze_symbol_fundamentals_from_pit
    from runtime.analysis.market_regime import analyze_market_regime_from_pit
    from runtime.analysis.pit_reader import DEFAULT_PIT_DB, latest_trading_day, open_readonly
    from runtime.analysis.technical import analyze_symbol_technicals_from_pit

    db = Path(pit_db_path) if pit_db_path is not None else DEFAULT_PIT_DB
    conn = open_readonly(db)
    if conn is None:
        return None, []
    try:
        eff_cutoff = latest_trading_day(conn, on_or_before=cutoff) or cutoff
    finally:
        conn.close()
    mkt_env = analyze_market_regime_from_pit(eff_cutoff, db_path=db).to_dict()
    sym_rows: list[dict] = []
    for sym in symbols[:10]:
        fnd = analyze_symbol_fundamentals_from_pit(sym, eff_cutoff, db_path=db).to_dict()
        tec = analyze_symbol_technicals_from_pit(sym, eff_cutoff, db_path=db).to_dict()
        sym_rows.append({
            "symbol": sym,
            "hard_veto": fnd.get("verdict") == "HARD_VETO" or tec.get("verdict") == "HARD_VETO",
            "fundamental": fnd,
            "technical": tec,
        })
    return mkt_env, sym_rows


def _maybe_spawn_auto_backlog(
    event: dict,
    *,
    backlog_root: Path | None,
    notify_store: Path,
    notify: bool,
    telegram_env_path: Path | None,
    telegram_opener,
) -> dict | None:
    if backlog_root is None:
        return None
    from runtime.core import lessons_backlog

    decision = lessons_backlog.should_auto_spawn_backlog(event)
    if not decision["spawn"]:
        return None
    lsn = lessons_backlog.record_lesson(backlog_root, {
        "root_cause_tag": "D",
        "traceability": {"day": str(event.get("day") or now()[:10])},
        "applicability": f"When operational anomaly '{event.get('kind')}' occurs during daily pipeline",
        "summary": str(event.get("detail") or event.get("kind"))[:160],
        "disposition": "spawn_dev_backlog",
    })
    ticket = lessons_backlog.propose_backlog_item(backlog_root, {
        "title": f"Auto anomaly: {event.get('kind')}",
        "problem_statement": str(event.get("detail") or f"Repeated anomaly detected: {event.get('kind')}"),
        "evidence_lesson_ids": [lsn["lesson_id"]],
        "target_area": decision["suggested_target_area"],
        "severity": decision["suggested_severity"],
        "acceptance_criteria": ["anomaly root cause resolved and verified offline"],
    })
    if notify:
        ticket["alert_status"] = mnf_notify.send_backlog_alert(
            notify_store, ticket, env_path=telegram_env_path, opener=telegram_opener
        )
    return ticket


def run_pre_open_brief(
    store: Path,
    day_iso: str | None = None,
    *,
    prior_session: str | None = None,
    symbols: list[str] | tuple[str, ...] | None = None,
    market_socket: str | Path = MARKET_SOCKET,
    exec_socket: str | Path = EXEC_SOCKET,
    env_file: Path | None = mnf_ingest.DEFAULT_USER_ENV,
    inputs_mod=None,
    socket_caller=None,
    notify: bool = False,
    telegram_env_path: Path | None = None,
    telegram_opener=None,
    prefer_cached_ingest: bool = False,
    pit_db_path: Path | None = None,
    include_analysis: bool = True,
    dry_run: bool = False,
    auto_backlog_root: Path | None = None,
) -> dict:
    """Run one-stop pre-open briefing (ingest + KIS index + Gate D read-only balance + PIT analysis)."""
    from runtime.analysis.report_builder import build_daily_reports

    observed = now()
    target_day = session(day_iso or observed[:10])
    prior_iso = session(prior_session or previous_weekday(target_day))
    watch = list(symbols or DEFAULT_WATCH_SYMBOLS)
    store_path = Path(store).resolve()

    cached_path = store_path / "mnf" / "prep" / target_day / "ingest.json"
    cached_snap = None
    if cached_path.is_file():
        try:
            loaded = read(cached_path)
            if isinstance(loaded, dict) and loaded.get("order_authorized") is False:
                cached_snap = loaded
        except (OSError, ValueError):
            cached_snap = None

    if prefer_cached_ingest and cached_snap is not None:
        ingest_path, ingest_snap = cached_path, cached_snap
    else:
        ingest_path, ingest_snap = mnf_ingest.run_ingest(
            store_path, target_day, prior_iso, symbols=watch, env_file=env_file, inputs_mod=inputs_mod, fetched_at=observed
        )
        new_sl = (ingest_snap.get("sector_leaders") or {}).get("status")
        old_sl = (cached_snap.get("sector_leaders") or {}).get("status") if cached_snap else None
        if cached_snap is not None and old_sl == "ok" and new_sl == "unavailable":
            mnf_ingest.save_ingest_snapshot(store_path, target_day, cached_snap)
            ingest_path, ingest_snap = cached_path, cached_snap
    indices = _read_market_indices(market_socket, caller=socket_caller)
    account = _read_account_balance(exec_socket, caller=socket_caller)
    market_env = None
    sym_analyses: list[dict] = []
    if include_analysis:
        try:
            market_env, sym_analyses = _collect_pit_analysis(prior_iso, watch, pit_db_path=pit_db_path)
        except (OSError, ValueError, RuntimeError):
            market_env, sym_analyses = None, []

    report = {
        "phase": "pre_open",
        "day": target_day,
        "prior_session": prior_iso,
        "observed_at": observed,
        "symbols": watch,
        "ingest_path": str(ingest_path),
        "krx_breadth": ingest_snap.get("krx_breadth"),
        "sector_leaders": ingest_snap.get("sector_leaders"),
        "ecb_fx": ingest_snap.get("ecb_fx"),
        "dart_exceptions": ingest_snap.get("exceptions") or [],
        "indices": indices,
        "account": account,
        "market_regime_analysis": market_env,
        "symbol_analyses": sym_analyses,
        "order_authorized": False,
    }
    built = build_daily_reports("pre_open", report, market_envelope=market_env, symbol_analyses=sym_analyses)
    md = built["full_markdown"]
    paths = _persist_daily(store_path, target_day, "pre_open", report, md)
    report["artifact_paths"] = paths
    if notify and not dry_run:
        bundle = mnf_notify.send_daily_bundle(
            store_path,
            key=f"daily:{target_day}:pre_open",
            summary_text=built["summary_text"],
            md_report_path=Path(paths["markdown"]),
            caption=built["caption"],
            env_path=telegram_env_path,
            opener=telegram_opener,
        )
        report["notify_bundle"] = bundle
        report["notify_status"] = bundle["summary_status"]
    elif dry_run:
        report["notify_status"] = "dry_run_skipped"
    if auto_backlog_root is not None and all(v.get("status") != "ok" for v in indices.values()):
        ticket = _maybe_spawn_auto_backlog(
            {"kind": "data_missing_repeated", "repeat_count": 3, "day": target_day, "detail": "All index snapshots unavailable in pre_open brief"},
            backlog_root=auto_backlog_root,
            notify_store=store_path,
            notify=(notify and not dry_run),
            telegram_env_path=telegram_env_path,
            telegram_opener=telegram_opener,
        )
        if ticket is not None:
            report["auto_backlog_ticket"] = ticket
    return report


def run_intraday_check(
    store: Path,
    day_iso: str | None = None,
    *,
    symbols: list[str] | tuple[str, ...] | None = None,
    ws_snapshot_path: Path | None = DEFAULT_WS_SNAPSHOT,
    market_socket: str | Path = MARKET_SOCKET,
    exec_socket: str | Path = EXEC_SOCKET,
    socket_caller=None,
) -> dict:
    """Run one-stop intraday check (WS snapshot + REST quotes/VI + Gate D daily fills)."""
    observed = now()
    target_day = session(day_iso or observed[:10])
    watch = list(symbols or DEFAULT_WATCH_SYMBOLS)
    store_path = Path(store).resolve()
    hhmm = datetime.fromisoformat(observed).astimezone(SEOUL).strftime("%H%M")
    yyyymmdd = target_day.replace("-", "")

    ws_snap = _read_ws_snapshot(ws_snapshot_path, reference_at=observed)
    quotes = _read_symbol_quotes(market_socket, watch, caller=socket_caller)
    fills = _read_daily_fills(exec_socket, yyyymmdd, yyyymmdd, caller=socket_caller)
    report = {
        "phase": "intraday",
        "day": target_day,
        "observed_at": observed,
        "symbols": watch,
        "ws_snapshot": ws_snap,
        "quotes": quotes,
        "daily_fills": fills,
        "vi_alerts": [q["symbol"] for q in quotes if q.get("vi_active")],
        "order_authorized": False,
    }
    md = _format_intraday_md(report)
    paths = _persist_daily(store_path, target_day, f"intraday_{hhmm}", report, md)
    report["artifact_paths"] = paths
    return report


def run_post_close_review(
    store: Path,
    day_iso: str | None = None,
    *,
    symbols: list[str] | tuple[str, ...] | None = None,
    market_socket: str | Path = MARKET_SOCKET,
    exec_socket: str | Path = EXEC_SOCKET,
    env_file: Path | None = mnf_ingest.DEFAULT_USER_ENV,
    inputs_mod=None,
    socket_caller=None,
    notify: bool = False,
    telegram_env_path: Path | None = None,
    telegram_opener=None,
    pit_db_path: Path | None = None,
    include_analysis: bool = True,
    dry_run: bool = False,
    auto_backlog_root: Path | None = None,
) -> dict:
    """Run one-stop post-close review draft (indices + Gate D reconciliation + PIT analysis bundle)."""
    from runtime.analysis.report_builder import build_daily_reports

    observed = now()
    target_day = session(day_iso or observed[:10])
    watch = list(symbols or DEFAULT_WATCH_SYMBOLS)
    store_path = Path(store).resolve()
    yyyymmdd = target_day.replace("-", "")

    indices = _read_market_indices(market_socket, caller=socket_caller)
    account = _read_account_balance(exec_socket, caller=socket_caller)
    fills = _read_daily_fills(exec_socket, yyyymmdd, yyyymmdd, caller=socket_caller)
    market_env = None
    sym_analyses: list[dict] = []
    if include_analysis:
        try:
            market_env, sym_analyses = _collect_pit_analysis(target_day, watch, pit_db_path=pit_db_path)
        except (OSError, ValueError, RuntimeError):
            market_env, sym_analyses = None, []

    report = {
        "phase": "post_close",
        "day": target_day,
        "observed_at": observed,
        "symbols": watch,
        "indices": indices,
        "account": account,
        "daily_fills": fills,
        "market_regime_analysis": market_env,
        "symbol_analyses": sym_analyses,
        "order_authorized": False,
    }
    built = build_daily_reports("post_close", report, market_envelope=market_env, symbol_analyses=sym_analyses)
    md = built["full_markdown"]
    paths = _persist_daily(store_path, target_day, "post_close", report, md)
    report["artifact_paths"] = paths
    if notify and not dry_run:
        bundle = mnf_notify.send_daily_bundle(
            store_path,
            key=f"daily:{target_day}:post_close",
            summary_text=built["summary_text"],
            md_report_path=Path(paths["markdown"]),
            caption=built["caption"],
            env_path=telegram_env_path,
            opener=telegram_opener,
        )
        report["notify_bundle"] = bundle
        report["notify_status"] = bundle["summary_status"]
    elif dry_run:
        report["notify_status"] = "dry_run_skipped"
    if auto_backlog_root is not None and all(v.get("status") != "ok" for v in indices.values()):
        ticket = _maybe_spawn_auto_backlog(
            {"kind": "data_missing_repeated", "repeat_count": 3, "day": target_day, "detail": "All index snapshots unavailable in post_close review"},
            backlog_root=auto_backlog_root,
            notify_store=store_path,
            notify=(notify and not dry_run),
            telegram_env_path=telegram_env_path,
            telegram_opener=telegram_opener,
        )
        if ticket is not None:
            report["auto_backlog_ticket"] = ticket
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="phase", required=True)
    for name in ("pre-open", "intraday", "post-close"):
        p = sub.add_parser(name)
        p.add_argument("--store", type=Path, default=DEFAULT_DAILY_STORE)
        p.add_argument("--day", default=None)
        p.add_argument("--prior-session", default=None)
        p.add_argument("--symbols", nargs="*", default=None)
        p.add_argument("--env-file", type=Path, default=mnf_ingest.DEFAULT_USER_ENV)
        p.add_argument("--ws-snapshot", type=Path, default=DEFAULT_WS_SNAPSHOT)
        p.add_argument("--notify", action="store_true")
        p.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.phase == "pre-open":
        res = run_pre_open_brief(
            args.store, args.day, prior_session=args.prior_session, symbols=args.symbols,
            env_file=args.env_file, notify=args.notify, dry_run=args.dry_run,
        )
    elif args.phase == "intraday":
        res = run_intraday_check(
            args.store, args.day, symbols=args.symbols, ws_snapshot_path=args.ws_snapshot,
        )
    else:
        res = run_post_close_review(
            args.store, args.day, symbols=args.symbols, env_file=args.env_file, notify=args.notify, dry_run=args.dry_run,
        )
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
