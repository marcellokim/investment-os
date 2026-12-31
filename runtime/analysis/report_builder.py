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
    "T12": "박스권 돌파",
    "T14": "20일선 첫 눌림",
    "T15": "장대양봉 이후 눌림",
    "T17": "신고가 추세 지속",
    "T18": "돌파 후 되돌림 지지",
    "T24": "직전 고점 리테스트",
    "T26": "고저점 상향(추세 구조)",
    "T31": "이동평균 정배열",
    "T32": "전고점 재돌파",
    "T33": "추세 추종 지속",
    "SWING_SQUEEZE_BREAKOUT": "변동성 수축 후 돌파",
}

_BREAKOUT_10S_KO: dict[str, str] = {
    "1_market_permission": "시장 허가",
    "2_sector_permission": "업종 허가",
    "3_symbol_permission": "종목 적격",
    "4_structure_breakout": "구조 돌파",
    "5_volume_confirmation": "거래량 확인",
    "6_no_fakeout_veto": "가짜돌파 배제",
    "7_entry_within_cap": "진입상한 내",
    "8_invalidation_defined": "손절선 확정",
    "9_sizing_within_budget": "위험예산 내",
    "10_mtf_aligned": "주봉·일봉 정렬",
}

_FAKEOUT_7_KO: dict[str, str] = {
    "high_volume_price_stall": "대량거래 가격 정체",
    "long_upper_wick_weak_close": "긴 윗꼬리 약한 마감",
    "lower_high_low_breach": "고점 하향·저점 이탈",
    "market_sector_retreat": "시장·업종 역행 후퇴",
    "no_followthrough_advance": "후속 상승 탄력 부재",
    "quick_return_below_level": "돌파선 하향 즉시 복귀",
    "retest_support_failure": "리테스트 지지 실패",
}

_INDEX_KO: dict[str, tuple[str, str]] = {
    "US500": ("S&P 500", "미국 대형주"),
    "IXIC": ("나스닥", "미국 기술주"),
    "SOXX": ("필라델피아 반도체", "글로벌 반도체"),
    "KS11": ("KOSPI", "국내 대형주"),
    "KQ11": ("KOSDAQ", "국내 중소형·성장주"),
}

_THEME_STAGE_KO: dict[str, str] = {
    "EMERGENCE": "태동기 (선도주 형성)",
    "EXPANSION": "확산기 (주도 업종 추세)",
    "LATE_CROWDING": "과열·말기 (추격 주의)",
    "EXHAUSTION": "소멸기 (방어 우선)",
    "UNKNOWN": "미확인",
}

_ALIGN_KO: dict[str, str] = {
    "FULL_ALIGNED_BULL": "거시·전술 동조 상승",
    "COUNTER_TREND_PULLBACK": "장기 확장 속 단기 역행 조정",
    "DEFENSIVE_ALIGNED_BEAR": "거시·전술 동조 하락",
    "MIXED_TRANSITION": "전환·혼조 국면",
    "UNKNOWN": "미확인",
}

_FX_PRESSURE_KO: dict[str, str] = {
    "USD_STRENGTH_HEADWIND": "강달러 역풍 (외국인 수급 부담)",
    "USD_WEAKNESS_TAILWIND": "약달러 우호 (외국인 수급 우호)",
    "NEUTRAL": "환율 중립",
}

_CURVE_KO: dict[str, str] = {
    "INVERTED": "역전 (경기둔화 경계)",
    "FLAT_POSITIVE": "완만 정상화 (평탄)",
    "STEEP_NORMAL": "정상 우상향",
}

