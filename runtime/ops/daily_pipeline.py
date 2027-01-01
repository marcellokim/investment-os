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
                "avg_prvs": r.get("avg_prvs"),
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
    executive_mode: bool = False,
    force_holiday: bool = False,
) -> dict:
    """Run one-stop pre-open briefing (ingest + KIS index + Gate D read-only balance + PIT analysis)."""
    from runtime.analysis.daily_scanner import scan_daily_universe
    from runtime.analysis.report_builder import build_daily_reports, build_executive_pre_open_card, format_mtf_korean
    from runtime.ops import chart_renderer, ux_state

    observed = now()
    target_day = session(day_iso or observed[:10])
    if not force_holiday:
        is_open, closed_reason = ux_state.is_krx_open_day(target_day, market_socket=market_socket, caller=socket_caller)
        if not is_open:
            return {
                "phase": "pre_open",
                "day": target_day,
                "status": "market_closed_silent",
                "holiday_silent": True,
                "reason": closed_reason,
                "notify_status": "holiday_silent_skipped",
                "order_authorized": False,
            }
    prior_iso = session(
        prior_session or ux_state.previous_open_day(target_day, pit_db_path=pit_db_path, market_socket=market_socket, caller=socket_caller)
    )
    store_path = Path(store).resolve()
    account = _read_account_balance(exec_socket, caller=socket_caller)
    held_syms = [
        str(h.get("symbol")).strip()
        for h in (account.get("holdings") or [])
        if isinstance(h, dict) and h.get("symbol")
    ]

    scan_result = None
    if symbols is None and include_analysis:
        try:
            from runtime.ops import ml_ranker_bridge
            ml_ranker_bridge.ensure_daily_ml_scores(prior_iso)
        except (OSError, ValueError, RuntimeError):
            pass
        try:
            loss_streak_cnt = ux_state.get_recent_loss_streak(store_path)["consecutive_losses"]
            scan_result = scan_daily_universe(
                prior_iso,
                held_symbols=held_syms,
                pit_db_path=pit_db_path,
                consecutive_losses=loss_streak_cnt,
            )
        except (OSError, ValueError, RuntimeError):
            scan_result = None

    if symbols is not None:
        watch = list(symbols)
    elif scan_result and scan_result.get("status") == "ok":
        watch = list(dict.fromkeys(
            [r["symbol"] for r in (scan_result.get("holdings") or [])]
            + [r["symbol"] for r in (scan_result.get("promoted") or [])]
            + [r["symbol"] for r in (scan_result.get("reference_only") or [])]
        )) or list(DEFAULT_WATCH_SYMBOLS)
    else:
        watch = list(held_syms or DEFAULT_WATCH_SYMBOLS)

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
    market_env = scan_result.get("market_regime") if isinstance(scan_result, dict) else None
    sym_analyses: list[dict] = []
    if include_analysis and not scan_result:
        try:
            market_env, sym_analyses = _collect_pit_analysis(prior_iso, watch, pit_db_path=pit_db_path)
        except (OSError, ValueError, RuntimeError):
            market_env, sym_analyses = None, []
    elif scan_result:
        for row in (*(scan_result.get("holdings") or []), *(scan_result.get("promoted") or []), *(scan_result.get("reference_only") or [])):
            sym_analyses.append({
                "symbol": row["symbol"],
                "hard_veto": bool(row.get("hard_veto")),
                "fundamental": row.get("fundamental"),
                "technical": row.get("technical"),
            })

    emergency_brake = ux_state.evaluate_emergency_brake(store_path)
    forward_test = ux_state.get_forward_test_status(store_path, target_day)
    if scan_result and scan_result.get("promoted"):
        from concurrent.futures import ThreadPoolExecutor
        from runtime.ops import counter_thesis

        prom_batch = scan_result["promoted"][:5]

        def _gen_ct(row_item: dict) -> dict | None:
            try:
                return counter_thesis.generate_counter_thesis(
                    str(row_item["symbol"]),
                    name=str(row_item.get("name") or row_item["symbol"]),
                    day_iso=prior_iso,
                    fundamental=row_item.get("fundamental"),
                    technical=row_item.get("technical"),
                    structural_levels=row_item.get("structural_levels"),
                    investor_flow=row_item.get("investor_flow"),
                    store=store_path,
                )
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=min(5, len(prom_batch))) as pool:
            ct_results = list(pool.map(_gen_ct, prom_batch))
        for row_item, ct_res in zip(prom_batch, ct_results):
            row_item["counter_thesis"] = ct_res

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
        "universe_scan": scan_result,
        "emergency_brake": emergency_brake,
        "forward_test": forward_test,
        "order_authorized": False,
    }
    built = build_daily_reports("pre_open", report, market_envelope=market_env, symbol_analyses=sym_analyses)
    md = built["full_markdown"]
    paths = _persist_daily(store_path, target_day, "pre_open", report, md)
    report["artifact_paths"] = paths

    if executive_mode:
        name_map = ux_state.build_symbol_name_map(watch, db_path=pit_db_path)
        # Register placeholder detail action first to obtain ID (4h TTL covers morning)
        detail_rec = ux_state.register_pending_action(
            store_path, kind="detail_view", payload={"day": target_day, "phase": "pre_open"}, detail_text="", ttl_minutes=240
        )
        exec_card = build_executive_pre_open_card(
            report,
            scan_result=scan_result,
            market_envelope=market_env,
            symbol_names=name_map,
            detail_action_id=detail_rec["action_id"],
        )
        ux_state.update_pending_action(
            store_path,
            detail_rec["action_id"],
            detail_text=exec_card["detail_text"],
            payload={
                "day": target_day,
                "phase": "pre_open",
                "detail_markdown": exec_card.get("detail_markdown", ""),
                "report_filename": f"InvestmentOS_리서치리포트_{target_day}.md",
                "report_title": f"모닝 리서치 핵심 요약 ({target_day})",
            },
        )
        chart_paths: list[Path] = []
        chart_caps: list[str] = []
        for sym in exec_card.get("top_chart_symbols", [])[:3]:
            out_png = store_path / "charts" / target_day / f"{sym}_pre_open.png"
            row = next(
                (r for r in (*((scan_result or {}).get("holdings") or []), *((scan_result or {}).get("promoted") or []), *((scan_result or {}).get("reference_only") or [])) if r["symbol"] == sym),
                None,
            )
            mtf_txt = format_mtf_korean(((row.get("technical") or {}).get("evidence") or {}).get("mtf_3role") or row.get("mtf_status")) if row else "데이터 미수집"
            fnd_txt = "통과" if (row and not row.get("hard_veto")) else "확인"
            c_res = chart_renderer.render_symbol_chart_png(
                sym, out_png, cutoff_day=prior_iso, pit_db_path=pit_db_path,
                levels=(row.get("structural_levels") if row else None),
                badges={"mtf": mtf_txt, "fundamental": fnd_txt},
            )
            if c_res.get("path"):
                chart_paths.append(Path(c_res["path"]))
                chart_caps.append(f"📊 {ux_state.format_symbol_label(sym, names=name_map)} · 60일 캔들")
        report["executive_card"] = {
            "html_text": exec_card["html_text"],
            "inline_buttons": exec_card["inline_buttons"],
            "chart_paths": [str(p) for p in chart_paths],
            "detail_action_id": detail_rec["action_id"],
        }
        if notify and not dry_run:
            push = mnf_notify.send_executive_push(
                store_path,
                key=f"exec:{target_day}:pre_open",
                html_text=exec_card["html_text"],
                reply_markup={"inline_keyboard": exec_card["inline_buttons"]} if exec_card["inline_buttons"] else None,
                photo_paths=chart_paths,
                photo_captions=chart_caps,
                env_path=telegram_env_path,
                opener=telegram_opener,
            )
            report["notify_executive"] = push
            report["notify_status"] = push["summary_status"]
        elif dry_run:
            report["notify_status"] = "dry_run_skipped"
    elif notify and not dry_run:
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
    notify: bool = False,
    telegram_env_path: Path | None = None,
    telegram_opener=None,
    pit_db_path: Path | None = None,
    force_holiday: bool = False,
) -> dict:
    """Run intraday check + 4-exception debounced Telegram alert guard."""
    from runtime.analysis.report_builder import build_executive_intraday_alert_card
    from runtime.ops import chart_renderer, ux_state

    observed = now()
    target_day = session(day_iso or observed[:10])
    if not force_holiday:
        is_open, closed_reason = ux_state.is_krx_open_day(target_day, market_socket=market_socket, caller=socket_caller)
        if not is_open:
            return {
                "phase": "intraday",
                "day": target_day,
                "status": "market_closed_silent",
                "holiday_silent": True,
                "reason": closed_reason,
                "notify_status": "holiday_silent_skipped",
                "alerts_sent": [],
                "order_authorized": False,
            }

    store_path = Path(store).resolve()
    hhmm = datetime.fromisoformat(observed).astimezone(SEOUL).strftime("%H%M")
    yyyymmdd = target_day.replace("-", "")

    frozen_plan = ux_state.load_frozen_plan_record(store_path, target_day)
    active_plans = ux_state.load_active_plans(store_path)
    if isinstance(frozen_plan, dict) and frozen_plan.get("symbol"):
        active_plans.setdefault(str(frozen_plan["symbol"]), frozen_plan)
    rest_today = ux_state.is_rest_day(store_path, target_day)
    if symbols is not None:
        watch = list(symbols)
    else:
        found: list[str] = []
        for s_ap in active_plans.keys():
            if s_ap not in found:
                found.append(s_ap)
        if isinstance(frozen_plan, dict) and frozen_plan.get("symbol"):
            fps = str(frozen_plan["symbol"])
            if fps not in found:
                found.append(fps)
        pre_json = store_path / "daily" / target_day / "pre_open.json"
        if pre_json.is_file():
            try:
                pre_data = read(pre_json)
                for s in (pre_data.get("symbols") or []):
                    if str(s) not in found:
                        found.append(str(s))
            except (OSError, ValueError):
                pass
        watch = found[:12] if found else list(DEFAULT_WATCH_SYMBOLS)

    ws_snap = _read_ws_snapshot(ws_snapshot_path, reference_at=observed)
    quotes = _read_symbol_quotes(market_socket, watch, caller=socket_caller)
    fills = _read_daily_fills(exec_socket, yyyymmdd, yyyymmdd, caller=socket_caller)
    account = _read_account_balance(exec_socket, caller=socket_caller) if notify else {"status": "skipped"}

    # Detect exception classes across ALL active multi-day swing plans & holdings
    quote_map = {q["symbol"]: q for q in quotes if q.get("status") == "ok"}
    held_syms_live = (
        {str(h.get("symbol") or "").strip() for h in (account.get("holdings") or []) if isinstance(h, dict) and str(h.get("symbol") or "").strip()}
        if account.get("status") == "ok"
        else set()
    )
    detected_alerts: list[dict] = []
    # 1. Holding protection, partial TP1 & time stop alerts (ALL held symbols with active plans)
    for sym in sorted(held_syms_live):
        q = quote_map.get(sym)
        if not q or not q.get("price_krw"):
            continue
        px_live = float(q["price_krw"])
        ap = active_plans.get(sym)
        if not isinstance(ap, dict):
            continue
        stop_px = ap.get("protect_stop_krw")
        if stop_px and px_live <= float(stop_px) * 1.015:
            detected_alerts.append({
                "kind": "holding_stop",
                "severity": "urgent",
                "symbol": sym,
                "state_key": "breach" if px_live <= float(stop_px) else "near",
                "price_krw": q["price_krw"],
                "message": f"보호선 {int(stop_px):,}원 대비 {'이탈' if px_live <= float(stop_px) else '1.5% 이내 접근'}",
            })
        tp1_px = ap.get("partial_tp1_krw")
        if tp1_px and px_live >= float(tp1_px):
            detected_alerts.append({
                "kind": "partial_tp1_hit",
                "severity": "urgent",
                "symbol": sym,
                "state_key": f"tp1:{int(tp1_px)}",
                "price_krw": q["price_krw"],
                "message": f"1차 반매도 목표 {int(tp1_px):,}원 도달 · 절반 익절 및 본전 손절 상향 검토",
            })
        ts_bars = ap.get("time_stop_bars")
        plan_day = str(ap.get("day") or "")
        cap_ap = ap.get("entry_cap_krw")
        if ts_bars and plan_day and cap_ap and px_live < float(cap_ap) * 1.005:
            try:
                d0 = date.fromisoformat(plan_day)
                d1 = date.fromisoformat(target_day)
                wkdays = sum(1 for i in range(1, (d1 - d0).days + 1) if (d0 + timedelta(days=i)).weekday() < 5)
                if wkdays >= int(ts_bars):
                    detected_alerts.append({
                        "kind": "time_stop_due",
                        "severity": "info",
                        "symbol": sym,
                        "state_key": f"tstop:{int(ts_bars)}",
                        "price_krw": q["price_krw"],
                        "message": f"시간 손절 기한({int(ts_bars)}거래일) 도래 · 무반응 정리 검토",
                    })
            except ValueError:
                pass

    # 2. Entry trigger / over-gap cancel (M1) — strictly skip already-held symbols & rest days
    if not rest_today:
        for ap_sym, ap in active_plans.items():
            if ap_sym in held_syms_live:
                continue
            q = quote_map.get(ap_sym)
            if not q or not q.get("price_krw"):
                continue
            cap = ap.get("entry_cap_krw")
            stop_px = ap.get("protect_stop_krw")
            gap_cap = ap.get("cancel_above_open_krw")
            px = float(q["price_krw"])
            if gap_cap and px > float(gap_cap) and "0900" <= hhmm <= "0945":
                detected_alerts.append({
                    "kind": "over_gap_cancel",
                    "severity": "urgent",
                    "symbol": ap_sym,
                    "state_key": f"gap_over:{int(gap_cap)}",
                    "price_krw": q["price_krw"],
                    "message": f"아침 갭 상한 {int(gap_cap):,}원 초과 · 추격 매수 취소 권장",
                })
            elif cap and stop_px and float(stop_px) < px <= float(cap):
                detected_alerts.append({
                    "kind": "entry_trigger",
                    "severity": "urgent",
                    "symbol": ap_sym,
                    "state_key": f"in_zone:{int(cap)}",
                    "price_krw": q["price_krw"],
                    "message": f"고정 진입 상한 {int(cap):,}원 이하 진입 구간 진입",
                })
    # 3. VI alerts (info / silent)
    for q in quotes:
        if q.get("vi_active"):
            detected_alerts.append({
                "kind": "vi_alert",
                "severity": "info",
                "symbol": q["symbol"],
                "state_key": "vi_active",
                "price_krw": q.get("price_krw"),
                "message": "정적/동적 변동성완화장치(VI) 발동 감지",
            })
    # 4. WS stale during market hours
    if notify and ws_snap.get("status") == "ok" and ws_snap.get("stale") and "0905" <= hhmm <= "1525":
        detected_alerts.append({
            "kind": "ws_stale",
            "severity": "urgent",
            "symbol": "",
            "state_key": "ws_stale",
            "message": f"실시간 시세 수신 지연 ({(ws_snap.get('age_seconds') or 0) // 60}분 경과)",
        })

    alerts_sent: list[dict] = []
    if notify and detected_alerts:
        from runtime.analysis.microstructure import inspect_ws_triangle_from_snapshot

        name_map = ux_state.build_symbol_name_map(watch, db_path=pit_db_path)
        approved_or_held: list[str] = []
        if account.get("status") == "ok":
            for h in account.get("holdings") or []:
                hs = str(h.get("symbol") or "").strip()
                if hs and hs not in approved_or_held:
                    approved_or_held.append(hs)
        if isinstance(frozen_plan, dict) and frozen_plan.get("symbol"):
            fps = str(frozen_plan["symbol"]).strip()
            if fps and fps not in approved_or_held:
                approved_or_held.append(fps)

        for ev in detected_alerts:
            sym = ev["symbol"]
            if not ux_state.should_emit_intraday_alert(
                store_path,
                day_iso=target_day,
                symbol=sym or "MARKET",
                alert_kind=ev["kind"],
                state_key=ev["state_key"],
                at=observed,
            ):
                continue
            ws_tri = None
            if sym and sym in approved_or_held and ws_snapshot_path is not None and Path(ws_snapshot_path).is_file():
                try:
                    ws_tri = inspect_ws_triangle_from_snapshot(
                        sym,
                        approved_or_held_symbols=approved_or_held,
                        snapshot_path=Path(ws_snapshot_path),
                        data_cutoff=target_day,
                    ).to_dict()
                except (OSError, ValueError, RuntimeError, TypeError):
                    ws_tri = None
            sym_fp = active_plans.get(sym) if sym else None
            action_rec = ux_state.register_pending_action(
                store_path,
                kind="intraday_alert",
                symbol=sym,
                payload={"day": target_day, **ev},
                ttl_minutes=240,
            )
            detail_rec = ux_state.register_pending_action(
                store_path, kind="detail_view", symbol=sym, payload={"day": target_day, **ev}, detail_text="", ttl_minutes=240
            )
            card = build_executive_intraday_alert_card(
                ev,
                symbol_names=name_map,
                action_id=action_rec["action_id"],
                detail_action_id=detail_rec["action_id"],
                frozen_plan=sym_fp,
                ws_triangle=ws_tri,
                quote=quote_map.get(sym),
                ws_snapshot=ws_snap,
            )
            rep_lbl = name_map.get(sym, sym) if sym else "시장 전체"
            ux_state.update_pending_action(
                store_path,
                detail_rec["action_id"],
                detail_text=card["detail_text"],
                payload={
                    "day": target_day,
                    "phase": "intraday",
                    **ev,
                    "detail_markdown": card.get("detail_markdown", ""),
                    "report_filename": f"InvestmentOS_장중경보_{sym or 'MARKET'}_{target_day}_{hhmm}.md",
                    "report_title": f"장중 경보 요약 ({rep_lbl})",
                },
            )
            photos: list[Path] = []
            if sym and ev["severity"] == "urgent":
                p_out = store_path / "charts" / target_day / f"{sym}_alert_{hhmm}.png"
                c_res = chart_renderer.render_symbol_chart_png(
                    sym, p_out, cutoff_day=previous_weekday(target_day), pit_db_path=pit_db_path,
                    quote_override=quote_map.get(sym),
                )
                if c_res.get("path"):
                    photos.append(Path(c_res["path"]))
            push = mnf_notify.send_executive_push(
                store_path,
                key=f"alert:{target_day}:{hhmm}:{sym or 'MARKET'}:{ev['kind']}",
                html_text=card["html_text"],
                reply_markup={"inline_keyboard": card["inline_buttons"]} if card["inline_buttons"] else None,
                photo_paths=photos,
                disable_notification=card["disable_notification"],
                env_path=telegram_env_path,
                opener=telegram_opener,
            )
            if push.get("summary_status") == "sent":
                ux_state.record_intraday_alert_sent(
                    store_path,
                    day_iso=target_day,
                    symbol=sym or "MARKET",
                    alert_kind=ev["kind"],
                    state_key=ev["state_key"],
                    at=observed,
                )
            alerts_sent.append({"event": ev, "push": push})

    report = {
        "phase": "intraday",
        "day": target_day,
        "observed_at": observed,
        "symbols": watch,
        "ws_snapshot": ws_snap,
        "quotes": quotes,
        "daily_fills": fills,
        "vi_alerts": [q["symbol"] for q in quotes if q.get("vi_active")],
        "detected_alerts": detected_alerts,
        "alerts_sent": alerts_sent,
        "rest_day_active": rest_today,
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
    executive_mode: bool = False,
    force_holiday: bool = False,
) -> dict:
    """Run one-stop post-close review draft (indices + Gate D reconciliation + dual-blind HTML or bundle)."""
    from runtime.analysis.report_builder import build_daily_reports, build_executive_post_close_card
    from runtime.ops import chart_renderer, ux_state

    observed = now()
    target_day = session(day_iso or observed[:10])
    if not force_holiday:
        is_open, closed_reason = ux_state.is_krx_open_day(target_day, market_socket=market_socket, caller=socket_caller)
        if not is_open:
            return {
                "phase": "post_close",
                "day": target_day,
                "status": "market_closed_silent",
                "holiday_silent": True,
                "reason": closed_reason,
                "notify_status": "holiday_silent_skipped",
                "order_authorized": False,
            }
    store_path = Path(store).resolve()
    yyyymmdd = target_day.replace("-", "")

    indices = _read_market_indices(market_socket, caller=socket_caller)
    account = _read_account_balance(exec_socket, caller=socket_caller)
    fills = _read_daily_fills(exec_socket, yyyymmdd, yyyymmdd, caller=socket_caller)
    held_syms = [
        str(h.get("symbol")).strip()
        for h in (account.get("holdings") or [])
        if isinstance(h, dict) and h.get("symbol")
    ]
    watch = list(symbols) if symbols is not None else (held_syms or list(DEFAULT_WATCH_SYMBOLS))

    market_env = None
    sym_analyses: list[dict] = []
    if include_analysis:
        try:
            market_env, sym_analyses = _collect_pit_analysis(target_day, watch, pit_db_path=pit_db_path)
        except (OSError, ValueError, RuntimeError):
            market_env, sym_analyses = None, []

    frozen_plan = ux_state.load_frozen_plan_record(store_path, target_day)
    active_plans = ux_state.load_active_plans(store_path)
    reconcile = ux_state.reconcile_post_close_fills(
        store_path,
        day_iso=target_day,
        account=account,
        daily_fills=fills,
        frozen_plan=frozen_plan,
        active_plans=active_plans,
    )
    emergency_brake = ux_state.evaluate_emergency_brake(store_path)
    rest_today = ux_state.is_rest_day(store_path, target_day)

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
        "reconcile_summary": reconcile,
        "emergency_brake": emergency_brake,
        "is_rest_day": rest_today,
        "order_authorized": False,
    }
    built = build_daily_reports("post_close", report, market_envelope=market_env, symbol_analyses=sym_analyses)
    md = built["full_markdown"]
    paths = _persist_daily(store_path, target_day, "post_close", report, md)
    report["artifact_paths"] = paths

    auto_ticket = None
    if auto_backlog_root is not None and all(v.get("status") != "ok" for v in indices.values()):
        auto_ticket = _maybe_spawn_auto_backlog(
            {"kind": "data_missing_repeated", "repeat_count": 3, "day": target_day, "detail": "All index snapshots unavailable in post_close review"},
            backlog_root=auto_backlog_root,
            notify_store=store_path,
            notify=(notify and not dry_run and not executive_mode),
            telegram_env_path=telegram_env_path,
            telegram_opener=telegram_opener,
        )
        if auto_ticket is not None:
            report["auto_backlog_ticket"] = auto_ticket

    if executive_mode:
        name_map = ux_state.build_symbol_name_map(watch, db_path=pit_db_path)
        review_rec = ux_state.register_pending_action(
            store_path,
            kind="post_close_review",
            payload={"day": target_day, "note": "", "adherence": "followed"},
            ttl_minutes=720,
        )
        detail_rec = ux_state.register_pending_action(
            store_path, kind="detail_view", payload={"day": target_day, "phase": "post_close"}, detail_text="", ttl_minutes=720
        )
        exec_card = build_executive_post_close_card(
            report,
            market_envelope=market_env,
            symbol_names=name_map,
            review_action_id=review_rec["action_id"],
            detail_action_id=detail_rec["action_id"],
            has_anomaly=auto_ticket is not None,
            backlog_id=(auto_ticket or {}).get("backlog_id", ""),
        )
        ux_state.update_pending_action(
            store_path,
            review_rec["action_id"],
            payload={
                "day": target_day,
                "note": "",
                "outcome_reveal_html": exec_card["outcome_reveal_html"],
                "outcome_reveal_markdown": exec_card.get("outcome_reveal_markdown", ""),
            },
        )
        ux_state.update_pending_action(
            store_path,
            detail_rec["action_id"],
            detail_text=exec_card["detail_text"],
            payload={
                "day": target_day,
                "phase": "post_close",
                "detail_markdown": exec_card.get("detail_markdown", ""),
                "report_filename": f"InvestmentOS_장후복기_과정_{target_day}.md",
                "report_title": f"장후 과정 복기 요약 ({target_day})",
            },
        )
        chart_paths: list[Path] = []
        chart_caps: list[str] = []
        for sym in held_syms[:3]:
            out_png = store_path / "charts" / target_day / f"{sym}_post_close.png"
            c_res = chart_renderer.render_symbol_chart_png(sym, out_png, cutoff_day=target_day, pit_db_path=pit_db_path)
            if c_res.get("path"):
                chart_paths.append(Path(c_res["path"]))
                chart_caps.append(f"📊 {ux_state.format_symbol_label(sym, names=name_map)} · 마감 차트")
        report["executive_card"] = {
            "html_text": exec_card["html_text"],
            "outcome_reveal_html": exec_card["outcome_reveal_html"],
            "inline_buttons": exec_card["inline_buttons"],
            "review_action_id": review_rec["action_id"],
            "detail_action_id": detail_rec["action_id"],
            "chart_paths": [str(p) for p in chart_paths],
        }
        if notify and not dry_run:
            push = mnf_notify.send_executive_push(
                store_path,
                key=f"exec:{target_day}:post_close",
                html_text=exec_card["html_text"],
                reply_markup={"inline_keyboard": exec_card["inline_buttons"]} if exec_card["inline_buttons"] else None,
                photo_paths=chart_paths,
                photo_captions=chart_caps,
                env_path=telegram_env_path,
                opener=telegram_opener,
            )
            report["notify_executive"] = push
            report["notify_status"] = push["summary_status"]
        elif dry_run:
            report["notify_status"] = "dry_run_skipped"
    elif notify and not dry_run:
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
        p.add_argument("--executive", action="store_true")
        p.add_argument("--force-holiday", action="store_true")
        p.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.phase == "pre-open":
        res = run_pre_open_brief(
            args.store, args.day, prior_session=args.prior_session, symbols=args.symbols,
            env_file=args.env_file, notify=args.notify, dry_run=args.dry_run,
            executive_mode=args.executive, force_holiday=args.force_holiday,
        )
    elif args.phase == "intraday":
        res = run_intraday_check(
            args.store, args.day, symbols=args.symbols, ws_snapshot_path=args.ws_snapshot,
            notify=args.notify, force_holiday=args.force_holiday,
        )
    else:
        res = run_post_close_review(
            args.store, args.day, symbols=args.symbols, env_file=args.env_file,
            notify=args.notify, dry_run=args.dry_run,
            executive_mode=args.executive, force_holiday=args.force_holiday,
        )
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
