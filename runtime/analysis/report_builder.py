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


# ---------------------------------------------------------------------------
# v2.3 Executive Korean HTML Cards (no internal rule IDs on main card)
# ---------------------------------------------------------------------------

import html as _html

_REGIME_KO: dict[str, str] = {
    "EXPANSION": "확장·상승",
    "RECOVERY": "회복 초기",
    "SLOWDOWN": "둔화·주의",
    "CONTRACTION": "수축·방어",
    "STAGFLATION": "고물가 둔화",
    "BULL_TREND": "상승 추세",
    "BEAR_TREND": "하락·방어",
    "RANGE_CHOP": "혼조·박스권",
    "PULLBACK": "조정·주의",
    "CRASH": "급락·차단",
    "UNKNOWN": "데이터 확인 중",
}

_MTF_KO: dict[str, str] = {
    "ALIGNED_UP": "주봉 상승 정렬",
    "MTF_CONFLICT_WAIT": "주봉 역행 · 대기",
    "UNCONFIRMED": "주봉 미확정",
    "UNKNOWN": "주봉 확인 중",
}

_TECH_KO: dict[str, str] = {
    "T32+weekly_mtf": "전고점 재돌파 + 주봉 상승 정렬",
    "T32": "전고점 재돌파",
    "T18": "돌파 후 되돌림 지지",
    "T24": "직전 고점 리테스트",
    "T12": "박스권 돌파",
    "T14": "20일선 첫 눌림",
    "T15": "장대양봉 이후 눌림",
    "T17": "신고가 추세 지속",
}

_VETO_KO: dict[str, str] = {
    "high_debt_ratio": "부채비율 과다",
    "negative_ocf": "영업현금흐름 적자",
    "audit_warning": "감사·관리종목 위험",
    "dilution_overhang": "전환사채 희석 우려",
    "fakeout_multi_signal_block": "가짜돌파 징후 다수",
}


def _esc(val: Any) -> str:
    return _html.escape(str(val or ""), quote=True)


def _fmt_krw_plain(val: Any) -> str:
    if val is None or val == "":
        return "미확인"
    try:
        return f"{int(round(float(str(val).replace(',', '')))):,}원"
    except (ValueError, TypeError):
        return "미확인"


def _fmt_man(val: int) -> str:
    if val >= 10_000 and val % 10_000 == 0:
        return f"{val // 10_000:,}만 원"
    return f"{val:,}원"


def _fmt_man_short(val: int) -> str:
    if abs(val) >= 10_000:
        man = val / 10_000.0
        if abs(man - round(man)) < 0.05:
            return f"{int(round(man)):,}만"
        return f"{man:,.1f}만"
    return f"{val:,}원"


def _fmt_index_level(val: Any) -> str:
    try:
        return f"{float(str(val).replace(',', '')):,.1f}"
    except (ValueError, TypeError):
        return str(val or "미확인")


def _fmt_signed_pct(val: Any) -> str:
    try:
        return f"{float(str(val).replace('%', '').replace(',', '')):+.2f}%"
    except (ValueError, TypeError):
        return str(val or "")


def _label(sym: str, names: dict[str, str] | None) -> str:
    code = str(sym)
    if names and names.get(code) and names[code] != code:
        return f"{names[code]}({code})"
    return code


def _short_name(sym: str, names: dict[str, str] | None) -> str:
    code = str(sym)
    if names and names.get(code) and names[code] != code:
        return names[code]
    return code


def _regime_label_ko(market_envelope: dict[str, Any] | None) -> str:
    if not isinstance(market_envelope, dict):
        return "시장 국면 확인 중"
    ev = market_envelope.get("evidence") or {}
    tact = str(ev.get("tactical_regime") or "UNKNOWN")
    macro = str(ev.get("macro_cycle_state") or "UNKNOWN")
    t_ko = _REGIME_KO.get(tact, "혼조·주의")
    m_ko = _REGIME_KO.get(macro, "")
    if m_ko and m_ko != "데이터 확인 중" and m_ko != t_ko:
        return f"{t_ko} ({m_ko})"
    return t_ko