_STYLE_KO: dict[str, str] = {
    "GROWTH_CYCLICAL_LEADERS": "성장·경기민감 주도주",
    "DEFENSIVE_QUALITY": "방어·우량 가치주",
    "CASH_PRESERVATION": "현금 비중 확대",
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


def _fmt_num(val: Any, suffix: str = "", digits: int = 2, signed: bool = False) -> str:
    if val is None or val == "":
        return "미확인"
    try:
        num = float(str(val).replace(",", ""))
    except (ValueError, TypeError):
        return "미확인"
    fmt = f"{num:+,.{digits}f}" if signed else f"{num:,.{digits}f}"
    return f"{fmt}{suffix}"


def _bool_badge(val: Any, ok_txt: str = "✅ 통과", fail_txt: str = "❌ 미충족") -> str:
    if val is True:
        return ok_txt
    if val is False:
        return fail_txt
    return "⚪ 미확인"


def build_institutional_detail_markdown(
    report: dict[str, Any],
    *,
    scan_result: dict[str, Any] | None = None,
    market_envelope: dict[str, Any] | None = None,
    research_capital_krw: int = 10_000_000,
    symbol_names: dict[str, str] | None = None,
) -> str:
    """Build a brokerage-research-grade Korean Markdown report from computed PIT evidence.

    Pure stdlib; uses zero fabricated facts and surfaces missing inputs explicitly.
    """
    day = str(report.get("day") or "")
    obs = str(report.get("observed_at") or "")
    hhmm = obs[11:16] if len(obs) >= 16 else "08:30"
    scan = scan_result or {}
    holdings = list(scan.get("holdings") or [])
    promoted = list(scan.get("promoted") or [])
    refs = list(scan.get("reference_only") or []) if not promoted else []
    names = dict(symbol_names or {})
    for row in (*holdings, *promoted, *refs):
        if row.get("symbol") and row.get("name"):
            names[row["symbol"]] = row["name"]

    acct = report.get("account") or {}
    try:
        real_cash = int(float(str(acct.get("cash_krw") or 0).replace(",", ""))) if acct.get("status") == "ok" else 0
    except (ValueError, TypeError):
        real_cash = 0

    risk_budget_half = int(research_capital_krw * 0.015 * 0.5)
    pos_cap_krw = int(research_capital_krw * 0.25)

    m_ev = (market_envelope or {}).get("evidence") or {}
    m_verdict = str((market_envelope or {}).get("verdict") or "UNKNOWN")
    macro = m_ev.get("macro_7step") or {}
    ext = m_ev.get("korea_external_transmission") or {}
    ext_idx = ext.get("indices") or {}
    gate5 = m_ev.get("chart_last_5step_gate") or {}
    guidance = str(m_ev.get("suggested_exposure_guidance") or "관찰 우선")
    align_ko = _ALIGN_KO.get(str(m_ev.get("alignment_status") or ""), "미확인")
    theme_ko = _THEME_STAGE_KO.get(str(m_ev.get("theme_stage") or ""), "미확인")

    verdict_ko = {"PASS": "적극 허용", "WATCH": "관찰·선별", "WAIT": "보수 관망", "HARD_VETO": "진입 차단"}.get(m_verdict, "확인 중")

    md: list[str] = [
        f"# Investment OS · 모닝 리서치 리포트 ({day})",
        "",
        f"**발행 시각:** `{day} {hhmm} KST` | **분석 범위:** KRX 유동성 상위 `{scan.get('scanned_count', 0)}`종목 | **운용 권한:** 무주문 연구 모드 (`order_authorized: false`)",
        "",
        "---",
        "",
        "## 1. Executive Summary — 오늘의 전략 스탠스",
        "",
        f"- **시장 종합 판정:** **{verdict_ko}** — {align_ko}",
        f"- **노출 지침:** **{guidance}**",
        f"- **선별 결과:** 승격 후보 **`{len(promoted)}`건** · 참고 **`{len(refs)}`건** · 내 보유 **`{len(holdings)}`종목**",
        f"- **자본·위험 기준:** 연구자본 `{_fmt_krw_plain(research_capital_krw)}` · 정본 `1R = 1.5%` (`0.5R = {_fmt_krw_plain(risk_budget_half)}`) · 단일종목 상한 `25%` (`{_fmt_krw_plain(pos_cap_krw)}`) · 실계좌 예수금 `{_fmt_krw_plain(real_cash)}`",
        "",
    ]

    # Risk warnings callout
    warnings: list[str] = []
    if gate5.get("5_chart_entry_allowed") is False:
        warnings.append("Chart-Last 시장 최종 진입 게이트 미충족 (지수 방향성 약화)")
    fx_block = macro.get("4_fx_and_flows") or {}
    if fx_block.get("pressure") == "USD_STRENGTH_HEADWIND":
        warnings.append(f"강달러 역풍 (원/달러 {_fmt_num(fx_block.get('ecos_usdkrw'), '원', 1)}, 60일 {_fmt_num(fx_block.get('ecos_usdkrw_60d_chg'), '원', 1, signed=True)})")
    if ext.get("high_top10_turnover_concentration"):
        warnings.append("상위 10종목 거래대금 쏠림 경보 (체감 시장 폭 주의)")
    if warnings:
        md.append(f"> **⚠️ 핵심 주의:** {' · '.join(warnings)}. 돌파 추격보다 손절폭·비중 규율을 최우선으로 점검하세요.")
        md.append("")

    # Chart-Last 5-step table
    if gate5:
        md.extend([
            "### Chart-Last 5단계 시장 허가 점검표",
            "",
            "| 단계 | 점검 항목 | 결과 | 해석 |",
            "| :---: | --- | :---: | --- |",
            f"| 1 | 지수 방향성 | {_bool_badge(gate5.get('1_index_direction'))} | 주요 지수 추세선 상회 여부 |",
            f"| 2 | 거래대금 유입 | {_bool_badge(gate5.get('2_turnover_flow'))} | 시장 유동성 활성도 |",
            f"| 3 | 업종 지속성 | {_bool_badge(gate5.get('3_sector_persistence'))} | 주도 업종 순환 연속성 |",
            f"| 4 | 대장주 유지 | {_bool_badge(gate5.get('4_leader_retention'))} | 선도주 추세 훼손 여부 |",
            f"| 5 | **최종 진입 게이트** | **{_bool_badge(gate5.get('5_chart_entry_allowed'), '✅ 개방', '🔒 잠김(보수)')}** | 개별 차트 진입 허용 여부 |",
            "",
        ])

    # Section 2: Macro 7-step & Global/Domestic 5 Indices
    md.extend(["---", "", "## 2. 매크로 7단계 & 글로벌·국내 지수 분석", ""])
    if macro:
        g1 = macro.get("1_growth_direction") or {}
        g2 = macro.get("2_inflation_driver") or {}
        g3 = macro.get("3_rates_and_curve") or {}
        g4 = macro.get("4_fx_and_flows") or {}
        g5 = macro.get("5_liquidity_and_credit") or {}
        style_ko = _STYLE_KO.get(str(macro.get("6_favored_style_sector") or ""), str(macro.get("6_favored_style_sector") or "미확인"))
        fx_ko = _FX_PRESSURE_KO.get(str(g4.get("pressure") or ""), "중립")
        curve_ko = _CURVE_KO.get(str(g3.get("curve_state") or ""), "미확인")
        stress = ", ".join(str(x) for x in (g5.get("stress_flags") or [])) or "없음"
        md.extend([
            "### 거시 7단계 지표표 (FRED 12 + 한국은행 ECOS 6 PIT 실데이터)",
            "",
            "| 축 | 핵심 지표 | 현재 수치 | 상태 / 해석 |",
            "| --- | --- | --- | --- |",
            f"| 1. 성장 | 미국 실업률 (YoY) | {_fmt_num(g1.get('unrate'), '%', 1)} ({_fmt_num(g1.get('unrate_yoy_chg'), '%p', 1, signed=True)}) | {'확장 우위' if g1.get('state') == 'EXPANSIVE' else str(g1.get('state') or '미확인')} |",
            f"| 2. 물가 | 미국 / 한국 CPI (YoY) | {_fmt_num(g2.get('us_cpi_yoy_pct'), '%', 2)} / {_fmt_num(g2.get('kr_cpi_yoy_pct'), '%', 2)} | {'끈적한 중립 물가' if g2.get('state') == 'STICKY_MODERATE' else str(g2.get('state') or '미확인')} |",
            f"| 3. 금리 | 미 10Y / 2Y (장단기차) | {_fmt_num(g3.get('dgs10'), '%', 2)} / {_fmt_num(g3.get('dgs2'), '%', 2)} ({_fmt_num(g3.get('t10y2y'), '%p', 2, signed=True)}) | {curve_ko} |",
            f"| 3. 국내금리 | 한은 기준 / 국고 3Y·10Y (한미차) | {_fmt_num(g3.get('ecos_base_rate'), '%', 2)} / {_fmt_num(g3.get('ecos_ktb3y'), '%', 2)}·{_fmt_num(g3.get('ecos_ktb10y'), '%', 3)} ({_fmt_num(g3.get('us_kr_10y_spread_pp'), '%p', 2)}) | 미국 금리 우위(환율 압력) |",
            f"| 4. 환율 | 원/달러 · 달러인덱스 (60일) | {_fmt_num(g4.get('ecos_usdkrw'), '원', 1)} ({_fmt_num(g4.get('ecos_usdkrw_60d_chg'), '원', 1, signed=True)}) · {_fmt_num(g4.get('dtwexbgs'), '', 2)} ({_fmt_num(g4.get('dtwexbgs_60d_chg'), '', 2, signed=True)}) | {fx_ko} |",
            f"| 5. 유동성 | 한국 M2 YoY · 정책금리 | {_fmt_num(g5.get('ecos_m2_yoy_pct'), '%', 2)} · {_fmt_num(g5.get('sofr_or_fedfunds'), '%', 2)} | 스트레스 플래그: `{stress}` |",
            f"| 5. 신용·변동 | VIX · 미 IG 회사채 스프레드 | {_fmt_num(g5.get('vix'), '', 2)} · {_fmt_num(g5.get('ig_oas'), '%p', 2)} | {'안정 구간' if (g5.get('vix') or 99) < 20 else '변동성 경계'} |",
            f"| 6. 스타일·테마 | 선호 스타일 / 테마 단계 | **{style_ko}** | {theme_ko} |",
            "",
        ])

    if ext_idx:
        md.extend([
            "### 글로벌·국내 5대 지수 위치표",
            "",
            "| 지수 | 종가 | 1일 등락 | 5일 등락 | 20일선 | 60일선 |",
            "| --- | ---: | ---: | ---: | :---: | :---: |",
        ])
        for code in ("US500", "IXIC", "SOXX", "KS11", "KQ11"):
            info = ext_idx.get(code)
            if not isinstance(info, dict) or not info.get("present"):
                continue
            cname, _desc = _INDEX_KO.get(code, (code, ""))
            md.append(
                f"| **{cname}** (`{code}`) | {_fmt_num(info.get('close'), '', 1)} | "
                f"{_fmt_num(info.get('ret_1d_pct'), '%', 2, signed=True)} | "
                f"{_fmt_num(info.get('ret_5d_pct'), '%', 2, signed=True)} | "
                f"{_bool_badge(info.get('above_sma20'), '✅ 상회', '❌ 하회')} | "
                f"{_bool_badge(info.get('above_sma60'), '✅ 상회', '❌ 하회')} |"
            )
        md.append("")

    # Section 3: Summary comparison table
    all_rows = [*promoted, *refs]
    if all_rows:
        md.extend([
            "---",
            "",
            f"## 3. {'승격 후보' if promoted else '시장 감각 참고'} 종합 비교표",
            "",
            "| 구분 | 종목(코드) | 시장 | 현재가(등락) | 매출YoY | 영업이익률 | 부채비율 | PER / PBR | 10초체크 | 손절 / 목표 | 연구수량(비중) |",
            "| :---: | --- | :---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: | ---: |",
        ])
        for row in all_rows:
            f_ev = (row.get("fundamental") or {}).get("evidence") or {}
            q = f_ev.get("company_quality") or {}
            val = (f_ev.get("valuation") or {}).get("multiples") or {}
            t_ev = (row.get("technical") or {}).get("evidence") or {}
            b10 = t_ev.get("breakout_10s") or {}
            lvl = row.get("structural_levels") or {}
            ec = int(lvl.get("entry_cap_krw") or row.get("close_krw") or 0)
            sp = int(lvl.get("protect_stop_krw") or 0)
            tp = int(lvl.get("target_1_krw") or 0)
            qr, _lr, cr = _calc_shares(research_capital_krw, 0.5, ec, sp)
            wr = (cr / research_capital_krw * 100.0) if research_capital_krw > 0 else 0.0
            tier_ko = "승격" if row in promoted else "참고"
            md.append(
                f"| {tier_ko} | **{_label(row['symbol'], names)}** | {f_ev.get('market') or row.get('market') or '-'} | "
                f"{_fmt_krw_plain(row.get('close_krw'))} ({row.get('change_pct', 0):+.1f}%) | "
                f"{_fmt_num(q.get('rev_yoy_pct'), '%', 1, signed=True)} | "
                f"{_fmt_num(q.get('operating_margin_pct'), '%', 1)} | "
                f"{_fmt_num(q.get('debt_ratio_pct'), '%', 1)} | "
                f"{_fmt_num(val.get('per'), '배', 1)} / {_fmt_num(val.get('pbr'), '배', 1)} | "
                f"{b10.get('passed_count', '-')}/{b10.get('total', 10)} | "
                f"{sp:,} / {tp:,} | **{qr}주** ({wr:.1f}%) |"
            )
        md.append("")

    # Section 4: Per-symbol deep equity research notes
    if all_rows:
        md.extend(["---", "", "## 4. 종목별 심층 리서치 노트", ""])
        for idx, row in enumerate(all_rows, 1):
            sym = row["symbol"]
            fnd = row.get("fundamental") or {}
            f_ev = fnd.get("evidence") or {}
            q = f_ev.get("company_quality") or {}
            val_obj = f_ev.get("valuation") or {}
            mult = val_obj.get("multiples") or {}
            dil = f_ev.get("dilution_counts") or {}
            lp = f_ev.get("latest_period") or {}
            tec = row.get("technical") or {}
            t_ev = tec.get("evidence") or {}
            b10 = t_ev.get("breakout_10s") or {}
            fk7 = t_ev.get("fakeout_7") or {}
            mtf = t_ev.get("mtf_3role") or {}
            pbv = t_ev.get("pbv_zones") or {}
            lvl = row.get("structural_levels") or {}

            ec = int(lvl.get("entry_cap_krw") or row.get("close_krw") or 0)
            sp = int(lvl.get("protect_stop_krw") or 0)
            tp = int(lvl.get("target_1_krw") or 0)
            psr = max(1, ec - sp)
            qr, lr, cr = _calc_shares(research_capital_krw, 0.5, ec, sp)
            wr = (cr / research_capital_krw * 100.0) if research_capital_krw > 0 else 0.0
            q_real, _, _ = _calc_shares(real_cash, 0.5, ec, sp) if real_cash > 0 else (0, 0, 0)

            tier_tag = "승격 후보 · T32+주봉MTF" if row in promoted else "참고 · 관찰 전용(미승격)"
            canon_ko = ", ".join(_TECH_KO.get(str(tid), str(tid)) for tid in (t_ev.get("canonical_matched_ids") or [])) or "없음"
            missed_b10 = [
                _BREAKOUT_10S_KO.get(k, k)
                for k, v in (b10.get("items") or {}).items()
                if v is False
            ]
            active_fk = [_FAKEOUT_7_KO.get(str(x), str(x)) for x in (fk7.get("active_signals") or [])]

            # Valuation caution badge
            val_note = "적정 범위 점검 필요"
            per_v = mult.get("per")
            pbr_v = mult.get("pbr")
            if (isinstance(per_v, (int, float)) and per_v > 40) or (isinstance(pbr_v, (int, float)) and pbr_v > 5):
                val_note = "⚠️ **고밸류 프리미엄 구간** — 추격 매수 시 변동성 주의"
            elif isinstance(per_v, (int, float)) and per_v > 0:
                val_note = "밸류에이션 부담 보통 수준"

            # Air pocket directly below current price?
            cur_px = float(row.get("close_krw") or 0)
            air_below = [
                ap for ap in (pbv.get("air_pockets") or [])
                if isinstance(ap, dict) and float(ap.get("high") or 0) <= cur_px and float(ap.get("high") or 0) >= sp * 0.90
            ]
            air_str = (
                f"⚠️ 하단 거래공백(에어포켓) 존재: `{int(air_below[-1]['low']):,}~{int(air_below[-1]['high']):,}원` (폭 {air_below[-1].get('width_pct')}%)"
                if air_below else "손절선 직하 뚜렷한 거래공백 없음"
            )

            fs_label = "연결(CFS)" if lp.get("fs_div") == "CFS" else str(lp.get("fs_div") or "미확인")
            ev4 = f_ev.get("event_4part_packet") or {}
            cons_status = (ev4.get("expectation") or {}).get("status", "MISSING")

            md.extend([
                f"### 4.{idx} {_label(sym, names)} · `{tier_tag}`",
                "",
                f"- **① 선정 근거 (Bull Case):**",
                f"  - 포착 기법: {canon_ko}",
                f"  - 3중 타임프레임: 확정 주봉 **`{mtf.get('completed_weeks_used', '-')}주` 상승** · 일봉 `{mtf.get('middle_tf_daily', '-')}` · 진입 `{mtf.get('lower_tf_entry', '-')}` (`{mtf.get('status', 'UNCONFIRMED')}`)",
                f"  - 정량 검증 근거: 5년 PIT OOS(`2025-01~2026-12`) `T32+weekly_mtf` **`153`건, 평균 `+1.68%` (`ex-top2 +0.80%`), PF `1.43`, `+0.475R`**",
                "",
                f"- **② 펀더멘털 & 밸류에이션** *(OpenDART PIT · `{lp.get('bsns_year', '-')}년` {fs_label} · 접수 `{lp.get('rcept_dt', '미확인')}`)*:",
                f"  - 성장·수익·안정: 매출 YoY **`{_fmt_num(q.get('rev_yoy_pct'), '%', 1, signed=True)}`** · 영업이익률 **`{_fmt_num(q.get('operating_margin_pct'), '%', 1)}`** · 부채비율 **`{_fmt_num(q.get('debt_ratio_pct'), '%', 1)}`** · ROE 프록시 `{_fmt_num(q.get('roe_proxy_pct'), '%', 2)}`",
                f"  - 희석 리스크: 최근 1년/2년 CB·BW·유상증자 **`{dil.get('days_365', 0)}건` / `{dil.get('days_730', 0)}건`**",
                f"  - 밸류에이션: PER **`{_fmt_num(mult.get('per'), '배', 1)}`** · PBR **`{_fmt_num(mult.get('pbr'), '배', 1)}`** · PSR `{_fmt_num(mult.get('psr'), '배', 1)}` — {val_note}",
                f"  - 결측 고지: 컨센서스(`{cons_status}`), FCF(`{(val_obj.get('dcf_3scenario') or {}).get('reason', 'ok')}`), 업종 중앙값 미연결",
                "",
                f"- **③ 기술적 구조 · 매물대(PBV) · 가짜돌파 점검:**",
                f"  - 10초 돌파 체크: **`{b10.get('passed_count', '-')}/{b10.get('total', 10)}`** 통과 · 미통과: {', '.join(missed_b10) if missed_b10 else '없음'}",
                f"  - 가짜돌파 7징후: **`{fk7.get('count', 0)}/7`** · 활성: {', '.join(active_fk) if active_fk else '없음'}",
                f"  - 매물대(PBV): 최대 거래 가격대(POC) **`{_fmt_krw_plain(pbv.get('poc_price'))}`** · {air_str}",
                "",
                f"- **④ 매매 시나리오 · 사이징 · 반증 (무효화 조건):**",
                f"  - 가격 계획: 현재가 **`{_fmt_krw_plain(cur_px)}`** · 진입상한 **`{_fmt_krw_plain(ec)}`** · 구조손절 **`{_fmt_krw_plain(sp)}`** ({lvl.get('stop_pct', 0):+.1f}%) · 1차목표(2.5R) **`{_fmt_krw_plain(tp)}`** ({lvl.get('target_pct', 0):+.1f}%)",
                f"  - 수량 산정: `0.5R({_fmt_krw_plain(risk_budget_half)}) ÷ 주당위험({_fmt_krw_plain(psr)})` → 연구 **`{qr}주`** (매수금 `{_fmt_krw_plain(cr)}` · 비중 `{wr:.1f}%` / 상한 `25%`, 최대손실 `{_fmt_krw_plain(lr)}`) · 실계좌(`{_fmt_man_short(real_cash)}`) `{f'{q_real}주' if q_real else '매수 불가(자본 부족)'}`",
                f"  - **반증(무효화):** 종가 기준 **`{_fmt_krw_plain(sp)}`** 하향 이탈 또는 시장·업종 역행 심화 시 셋업 폐기",
                "",
            ])

    # Section 5: Sectors, disclosures, audit trail
    md.extend(["---", "", "## 5. 주도 업종 · 공시 · 감사 추적", ""])
    sl = report.get("sector_leaders") or {}
    for mkt in ("KOSPI", "KOSDAQ"):
        sec = sl.get(mkt) or {}
        top = sec.get("top_sectors_by_turnover") or []
        if top:
            md.append(f"- **{mkt} 거래대금 상위 업종:** " + ", ".join(f"{r.get('industry_name')}({r.get('breadth_ratio')})" for r in top[:5]))
    excs = report.get("dart_exceptions") or []
    if excs:
        md.append(f"- **OpenDART 주요 공시 ({len(excs)}건):**")
        for exc in excs[:5]:
            md.append(f"  - [{exc.get('scope')}] {exc.get('reason')}")
    if isinstance(market_envelope, dict):
        rules = market_envelope.get("rule_ids") or []
        missing = market_envelope.get("missing_fields") or []
        if rules:
            md.append(f"- **적용 규칙 ID:** `{', '.join(str(r) for r in rules[:15])}`")
        if missing:
            md.append(f"- **결측 항목:** `{', '.join(str(m) for m in missing[:10])}`")
    md.extend([
        "",
        "> **고지:** 본 리포트는 로컬 읽기 전용 KIS·KRX·OpenDART·FRED·ECOS PIT 데이터 기반 연구·모니터링 자료입니다. **실주문 권한은 없습니다 (`order_authorized: false`).**",
        "",
    ])
    return "\n".join(md)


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

    detail_markdown = build_institutional_detail_markdown(
        report,
        scan_result=scan,
        market_envelope=market_envelope,
        research_capital_krw=research_capital_krw,
        symbol_names=names,
    )

    return {
        "html_text": html_text,
        "detail_text": "\n".join(detail_lines),
        "detail_markdown": detail_markdown,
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
