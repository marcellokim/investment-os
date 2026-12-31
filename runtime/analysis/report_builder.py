"""Unified 1-page Telegram summary & full Markdown report builder (pure stdlib).

Separates facts, Asia/Seoul observation timestamps, sources, rule IDs,
missing fields (`MISSING`/`UNKNOWN`), counter-evidence/disclaimers, and
explicitly enforces `주문 권한 없음 (order_authorized: false)`.
"""

from __future__ import annotations

from typing import Any

_PHASE_TITLES = {
    "pre_open": "장전 브리핑",
    "intraday": "장중 점검",
    "post_close": "장후 복기 초안",
    "weekly": "주간 복기",
}


def build_daily_reports(
    phase: str,
    report: dict[str, Any],
    *,
    market_envelope: dict[str, Any] | None = None,
    symbol_analyses: list[dict[str, Any]] | None = None,
) -> dict[str, str]:
    """Build concise Telegram summary DM (`<= 1500 chars`), caption, and full `.md` report."""
    title = _PHASE_TITLES.get(phase, phase)
    day = str(report.get("day") or "unknown")
    observed_at = str(report.get("observed_at") or "UNKNOWN")
    indices = report.get("indices") or {}
    acct = report.get("account") or {}
    fills = report.get("daily_fills") or {}
    symbols_eval = list(symbol_analyses or [])

    missing: list[str] = []
    rule_ids: list[str] = []

    # 1. Concise 1-page Telegram DM summary
    sum_lines = [f"[Investment OS · {title} · {day}]", f"관측: {observed_at[:19]} KST"]
    idx_parts = []
    for mkt in ("KOSPI", "KOSDAQ"):
        info = indices.get(mkt) or {}
        if info.get("status") == "ok":
            idx_parts.append(f"{mkt} {info.get('index_level')} ({info.get('change_pct')}%)")
        else:
            missing.append(f"index:{mkt}")
    if idx_parts:
        sum_lines.append("지수: " + " | ".join(idx_parts))

    if isinstance(market_envelope, dict):
        ev = market_envelope.get("evidence") or {}
        sum_lines.append(
            f"레짐: {ev.get('macro_cycle_state', 'UNKNOWN')} × {ev.get('tactical_regime', 'UNKNOWN')} "
            f"({market_envelope.get('verdict', 'UNKNOWN')} / {market_envelope.get('routing_tier', 'REPORT_ONLY')})"
        )
        missing.extend(str(m) for m in (market_envelope.get("missing_fields") or []))
        rule_ids.extend(str(r) for r in (market_envelope.get("rule_ids") or []))

    if acct.get("status") == "ok":
        sum_lines.append(f"계좌: 예수금 {acct.get('cash_krw')}원 · 보유 {acct.get('holding_count')}종목")
    if fills.get("status") == "ok":
        sum_lines.append(f"체결: 주문 {fills.get('tot_ord_qty')} / 체결 {fills.get('tot_ccld_qty')} ({fills.get('row_count')}건)")

    if symbols_eval:
        vetoes = [s["symbol"] for s in symbols_eval if s.get("hard_veto")]
        sum_lines.append(f"분석: {len(symbols_eval)}종목 · Hard Veto {len(vetoes)}건" + (f" ({','.join(vetoes[:5])})" if vetoes else ""))

    if missing:
        sum_lines.append(f"결측: {', '.join(list(dict.fromkeys(missing))[:5])}")
    sum_lines.append("상세 분석은 첨부 .md 리포트 참조 · 주문 권한 없음 (order_authorized: false)")
    summary_text = "\n".join(sum_lines)
    if len(summary_text) > 1500:
        summary_text = summary_text[:1460] + "\n...\n주문 권한 없음"

    # 2. Full Markdown attachment
    md: list[str] = [
        f"# Investment OS · {title} · {day}",
        "",
        "## 1. 사실 · 시각 · 출처",
        f"- 관측 시각 (Asia/Seoul): `{observed_at}`",
        f"- 대상 세션: `{day}`",
    ]
    if report.get("prior_session"):
        md.append(f"- 직전 거래일: `{report['prior_session']}`")
    md.extend([
        "- 출처: 로컬 읽기 전용 KIS 소켓 / KRX·OpenDART·FRED·ECOS PIT SQLite / Gate D 읽기 전용 계좌",
        "- **`주문 권한 없음 (order_authorized: false)`**",
        "",
        "## 2. 지수 현황",
    ])
    for mkt, info in indices.items():
        if info.get("status") == "ok":
            md.append(f"- **{mkt}**: `{info.get('index_level')}` (`{info.get('change_pct')}%`)")
        else:
            md.append(f"- **{mkt}**: 조회 불가 (`{info.get('reason', 'unavailable')}`)")

    if isinstance(market_envelope, dict):
        ev = market_envelope.get("evidence") or {}
        md.extend([
            "",
            "## 3. 시장/거시 2축 레짐 분석",
            f"- 판정: `{market_envelope.get('verdict')}` / 라우팅 권한: `{market_envelope.get('routing_tier')}`",
            f"- 거시 사이클: `{ev.get('macro_cycle_state', 'UNKNOWN')}` · 전술 8분류: `{ev.get('tactical_regime', 'UNKNOWN')}` · 정렬: `{ev.get('alignment_status', 'UNKNOWN')}`",
            f"- 테마 단계: `{ev.get('theme_stage', 'UNKNOWN')}` · Chart-Last 게이트: `{ev.get('chart_entry_gate_open')}`",
            f"- 활성 잠금: `{ev.get('active_locks') or []}`",
            f"- 지침: {ev.get('suggested_exposure_guidance', '관찰')}",
            f"- 규칙 ID: `{', '.join(market_envelope.get('rule_ids') or [])}`",
        ])

    if symbols_eval:
        md.extend(["", "## 4. 종목별 재무 Hard Gate & 33기법 기술 판독"])
        for row in symbols_eval:
            fnd = row.get("fundamental") or {}
            tec = row.get("technical") or {}
            f_veto = fnd.get("hard_veto_reasons") or []
            t_ev = tec.get("evidence") or {}
            md.append(
                f"- **`{row['symbol']}`**: 재무 `{fnd.get('verdict', 'UNKNOWN')}`(`{fnd.get('routing_tier', 'REPORT_ONLY')}`, veto={f_veto}) · "
                f"기술 `{tec.get('verdict', 'UNKNOWN')}`(`{tec.get('routing_tier', 'REPORT_ONLY')}`, canonical={t_ev.get('canonical_matched_ids', [])}, "
                f"MTF={(t_ev.get('mtf_3role') or {}).get('status', 'UNKNOWN')})"
            )
            missing.extend(str(m) for m in (fnd.get("missing_fields") or []))
            missing.extend(str(m) for m in (tec.get("missing_fields") or []))
            rule_ids.extend(str(r) for r in (fnd.get("rule_ids") or []))
            rule_ids.extend(str(r) for r in (tec.get("rule_ids") or []))

    md.extend(["", "## 5. 계좌 · 체결 (Gate D 읽기 전용)"])
    if acct.get("status") == "ok":
        md.append(f"- 예수금: `{acct.get('cash_krw')}`원 · 평가합계: `{acct.get('total_eval_krw')}`원 · 보유 `{acct.get('holding_count')}`종목")
    else:
        md.append(f"- 잔고 조회 불가 (`{acct.get('reason', 'unavailable')}`)")
        missing.append("account_balance")
    if fills.get("status") == "ok":
        md.append(f"- 당일 주문 `{fills.get('tot_ord_qty')}`주 · 체결 `{fills.get('tot_ccld_qty')}`주 · 건수 `{fills.get('row_count')}`건")

    sl = report.get("sector_leaders") or {}
    if sl:
        md.extend(["", f"## 6. 업종·주도주 스캔 (`{sl.get('status', 'unavailable')}`)"])
        for mkt in ("KOSPI", "KOSDAQ"):
            sec = sl.get(mkt) or {}
            if sec.get("status") == "ok":
                top = sec.get("top_sectors_by_turnover") or []
                if top:
                    md.append(
                        f"- **{mkt}**: "
                        + ", ".join(f"{r['industry_name']}({r['breadth_ratio']})" for r in top[:5])
                    )

    excs = report.get("dart_exceptions") or []
    if excs:
        md.extend(["", f"## 7. OpenDART 공시 ({len(excs)}건)"])
        for exc in excs[:10]:
            md.append(f"- [{exc.get('scope')}] {exc.get('reason')}")

    dedup_missing = list(dict.fromkeys(missing))
    dedup_rules = list(dict.fromkeys(rule_ids))
    md.extend([
        "",
        "## 8. 결측(`MISSING`/`UNKNOWN`) · 반증 · 유의사항",
        f"- 결측 항목: `{dedup_missing or '없음'}`",
        f"- 참조 규칙 ID: `{dedup_rules or '없음'}`",
        "- 반증 유의: 정량 임계값은 5년 PIT OOS 승격 전까지 `REPORT_ONLY`로 유지한다. 과거 데이터·모의 시뮬레이션은 미래 수익이나 주문 승인을 보장하지 않는다.",
        "- **`주문 권한 없음 (order_authorized: false)`**",
    ])
    full_markdown = "\n".join(md) + "\n"
    caption = f"Investment OS {title} ({day}) 풀 리포트 · 주문 권한 없음"
    return {
        "summary_text": summary_text,
        "full_markdown": full_markdown,
        "caption": caption,
    }