def _calc_shares(
    capital_krw: int,
    risk_r: float,
    entry_krw: int,
    stop_krw: int,
    *,
    base_1r_pct: float = 0.015,
    max_position_pct: float = 0.25,
) -> tuple[int, int, int]:
    """Return `(shares, max_loss_krw, total_cost_krw)` per canonical `docs/02` rules.

    Canonical Playbook: 1R = 1.5% of equity (`0.5R = 0.75%`), single-symbol cap = 25%.
    """
    if capital_krw <= 0 or entry_krw <= 0:
        return 0, 0, 0
    risk_budget = int(capital_krw * float(base_1r_pct) * float(risk_r))
    per_share_risk = max(1, int(entry_krw) - int(stop_krw))
    shares_by_risk = risk_budget // per_share_risk
    shares_by_pos_cap = int(capital_krw * float(max_position_pct)) // int(entry_krw)
    shares_by_cash = int(capital_krw) // int(entry_krw)
    qty = max(0, min(shares_by_risk, shares_by_pos_cap, shares_by_cash))
    return qty, qty * per_share_risk, qty * int(entry_krw)


def build_executive_pre_open_card(
    report: dict[str, Any],
    *,
    scan_result: dict[str, Any] | None = None,
    market_envelope: dict[str, Any] | None = None,
    research_capital_krw: int = 10_000_000,
    symbol_names: dict[str, str] | None = None,
    detail_action_id: str = "",
) -> dict[str, Any]:
    """Build mobile-ready Korean HTML pre-open card (zero raw rule IDs on main card)."""
    day = str(report.get("day") or "")
    obs = str(report.get("observed_at") or "")
    hhmm = obs[11:16] if len(obs) >= 16 else "08:30"
    scan = scan_result or {}
    promoted = list(scan.get("promoted") or [])
    holdings = list(scan.get("holdings") or [])
    refs = list(scan.get("reference_only") or []) if not promoted else []
    names = dict(symbol_names or {})
    for row in (*holdings, *promoted, *refs):
        if row.get("symbol") and row.get("name"):
            names[row["symbol"]] = row["name"]

    acct = report.get("account") or {}
    cash_raw = acct.get("cash_krw")
    try:
        real_cash = int(float(str(cash_raw).replace(",", ""))) if cash_raw not in (None, "") else 0
    except (ValueError, TypeError):
        real_cash = 0

    if promoted:
        icon, banner = "🟢", f"승격 후보 {len(promoted)}건"
    else:
        icon, banner = "🟡", "현금 관망 권장"

    lines = [
        f"<b>{icon} {hhmm} 장전 브리핑 · {_esc(banner)}</b>",
        "",
        "<b>📊 시장</b>",
    ]
    indices = report.get("indices") or {}
    idx_parts = []
    for mkt in ("KOSPI", "KOSDAQ"):
        info = indices.get(mkt) or {}
        if info.get("status") == "ok":
            idx_parts.append(f"{mkt} {_fmt_index_level(info.get('index_level'))} ({_fmt_signed_pct(info.get('change_pct'))})")
    if idx_parts:
        lines.append(" · ".join(_esc(p) for p in idx_parts))
    lines.append(f"국면: <b>{_esc(_regime_label_ko(market_envelope))}</b>")
    lines.append("")

    # Holdings
    lines.append("<b>💼 계좌</b>")
    if holdings:
        for row in holdings[:5]:
            lvl = row.get("structural_levels") or {}
            lines.append(
                f"• <b>{_esc(_label(row['symbol'], names))}</b> · {_fmt_krw_plain(row.get('close_krw'))} "
                f"({row.get('change_pct', 0):+.1f}%)\n"
                f"  └ 보호선 <code>{_fmt_krw_plain(lvl.get('protect_stop_krw'))}</code>"
            )
    else:
        lines.append(f"보유 없음 · 실계좌 <code>{_fmt_krw_plain(real_cash)}</code>")

    risk_budget_half = int(research_capital_krw * 0.015 * 0.5)

    # Promoted candidates OR zero-day reference leaders
    if promoted:
        lines.extend([
            "",
            f"<b>🎯 승격 후보</b> <i>(전고점 재돌파 · 주봉 상승 · 0.5R={_fmt_man_short(risk_budget_half)})</i>",
        ])
        for idx, row in enumerate(promoted[:5], 1):
            lvl = row.get("structural_levels") or {}
            entry_cap = int(lvl.get("entry_cap_krw") or row.get("close_krw") or 0)
            stop_px = int(lvl.get("protect_stop_krw") or 0)
            target_px = int(lvl.get("target_1_krw") or 0)
            qty_res, loss_res, cost_res = _calc_shares(research_capital_krw, 0.5, entry_cap, stop_px)
            wt_res = int(round((cost_res / research_capital_krw) * 100.0)) if research_capital_krw > 0 else 0
            qty_real, _, _ = _calc_shares(real_cash, 0.5, entry_cap, stop_px) if real_cash > 0 else (0, 0, 0)
            real_str = f"실계좌 {qty_real}주" if qty_real > 0 else "실계좌 부족"
            sname = _short_name(row["symbol"], names)
            lines.append(
                f"\n<b>{idx}. {_esc(sname)}</b> <code>{row['symbol']}</code> · <b>{_fmt_krw_plain(row.get('close_krw'))}</b> ({row.get('change_pct', 0):+.1f}%)\n"
                f"└ 손절 <code>{stop_px:,}</code> ({lvl.get('stop_pct', 0):+.1f}%) · 목표 <code>{target_px:,}</code> ({lvl.get('target_pct', 0):+.0f}%)\n"
                f"└ 연구 <b>{qty_res}주</b> ({_fmt_man_short(cost_res)} · {wt_res}%) · {real_str}"
            )
    elif refs:
        lines.extend(["", "<b>👀 시장 감각 참고</b> <i>(관찰 전용 · 미승격)</i>"])
        for idx, row in enumerate(refs[:3], 1):
            mtf_ko = _MTF_KO.get(row.get("mtf_status", ""), "확인 중")
            sec = row.get("sector_name") or "주도"
            sname = _short_name(row["symbol"], names)
            lines.append(
                f"\n<b>{idx}. {_esc(sname)}</b> <code>{row['symbol']}</code> · {_fmt_krw_plain(row.get('close_krw'))} ({row.get('change_pct', 0):+.1f}%)\n"
                f"└ {_esc(sec)} · {_esc(mtf_ko)}"
            )

    lines.extend(["", f"<blockquote>🔒 무주문 연구 모드 · 연구자본 {_fmt_man_short(research_capital_krw)} · {_esc(day)} {hhmm} KST</blockquote>"])
    html_text = "\n".join(lines)

    # Inline buttons: plan-draft ONLY for promoted candidates (never for reference_only!)
    buttons: list[list[dict[str, str]]] = []
    for row in promoted[:3]:
        sym = row["symbol"]
        sname = _short_name(sym, names)
        buttons.append([
            {"text": f"📊 {sname} 차트", "callback_data": f"invos:chart:{sym}"},
            {"text": f"📝 {sname} 계획 초안", "callback_data": f"invos:draft:{sym}"},
        ])
    if not promoted:
        ref_btns = [
            {"text": f"📊 {_short_name(r['symbol'], names)} 차트", "callback_data": f"invos:chart:{r['symbol']}"}
            for r in refs[:2]
        ]
        if ref_btns:
            buttons.append(ref_btns)
    if detail_action_id:
        buttons.append([{"text": "🔍 상세 근거 (규칙·수치)", "callback_data": f"invos:detail:{detail_action_id}"}])

    # Detailed text (structured Korean + exact sizing math + rule IDs for LLM grounding/fallback)
    detail_lines = [
        f"<b>🔍 상세 근거 · 장전 브리핑 ({_esc(day)})</b>",
        f"스캔 대상: 유동성 상위 {scan.get('scanned_count', 0)}종목 · 승격 {len(promoted)}건 · 참고 {len(refs)}건",
        f"사이징 기준: 정본 1R=1.5% (0.5R={_fmt_man(int(research_capital_krw * 0.015 * 0.5))}) · 단일종목 상한 25%({_fmt_man(int(research_capital_krw * 0.25))})",
    ]
    if isinstance(market_envelope, dict):
        ev = market_envelope.get("evidence") or {}
        detail_lines.append(
            f"시장 국면: {_esc(_regime_label_ko(market_envelope))} "
            f"(<code>{_esc(ev.get('macro_cycle_state', 'UNKNOWN'))}</code> × <code>{_esc(ev.get('tactical_regime', 'UNKNOWN'))}</code>, "
            f"판정=<code>{_esc(market_envelope.get('verdict'))}</code>)"
        )
        rules = market_envelope.get("rule_ids") or []
        if rules:
            detail_lines.append(f"규칙 ID: <code>{_esc(', '.join(str(r) for r in rules[:12]))}</code>")
        missing = market_envelope.get("missing_fields") or []
        if missing:
            detail_lines.append(f"결측 항목: <code>{_esc(', '.join(str(m) for m in missing[:8]))}</code>")
    for row in (*promoted, *refs):
        lvl = row.get("structural_levels") or {}
        entry_cap = int(lvl.get("entry_cap_krw") or row.get("close_krw") or 0)
        stop_px = int(lvl.get("protect_stop_krw") or 0)
        per_sh_risk = max(1, entry_cap - stop_px)
        q_r, l_r, c_r = _calc_shares(research_capital_krw, 0.5, entry_cap, stop_px)
        t_ev = (row.get("technical") or {}).get("evidence") or {}
        detail_lines.append(
            f"• {_esc(_label(row['symbol'], names))}: 현재가 {_fmt_krw_plain(row.get('close_krw'))}, "
            f"진입상한 {_fmt_krw_plain(entry_cap)}, 손절 {_fmt_krw_plain(stop_px)}({lvl.get('stop_pct', 0):+.1f}%), "
            f"주당위험 {_fmt_krw_plain(per_sh_risk)} → {q_r}주 (매수금 {_fmt_krw_plain(c_r)}, 최대손실 {_fmt_krw_plain(l_r)}) | "
            f"신호=<code>{_esc(row.get('routing_promoted_ids') or t_ev.get('canonical_matched_ids') or [])}</code> "
            f"MTF=<code>{_esc(row.get('mtf_status'))}</code>"
        )
    detail_lines.append("<i>주문 권한 없음 (order_authorized: false)</i>")

    # Structured Markdown source (tables + sections) for [🔍 상세 근거] .md report attachment
    md_lines = [
        f"# Investment OS · 장전 브리핑 상세 근거 ({day})",
        "",
        f"- **기준 시각:** `{day} {hhmm} KST`",
        f"- **스캔 범위:** 유동성 상위 `{scan.get('scanned_count', 0)}`종목 → 승격 `{len(promoted)}`건 / 참고 `{len(refs)}`건",
        f"- **사이징 기준:** 정본 `1R = 1.5%` (`0.5R = {_fmt_krw_plain(risk_budget_half)}`) · 단일종목 상한 `25%` (`{_fmt_krw_plain(int(research_capital_krw * 0.25))}`)",
        f"- **시장 국면:** {_regime_label_ko(market_envelope)}",
    ]
    if isinstance(market_envelope, dict):
        ev = market_envelope.get("evidence") or {}
        md_lines.append(
            f"- **내부 레짐 코드:** `{ev.get('macro_cycle_state', 'UNKNOWN')}` × `{ev.get('tactical_regime', 'UNKNOWN')}` (`{market_envelope.get('verdict')}`)"
        )
        if market_envelope.get("rule_ids"):
            md_lines.append(f"- **규칙 ID:** `{', '.join(str(r) for r in market_envelope['rule_ids'][:15])}`")
        if market_envelope.get("missing_fields"):
            md_lines.append(f"- **결측 항목:** `{', '.join(str(m) for m in market_envelope['missing_fields'][:10])}`")
    if promoted or refs:
        md_lines.extend([
            "",
            "## 종목별 정량 근거표",
            "",
            "| 구분 | 종목(코드) | 현재가 | 진입상한 | 손절가 | 목표가 | 주당위험 | 연구수량 | 매수금(비중) | 실계좌 |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for row in (*promoted, *refs):
            lvl = row.get("structural_levels") or {}
            ec = int(lvl.get("entry_cap_krw") or row.get("close_krw") or 0)
            sp = int(lvl.get("protect_stop_krw") or 0)
            tp = int(lvl.get("target_1_krw") or 0)
            psr = max(1, ec - sp)
            qr, _lr, cr = _calc_shares(research_capital_krw, 0.5, ec, sp)
            wr = (cr / research_capital_krw * 100.0) if research_capital_krw > 0 else 0.0
            q_real, _, _ = _calc_shares(real_cash, 0.5, ec, sp) if real_cash > 0 else (0, 0, 0)
            tier_ko = "승격" if row in promoted else "참고"
            md_lines.append(
                f"| {tier_ko} | {_label(row['symbol'], names)} | {_fmt_krw_plain(row.get('close_krw'))} | "
                f"{_fmt_krw_plain(ec)} | {_fmt_krw_plain(sp)} ({lvl.get('stop_pct', 0):+.1f}%) | "
                f"{_fmt_krw_plain(tp)} ({lvl.get('target_pct', 0):+.1f}%) | {_fmt_krw_plain(psr)} | "
                f"**{qr}주** | {_fmt_krw_plain(cr)} ({wr:.1f}%) | {f'{q_real}주' if q_real else '부족'} |"
            )
    md_lines.extend(["", "> **안내:** 연구·관찰용 자료이며 주문 권한 없음 (`order_authorized: false`)."])

    return {
        "html_text": html_text,
        "detail_text": "\n".join(detail_lines),
        "detail_markdown": "\n".join(md_lines) + "\n",
        "inline_buttons": buttons,
        "top_chart_symbols": list(scan.get("top_chart_symbols") or []),
        "order_authorized": False,
    }


def build_executive_post_close_card(
    report: dict[str, Any],
    *,
    market_envelope: dict[str, Any] | None = None,
    symbol_names: dict[str, str] | None = None,
    review_action_id: str = "",
    detail_action_id: str = "",
    has_anomaly: bool = False,
    backlog_id: str = "",
) -> dict[str, Any]:
    """Build dual-blind Korean HTML post-close card (PnL strictly hidden until confirmed)."""
    day = str(report.get("day") or "")
    obs = str(report.get("observed_at") or "")
    hhmm = obs[11:16] if len(obs) >= 16 else "15:45"
    indices = report.get("indices") or {}
    acct = report.get("account") or {}
    fills = report.get("daily_fills") or {}
    names = dict(symbol_names or {})

    # Blind stage: NO PnL / return % / unrealized profit shown!
    lines = [
        f"<b>📓 {hhmm} 장후 과정 복기 초안 · {_esc(day)}</b>",
        "<i>※ 이중가림 모드: 손익·수익률은 과정 확정 직후 공개됩니다.</i>",
        "",
    ]
    if acct.get("status") == "ok":
        lines.append(f"• 보유 종목 수: {acct.get('holding_count', 0)}종목 (보호 조건 점검 대기)")
    else:
        lines.append("• 보유 현황: 계좌 조회 대기")
    if fills.get("status") == "ok":
        lines.append(f"• 당일 주문 {fills.get('tot_ord_qty', 0)}주 · 체결 {fills.get('tot_ccld_qty', 0)}주 ({fills.get('row_count', 0)}건)")
    else:
        lines.append("• 당일 체결: 체결 건수 확인 대기")
    lines.append(f"• 시장 국면: {_esc(_regime_label_ko(market_envelope))}")
    lines.extend([
        "",
        "<b>오늘 과정 초안:</b> 사전 계획 기준 준수 여부만 먼저 확정해 주세요.",
        f"🔒 <i>무주문 연구 모드 · {_esc(day)} {hhmm} KST</i>",
    ])
    html_text = "\n".join(lines)

    # Reveal card (sent immediately after user clicks followed/deviation)
    rev_lines = [f"<b>🔓 장후 성과 공개 · {_esc(day)}</b>"]
    idx_parts = []
    for mkt in ("KOSPI", "KOSDAQ"):
        info = indices.get(mkt) or {}
        if info.get("status") == "ok":
            idx_parts.append(f"{mkt} {info.get('index_level')} ({info.get('change_pct')}%)")
    if idx_parts:
        rev_lines.append("마감 지수: " + _esc(" · ".join(idx_parts)))
    if acct.get("status") == "ok":
        rev_lines.append(
            f"실계좌 평가합계: {_fmt_krw_plain(acct.get('total_eval_krw'))} · 예수금 {_fmt_krw_plain(acct.get('cash_krw'))}"
        )
        for h in (acct.get("holdings") or [])[:5]:
            sym = str(h.get("symbol") or "")
            lbl = _label(sym, names) if sym else str(h.get("name") or "")
            rev_lines.append(f"• {_esc(lbl)}: {h.get('qty')}주 · 평가손익 {h.get('eval_pnl_pct')}%")
    rev_lines.append("<i>복기 저장 완료 · 주문 권한 없음</i>")
    outcome_reveal_html = "\n".join(rev_lines)

    buttons: list[list[dict[str, str]]] = []
    if review_action_id:
        buttons.append([
            {"text": "✅ 계획 준수 · 성과 공개", "callback_data": f"invos:review_ok:{review_action_id}:followed"},
        ])
        buttons.append([
            {"text": "⚠️ 일부 이탈 · 성과 공개", "callback_data": f"invos:review_ok:{review_action_id}:deviation"},
            {"text": "✏️ 한 줄 수정", "callback_data": f"invos:edit:{review_action_id}"},
        ])
    if has_anomaly and backlog_id:
        buttons.append([
            {"text": "🛠 agy 백로그 수락", "callback_data": f"invos:backlog_ok:{backlog_id}"},
            {"text": "🗑 보류", "callback_data": f"invos:backlog_rej:{backlog_id}"},
        ])
    if detail_action_id:
        buttons.append([{"text": "🔍 상세 근거 (규칙·수치)", "callback_data": f"invos:detail:{detail_action_id}"}])

    detail_lines = [
        f"<b>🔍 상세 근거 · 장후 복기 ({_esc(day)})</b>",
        f"지수 상태: <code>{_esc({k: v.get('status') for k, v in indices.items()})}</code>",
    ]
    if isinstance(market_envelope, dict):
        detail_lines.append(f"규칙 ID: <code>{_esc(', '.join(str(r) for r in (market_envelope.get('rule_ids') or [])[:12]))}</code>")
    detail_lines.append("<i>주문 권한 없음 (order_authorized: false)</i>")

    return {
        "html_text": html_text,
        "outcome_reveal_html": outcome_reveal_html,
        "detail_text": "\n".join(detail_lines),
        "inline_buttons": buttons,
        "order_authorized": False,
    }


def build_executive_intraday_alert_card(
    alert_event: dict[str, Any],
    *,
    symbol_names: dict[str, str] | None = None,
    action_id: str = "",
    detail_action_id: str = "",
) -> dict[str, Any]:
    """Build mobile intraday exception card with urgency-aware silent push and action buttons."""
    kind = str(alert_event.get("kind") or "info")
    sym = str(alert_event.get("symbol") or "")
    lbl = _label(sym, symbol_names) if sym else "시장 전체"
    severity = str(alert_event.get("severity") or ("urgent" if kind in {"holding_stop", "entry_trigger", "ws_stale"} else "info"))
    disable_notification = severity != "urgent"
    msg = str(alert_event.get("message") or "장중 상태 변동 감지")

    icons = {
        "holding_stop": "🔴 보유 보호 경보",
        "entry_trigger": "🎯 진입 조건 충족",
        "vi_alert": "🟡 VI 변동성 알림",
        "ws_stale": "🚨 실시간 시세 지연",
    }
    title = icons.get(kind, "🟡 장중 참고 변화")
    lines = [
        f"<b>{title} · {_esc(lbl)}</b>",
        _esc(msg),
    ]
    if alert_event.get("price_krw") is not None:
        lines.append(f"현재가: {_fmt_krw_plain(alert_event.get('price_krw'))}")
    lines.append("<i>무주문 연구 모드 · 최종 판단은 CIO</i>")

    buttons: list[list[dict[str, str]]] = []
    if kind == "entry_trigger" and action_id:
        buttons.append([
            {"text": "✅ 계획 확인", "callback_data": f"invos:alert_ack:{action_id}"},
            {"text": "⏸ 오늘 보류", "callback_data": f"invos:alert_mute:{action_id}"},
        ])
    elif kind == "holding_stop" and action_id:
        buttons.append([
            {"text": "🛡 보호 유지", "callback_data": f"invos:hold_keep:{action_id}"},
            {"text": "✂️ 축소/청산 검토", "callback_data": f"invos:hold_trim:{action_id}"},
        ])
    row2: list[dict[str, str]] = []
    if sym:
        row2.append({"text": "📊 차트", "callback_data": f"invos:chart:{sym}"})
    if detail_action_id:
        row2.append({"text": "🔍 상세 근거", "callback_data": f"invos:detail:{detail_action_id}"})
    if row2:
        buttons.append(row2)

    detail_text = (
        f"<b>🔍 장중 경보 상세</b>\n"
        f"유형: <code>{_esc(kind)}</code> · 심각도: <code>{_esc(severity)}</code>\n"
        f"종목: <code>{_esc(sym or 'MARKET')}</code>\n"
        f"세부: {_esc(alert_event.get('detail') or msg)}\n"
        "<i>주문 권한 없음 (order_authorized: false)</i>"
    )
    return {
        "html_text": "\n".join(lines),
        "detail_text": detail_text,
        "inline_buttons": buttons,
        "disable_notification": disable_notification,
        "order_authorized": False,
    }


def build_plan_draft_card(
    draft_data: dict[str, Any],
    *,
    action_id: str = "",
) -> dict[str, Any]:
    """Build single-tier (default 0.5R) plan draft card showing research capital + real cash."""
    sym = str(draft_data.get("symbol") or "")
    name = str(draft_data.get("name") or sym)
    risk_r = float(draft_data.get("risk_r") or 0.5)
    res_cap = int(draft_data.get("research_capital_krw") or 10_000_000)
    real_cash = int(draft_data.get("real_cash_krw") or 0)
    entry_cap = int(draft_data.get("entry_cap_krw") or 0)
    stop_px = int(draft_data.get("protect_stop_krw") or 0)
    target_px = int(draft_data.get("target_1_krw") or 0)
    res_qty = int(draft_data.get("research_qty") or 0)
    res_loss = int(draft_data.get("research_max_loss_krw") or 0)
    res_cost = int(draft_data.get("research_total_cost_krw") or (res_qty * entry_cap))
    res_weight = float(draft_data.get("research_weight_pct") or ((res_cost / res_cap * 100.0) if res_cap > 0 else 0.0))
    risk_budget = int(draft_data.get("risk_budget_krw") or int(res_cap * 0.015 * risk_r))
    per_share_risk = int(draft_data.get("risk_per_share_krw") or max(1, entry_cap - stop_px))
    real_qty = int(draft_data.get("real_qty") or 0)
    expires = str(draft_data.get("expires_at") or "다음 거래일 마감")

    real_str = f"{real_qty}주" if real_qty > 0 else "매수 불가 (자본 부족)"
    lines = [
        f"<b>📝 진입계획 초안 ({risk_r:.2g}R) · {_esc(name)}({sym})</b>",
        f"• 진입 상한: {_fmt_krw_plain(entry_cap)}",
        f"• 구조 손절: {_fmt_krw_plain(stop_px)}",
        f"• 1차 목표: {_fmt_krw_plain(target_px)}",
        f"• 유효 기한: {_esc(expires)}",
        "",
        f"<b>수량 산정 (정본 1R=1.5% · 단일종목 상한 25%)</b>",
        f"• 허용손실 {_fmt_krw_plain(risk_budget)} ({risk_r:.2g}R) ÷ 주당위험 {_fmt_krw_plain(per_share_risk)}",
        f"• 연구자본 {_fmt_man(res_cap)}: <b>{res_qty}주</b> (매수금 {_fmt_man(res_cost)} · 비중 {res_weight:.1f}%, 최대손실 {_fmt_krw_plain(res_loss)})",
        f"• Gate D 실계좌 {_fmt_man(real_cash)}: {real_str}",
        "",
        "🔒 <i>계획 동결은 연구 원장 기록일 뿐 주문 승인이 아닙니다.</i>",
    ]
    buttons: list[list[dict[str, str]]] = []
    if action_id:
        buttons.append([
            {"text": "✅ 계획 동결", "callback_data": f"invos:freeze_ok:{action_id}"},
            {"text": "✏️ 조건 수정", "callback_data": f"invos:edit:{action_id}"},
            {"text": "❌ 취소", "callback_data": f"invos:cancel:{action_id}"},
        ])
    return {
        "html_text": "\n".join(lines),
        "detail_text": (
            f"<b>🔍 계획 초안 상세</b>\n"
            f"종목: <code>{_esc(sym)}</code> · 리스크: <code>{risk_r}R</code>\n"
            f"연구자본: <code>{res_cap}</code> · 실계좌: <code>{real_cash}</code>\n"
            "<i>주문 권한 없음 (order_authorized: false)</i>"
        ),
        "inline_buttons": buttons,
        "order_authorized": False,
    }
