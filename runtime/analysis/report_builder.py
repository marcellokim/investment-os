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
    "UNKNOWN": "데이터 미수집",
}

_MTF_KO: dict[str, str] = {
    "ALIGNED_UP": "주봉·일봉 상승 정렬",
    "ALIGNED_DOWN": "주봉·일봉 하락 정렬 (관망)",
    "ALIGNED": "주봉·일봉 정렬",
    "MTF_CONFLICT_WAIT": "주봉·일봉 역행 (대기)",
    "UNCONFIRMED": "주봉 표본 부족",
    "UNKNOWN": "주봉 데이터 미수집",
}

from runtime.analysis.params import load_calibrated_registry
from runtime.analysis.technical import COMPLEMENT_SWING_CATALOG, TECHNIQUE_CATALOG

_TECH_KO: dict[str, str] = {
    **{k: str(v["name"]) for k, v in {**TECHNIQUE_CATALOG, **COMPLEMENT_SWING_CATALOG}.items()},
    "T32+weekly_mtf": "추세의 확인된 고저점(HH/HL) + 주봉 상승 정렬",
    "T32+weekly_mtf+ks11_sma60": "추세의 확인된 고저점(HH/HL) + 주봉 상승 · KOSPI60 방어",
    "SWING_IB2_PIVOT+weekly_mtf+ks11_sma60": "확장봉·IB2 HH/HL 확인 + 주봉 상승 · KOSPI60 방어",
    "SWING_TREND_REVERSAL+mtf+ks11+ml_veto_bot25": "추세 전환 초입 + 주봉 상승 · ML폭락차단",
}


def _format_strategy_ko(strategy_id: str) -> str:
    sid = str(strategy_id or "").strip()
    if not sid:
        return "미지정"
    if sid in _TECH_KO:
        return _TECH_KO[sid]
    parts = sid.split("+")
    base = _TECH_KO.get(parts[0], parts[0])
    tags: list[str] = []
    for p in parts[1:]:
        if p in ("weekly_mtf", "mtf"):
            tags.append("주봉 상승")
        elif p == "ks11_sma60":
            tags.append("KOSPI60 방어")
        elif p == "ks11_regime" or p == "ks11":
            tags.append("KOSPI 국면 방어")
        elif p.startswith("ml_veto"):
            tags.append("ML폭락차단")
        elif p.startswith("t35"):
            tags.append("과열차단")
        else:
            tags.append(p)
    return f"{base} + {' · '.join(tags)}" if tags else base


_STRATEGY_RATIONALE_KO: dict[str, dict[str, str]] = {
    "SWING_IB2_PIVOT": {
        "why": "큰 변동 뒤 에너지가 압축된 종목의 첫 방향 전환을 잡아 손절 폭 대비 수익이 큼",
        "weak_in": "지수 60일선 아래 하락장 · 거래대금 마른 횡보장",
    },
    "SWING_TREND_REVERSAL": {
        "why": "하락이 멈추고 고저점을 올리는 초입에 진입해 반등 파동을 길게 먹음",
        "weak_in": "데드캣 바운스 반복되는 약세장 · 단기 변동성 급등 구간",
    },
    "T34": {
        "why": "52주 신고가 부근은 위 매물 부담이 적어 상승 관성이 이어지기 쉬움",
        "weak_in": "주도 테마가 하루 만에 식는 순환매 과열장 · 급락 전환장",
    },
    "SWING_EARNINGS_PULLBACK": {
        "why": "실적 확인 후 첫 차익 매물만 소화하고 재상승하는 추세 지속 패턴",
        "weak_in": "실적 기대 선반영 뒤 재료 소멸 · 시장 전체 급락일",
    },
}


def _format_strategy_rationale_ko(strategy_id: str) -> str:
    base = str(strategy_id or "").split("+", 1)[0].strip()
    info = _STRATEGY_RATIONALE_KO.get(base)
    if not info:
        return ""
    return f"원리: {info['why']} / 약한 장: {info['weak_in']}"


def _format_oos_evidence_line(strategy_id: str, registry: dict[str, Any] | None = None) -> str:
    reg = registry if isinstance(registry, dict) else load_calibrated_registry()
    feats = reg.get("features") if isinstance(reg.get("features"), dict) else {}
    pols = reg.get("strategy_policies") if isinstance(reg.get("strategy_policies"), dict) else {}
    sid = str(strategy_id or "").strip()
    pol = pols.get(sid) if isinstance(pols.get(sid), dict) else {}
    reg_key = str(pol.get("registry_feature_key") or "")
    entry = feats.get(reg_key) if reg_key else None
    if not isinstance(entry, dict):
        for cand in (f"v26_10y.{sid}", f"v25_10y.{sid}", f"technical.{sid}"):
            if isinstance(feats.get(cand), dict):
                entry = feats[cand]
                reg_key = cand
                break
    if isinstance(entry, dict):
        oos = entry.get("oos_23_26") or entry.get("oos") or {}
        g9 = entry.get("g06_9y") or {}
        if oos and oos.get("trades"):
            pos_y = entry.get("positive_years")
            g9_part = (
                f", 9y CAGR **`{float(g9.get('cagr_pct', 0)):+.2f}%` / MDD `{float(g9.get('max_drawdown_pct', 0)):.2f}%`**"
                if g9.get("cagr_pct") is not None
                else ""
            )
            pos_part = f" · 양수연도 `{pos_y}`" if pos_y else ""
            return (
                f"10년 PIT OOS `{sid}` **`{int(oos.get('trades', 0)):,}`건, 평균 `{float(oos.get('avg_return_pct', 0)):+.2f}%` "
                f"(`ex-top2 {float(oos.get('ex_top2_return_pct', 0)):+.2f}%`), PF `{float(oos.get('profit_factor', 0)):.2f}`, "
                f"`{float(oos.get('expectancy_r', 0)):+.3f}R`**{g9_part}{pos_part}"
            )
    return f"전략 ID `{sid or '미지정'}` (레지스트리 통계 미연결)"


def _strategy_tier_label(row: dict[str, Any] | None, *, is_promoted: bool = False) -> str:
    if not is_promoted:
        return "참고 · 관찰 전용(미승격)"
    if isinstance(row, dict):
        sid = str(row.get("primary_strategy_id") or ((row.get("routing_promoted_ids") or [""])[0]))
        cap_r = row.get("routing_risk_cap_r")
        tier_ko = "탐색 0.25R" if (cap_r is not None and float(cap_r) <= 0.25) else "주력 1.0R"
        return f"승격 후보 · {_format_strategy_ko(sid)} ({tier_ko})"
    return "승격 후보"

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
    "10_mtf_aligned": "주봉·일봉 상승 정렬",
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

_TRIANGLE_KO: dict[str, str] = {
    "TRIANGLE_ALIGNED": "3-스크린 상승 정렬",
    "TRIANGLE_MISMATCH_WAIT": "3-스크린 불일치 · 대기",
    "TRIANGLE_PARTIAL": "부분 정렬 · 관찰",
    "HARD_BLOCKED": "실시간 차단(호가스프레드/정지)",
    "NO_LIVE_WS_DATA": "실시간 체결·호가 미수신",
}

_OPENING_KO: dict[str, str] = {
    "SETTLED_HOLD": "장초반 안착",
    "FAKE_GAP_FADE": "허수 갭 후 밀림(주의)",
    "OPENING_VOLATILE": "장초반 급등락",
    "DEVELOPING": "방향성 형성 중",
    "UNKNOWN": "미확인",
}

_SEV_KO: dict[int, str] = {
    4: "🔴 생존위반(4)",
    3: "🟠 규율위반(3)",
    2: "🟡 개선권고(2)",
    1: "⚪ 관찰(1)",
}

_BACKLOG_SEV_KO: dict[str, str] = {
    "critical": "🔴 긴급",
    "high": "🟠 높음",
    "medium": "🟡 보통",
    "low": "⚪ 낮음",
}

_BACKLOG_STATUS_KO: dict[str, str] = {
    "proposed": "제안",
    "accepted": "수락",
    "implemented": "구현완료",
    "rejected": "보류",
}

_TAPE_BIAS_KO: dict[str, str] = {
    "BULLISH": "매수 우위",
    "BEARISH": "매도 우위",
    "ABSORPTION": "매물 흡수(정체 주의)",
    "NEUTRAL": "중립",
    "UNKNOWN": "미확인",
}

_OB_BIAS_KO: dict[str, str] = {
    "BULLISH": "매수잔량 우위",
    "BEARISH": "매도잔량 우위",
    "SPOOF_TAINTED": "허수벽 감지(주의)",
    "NEUTRAL": "중립",
    "UNKNOWN": "미확인",
}

_ERROR_LABEL_KO: dict[str, str] = {
    "M": "시장·업종",
    "S": "종목 선정",
    "P": "진입 위치",
    "E": "진입 규율",
    "R": "비중·위험",
    "L": "손절·재진입",
    "H": "보유 관리",
    "T": "익절·보호",
    "O": "운용 과정",
}


def _fmt_eok(val: int | float | None) -> str:
    if val is None:
        return "-"
    eok = float(val) / 100_000_000.0
    if abs(eok) >= 100:
        return f"{eok:+,.0f}억"
    return f"{eok:+,.1f}억"


def _fmt_ml_badge(ml_rank: dict[str, Any] | None, *, veto_enabled: bool = True) -> str:
    if not isinstance(ml_rank, dict) or ml_rank.get("percentile") is None:
        return ""
    pct = float(ml_rank["percentile"])
    top_pct = max(1, int(round(100.0 - pct)))
    if ml_rank.get("overheated_warn") or pct <= 25.0:
        if veto_enabled:
            return f"⚠️ ML 하위 25% 폭락주의 ({max(1, int(round(pct)))}%)"
        return f"⚠️ ML 하위 25% 참고(비차단 · {max(1, int(round(pct)))}%)"
    return f"ML 상위 {top_pct}%"


def _fmt_flow_summary(inv_flow: dict[str, Any] | None) -> str:
    if not isinstance(inv_flow, dict) or not inv_flow.get("days"):
        return ""
    return f"외인 {_fmt_eok(inv_flow.get('foreign_5d_krw'))} · 기관 {_fmt_eok(inv_flow.get('inst_5d_krw'))}"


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


_TF_DIR_KO: dict[str, str] = {
    "UP": "상승",
    "DOWN": "하락",
    "SIDEWAYS": "횡보",
    "CONVERGING": "수렴",
    "UNKNOWN": "미산출",
}


def format_mtf_korean(mtf_or_status: dict[str, Any] | str | None) -> str:
    """Format 3-role MTF state accurately in Korean without misleading '확인 중' fallbacks."""
    if isinstance(mtf_or_status, dict):
        status = str(mtf_or_status.get("status") or "UNKNOWN")
        higher = str(mtf_or_status.get("higher_tf_weekly") or "UNKNOWN")
        middle = str(mtf_or_status.get("middle_tf_daily") or "UNKNOWN")
        if status == "UNCONFIRMED" or higher == "UNKNOWN":
            return "주봉 표본 부족 (<5주)"
        if status == "MTF_CONFLICT_WAIT":
            return "주봉·일봉 역행 (대기)"
        if higher == "UP":
            return "주봉·일봉 상승 정렬" if middle == "UP" else "주봉 상승 · 일봉 조정/횡보"
        if higher == "DOWN":
            return "주봉·일봉 하락 정렬 (관망)"
        if higher == "SIDEWAYS":
            return "주봉 횡보 · 방향성 대기"
        return _MTF_KO.get(status, "주봉 데이터 미수집")
    if isinstance(mtf_or_status, str):
        return _MTF_KO.get(mtf_or_status, "주봉 데이터 미수집")
    return "주봉 데이터 미수집"


def _regime_label_ko(market_envelope: dict[str, Any] | None) -> str:
    if not isinstance(market_envelope, dict):
        return "시장 국면 미수집"
    ev = market_envelope.get("evidence") or {}
    tact = str(ev.get("tactical_regime") or "UNKNOWN")
    macro = str(ev.get("macro_cycle_state") or "UNKNOWN")
    t_ko = _REGIME_KO.get(tact, "혼조·주의")
    m_ko = _REGIME_KO.get(macro, "")
    if m_ko and m_ko != "데이터 미수집" and m_ko != t_ko:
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

    risk_budget_half = int(real_cash * 0.015 * 0.5)
    pos_cap_krw = int(real_cash * 0.25)

    m_ev = (market_envelope or {}).get("evidence") or {}
    m_verdict = str((market_envelope or {}).get("verdict") or "UNKNOWN")
    macro = m_ev.get("macro_7step") or {}
    ext = m_ev.get("korea_external_transmission") or {}
    ext_idx = ext.get("indices") or {}
    gate5 = m_ev.get("chart_last_5step_gate") or {}
    guidance = str(m_ev.get("suggested_exposure_guidance") or "관찰 우선")
    align_ko = _ALIGN_KO.get(str(m_ev.get("alignment_status") or ""), "미확인")
    theme_ko = _THEME_STAGE_KO.get(str(m_ev.get("theme_stage") or ""), "미확인")

    verdict_ko = {"PASS": "적극 허용", "WATCH": "관찰·선별", "WAIT": "보수 관망", "HARD_VETO": "진입 차단"}.get(m_verdict, "판정 불가(데이터 부족)")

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
        f"- **자본·위험 기준:** 실계좌 예수금 `{_fmt_krw_plain(real_cash)}` · 정본 `1R = 1.5%` (`0.5R = {_fmt_krw_plain(risk_budget_half)}`) · 단일종목 상한 `25%` (`{_fmt_krw_plain(pos_cap_krw)}`)",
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
            "| 구분 | 종목(코드) | 시장 | 현재가(등락) | 매출YoY | 영업이익률 | 부채비율 | PER / PBR | 10초체크 | 손절 / 목표 | 실계좌 수량(비중) |",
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
            qr, _lr, cr = _calc_shares(real_cash, 0.5, ec, sp) if real_cash > 0 else (0, 0, 0)
            wr = (cr / real_cash * 100.0) if real_cash > 0 else 0.0
            qty_cell = f"**{qr}주** ({wr:.1f}%)" if qr > 0 else "0주 (예수금 부족)"
            tier_ko = "승격" if row in promoted else "참고"
            md.append(
                f"| {tier_ko} | **{_label(row['symbol'], names)}** | {f_ev.get('market') or row.get('market') or '-'} | "
                f"{_fmt_krw_plain(row.get('close_krw'))} ({row.get('change_pct', 0):+.1f}%) | "
                f"{_fmt_num(q.get('rev_yoy_pct'), '%', 1, signed=True)} | "
                f"{_fmt_num(q.get('operating_margin_pct'), '%', 1)} | "
                f"{_fmt_num(q.get('debt_ratio_pct'), '%', 1)} | "
                f"{_fmt_num(val.get('per'), '배', 1)} / {_fmt_num(val.get('pbr'), '배', 1)} | "
                f"{b10.get('passed_count', '-')}/{b10.get('total', 10)} | "
                f"{sp:,} / {tp:,} | {qty_cell} |"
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
            q_real, l_real, c_real = _calc_shares(real_cash, 0.5, ec, sp) if real_cash > 0 else (0, 0, 0)
            w_real = (c_real / real_cash * 100.0) if real_cash > 0 else 0.0

            primary_sid = str(row.get("primary_strategy_id") or ((row.get("routing_promoted_ids") or [""])[0]))
            tier_tag = _strategy_tier_label(row, is_promoted=(row in promoted))
            canon_ko = ", ".join(_TECH_KO.get(str(tid), str(tid)) for tid in (t_ev.get("canonical_matched_ids") or [])) or "없음"
            oos_line = _format_oos_evidence_line(primary_sid) if (row in promoted and primary_sid) else "관찰 전용 (미승격)"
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
                f"  - 3중 타임프레임: **{format_mtf_korean(mtf)}** (확정 주봉 `{mtf.get('completed_weeks_used', '-')}주` {_TF_DIR_KO.get(str(mtf.get('higher_tf_weekly') or 'UNKNOWN'), '미산출')} · 일봉 {_TF_DIR_KO.get(str(mtf.get('middle_tf_daily') or 'UNKNOWN'), '미산출')} · 진입 {_TF_DIR_KO.get(str(mtf.get('lower_tf_entry') or 'UNKNOWN'), '미산출')}, `{mtf.get('status', 'UNCONFIRMED')}`)",
                f"  - 정량 검증 근거: {oos_line}",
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
                f"  - 수량 산정: `0.5R({_fmt_krw_plain(risk_budget_half)}) ÷ 주당위험({_fmt_krw_plain(psr)})` → 실계좌(`{_fmt_man_short(real_cash)}`) "
                + (f"**`{q_real}주`** (매수금 `{_fmt_krw_plain(c_real)}` · 비중 `{w_real:.1f}%` / 상한 `25%`, 최대손실 `{_fmt_krw_plain(l_real)}`)" if q_real else "매수 불가(예수금 부족)"),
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

    scan_banner = str(scan.get("market_banner") or "").strip()
    if promoted:
        icon, banner = "🟢", f"승격 후보 {len(promoted)}건"
    elif "하락장 방어" in scan_banner or ((scan.get("ks11_bear_gate") or {}).get("active")):
        icon, banner = "🛡️", "하락장 방어 (KOSPI < 60일선) · 신규 진입 보류"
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
    if (scan.get("ks11_bear_gate") or {}).get("active") and promoted:
        lines.append("<blockquote>🛡️ 하락장 방어 작동 (KOSPI &lt; 60일선) · 방어 통과 전략만 선별 표시</blockquote>")
    emergency_brake = report.get("emergency_brake") if isinstance(report.get("emergency_brake"), dict) else {}
    forward_test = report.get("forward_test") if isinstance(report.get("forward_test"), dict) else {}
    brake_mult = float(emergency_brake.get("sizing_multiplier", 1.0) or 1.0)
    if emergency_brake.get("level") in {"caution", "emergency"} and emergency_brake.get("banner_ko"):
        lines.append(f"<blockquote>{_esc(emergency_brake['banner_ko'])}</blockquote>")
    mgmt_ctx = scan.get("management_context") if isinstance(scan.get("management_context"), dict) else {}
    m1_cfg = mgmt_ctx.get("entry_gap_filter") if isinstance(mgmt_ctx.get("entry_gap_filter"), dict) else {}
    if m1_cfg.get("enabled") and m1_cfg.get("max_gap_up_pct") is not None:
        lines.append(f"매수 규칙: <i>아침 시초가 +{float(m1_cfg['max_gap_up_pct']):.1f}% 초과 갭상승 시 취소</i>")
    gear_obj = mgmt_ctx.get("market_gear") if isinstance(mgmt_ctx.get("market_gear"), dict) else {}
    ls_obj = mgmt_ctx.get("loss_streak") if isinstance(mgmt_ctx.get("loss_streak"), dict) else {}
    if gear_obj.get("m5_enabled") and gear_obj.get("label_ko"):
        lines.append(f"비중 조절: {_esc(gear_obj['label_ko'])}")
    if ls_obj.get("active") and ls_obj.get("label_ko"):
        lines.append(f"연패 보호: {_esc(ls_obj['label_ko'])}")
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

    risk_budget_half = int(real_cash * 0.015 * 0.5)

    # Promoted candidates OR zero-day reference leaders
    if promoted:
        reg_cache = load_calibrated_registry()
        pol_map = reg_cache.get("strategy_policies") if isinstance(reg_cache.get("strategy_policies"), dict) else {}
        lines.extend([
            "",
            f"<b>🎯 승격 후보</b> <i>(전략별 Veto·쿼터 적용 · 기본 0.5R={_fmt_man_short(risk_budget_half)})</i>",
        ])
        for idx, row in enumerate(promoted[:5], 1):
            lvl = row.get("structural_levels") or {}
            entry_cap = int(lvl.get("entry_cap_krw") or row.get("close_krw") or 0)
            stop_px = int(lvl.get("protect_stop_krw") or 0)
            target_px = int(lvl.get("target_1_krw") or 0)
            cap_r_raw = row.get("routing_risk_cap_r")
            base_use_r = 0.25 if (cap_r_raw is not None and float(cap_r_raw) <= 0.25) else 0.5
            use_r = round(max(0.125, base_use_r * brake_mult), 3) if brake_mult < 1.0 else base_use_r
            qty_real, _, cost_real = _calc_shares(real_cash, use_r, entry_cap, stop_px) if real_cash > 0 else (0, 0, 0)
            wt_real = int(round((cost_real / real_cash) * 100.0)) if real_cash > 0 else 0
            if qty_real > 0:
                real_line = f"실계좌 <b>{qty_real}주</b> ({_fmt_man_short(cost_real)} · {wt_real}% · {use_r:g}R)"
            elif real_cash > 0 and entry_cap > 0 and entry_cap <= real_cash:
                wt1 = (entry_cap / real_cash) * 100.0
                r1_loss = max(1, entry_cap - stop_px) if stop_px > 0 else 0
                real_line = f"실계좌 <b>0주</b> (안전 한도 초과 · 참고: 1주={wt1:.1f}%, 손절 시 -{r1_loss:,}원)"
            else:
                real_line = "실계좌 <b>0주</b> (1주 가격 &gt; 예수금)"
            sname = _short_name(row["symbol"], names)
            p_sid = str(row.get("primary_strategy_id") or ((row.get("routing_promoted_ids") or [""])[0]))
            p_cfg = pol_map.get(p_sid) if isinstance(pol_map.get(p_sid), dict) else {}
            ml_veto_on = bool(((p_cfg.get("ml_veto") or {}).get("enabled", False))) if p_cfg else ("ml_veto" in p_sid)
            strat_ko = _format_strategy_ko(p_sid) if p_sid else "승격 후보"
            extras = [x for x in (_fmt_ml_badge(row.get("ml_rank"), veto_enabled=ml_veto_on), _fmt_flow_summary(row.get("investor_flow"))) if x]
            extra_line = f"\n└ {_esc(' · '.join(extras))}" if extras else ""
            gap_note = f" · 갭상한 <code>{int(lvl['cancel_above_open_krw']):,}</code>" if lvl.get("cancel_above_open_krw") else ""
            tp1_note = f"\n└ 반매도 <code>{int(lvl['partial_tp1_krw']):,}</code> (절반 익절)" if lvl.get("partial_tp1_krw") else ""
            ts_note = f" · {int(lvl['time_stop_bars'])}일 무반응 정리" if lvl.get("time_stop_bars") else ""
            ct_obj = row.get("counter_thesis") if isinstance(row.get("counter_thesis"), dict) else {}
            ct_bullets = [str(x).strip() for x in (ct_obj.get("bullets") or []) if str(x).strip()][:2]
            ct_line = "".join(f"\n└ ⚠️ {_esc(b)}" for b in ct_bullets)
            lines.append(
                f"\n<b>{idx}. {_esc(sname)}</b> <code>{row['symbol']}</code> · <b>{_fmt_krw_plain(row.get('close_krw'))}</b> ({row.get('change_pct', 0):+.1f}%)\n"
                f"└ <i>{_esc(strat_ko)}</i>\n"
                f"└ 손절 <code>{stop_px:,}</code> ({lvl.get('stop_pct', 0):+.1f}%) · 목표 <code>{target_px:,}</code> ({lvl.get('target_pct', 0):+.0f}%){gap_note}{tp1_note}{ts_note}\n"
                f"└ {real_line}{extra_line}{ct_line}"
            )
    elif refs:
        lines.extend(["", "<b>👀 시장 감각 참고</b> <i>(관찰 전용 · 미승격)</i>"])
        for idx, row in enumerate(refs[:3], 1):
            mtf_ko = format_mtf_korean(((row.get("technical") or {}).get("evidence") or {}).get("mtf_3role") or row.get("mtf_status"))
            sec = row.get("sector_name") or "주도"
            sname = _short_name(row["symbol"], names)
            extras = [x for x in (_fmt_ml_badge(row.get("ml_rank")), _fmt_flow_summary(row.get("investor_flow"))) if x]
            extra_line = f"\n└ {_esc(' · '.join(extras))}" if extras else ""
            lines.append(
                f"\n<b>{idx}. {_esc(sname)}</b> <code>{row['symbol']}</code> · {_fmt_krw_plain(row.get('close_krw'))} ({row.get('change_pct', 0):+.1f}%)\n"
                f"└ {_esc(sec)} · {_esc(mtf_ko)}{extra_line}"
            )

    ml_vetoed_rows = list(scan.get("ml_vetoed") or [])
    veto_cnt = int(scan.get("ml_vetoed_count") or len(ml_vetoed_rows))
    if veto_cnt > 0:
        by_strat: dict[str, int] = {}
        for vr in ml_vetoed_rows:
            s_key = str(vr.get("strategy_id") or "기타")
            by_strat[s_key] = by_strat.get(s_key, 0) + 1
        if by_strat:
            breakdown = ", ".join(f"{k.split('+', 1)[0]} {v}건" for k, v in sorted(by_strat.items()))
            lines.append(f"<i>🛡 전략별 ML Veto(하위 25%): {_esc(breakdown)} 제외</i>")
        else:
            lines.append(f"<i>🛡 전략별 ML Veto(하위 25%): {veto_cnt}종목 자동 제외</i>")
    oh_cnt = int(scan.get("overheat_vetoed_count") or 0)
    if oh_cnt > 0:
        lines.append(f"<i>🔥 전략별 T35 과열 Veto: {oh_cnt}건 자동 제외</i>")
    ft_suffix = f" · {forward_test['label_ko']}" if forward_test.get("label_ko") else ""
    lines.extend(["", f"<blockquote>🔒 무주문 연구 모드 · 실계좌 {_fmt_man_short(real_cash)} · {_esc(day)} {hhmm} KST{_esc(ft_suffix)}</blockquote>"])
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
    if day:
        buttons.append([{"text": "😴 오늘 휴식 (진입 알림 끄기)", "callback_data": f"invos:rest_day:{day}"}])

    # Detailed text (structured Korean + exact sizing math + rule IDs for LLM grounding/fallback)
    detail_lines = [
        f"<b>🔍 상세 근거 · 장전 브리핑 ({_esc(day)})</b>",
        f"스캔 대상: 유동성 상위 {scan.get('scanned_count', 0)}종목 · 승격 {len(promoted)}건 · 참고 {len(refs)}건",
        f"사이징 기준: 정본 1R=1.5% (0.5R={_fmt_man(int(real_cash * 0.015 * 0.5))}) · 단일종목 상한 25%({_fmt_man(int(real_cash * 0.25))})",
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
        q_r, l_r, c_r = _calc_shares(real_cash, 0.5, entry_cap, stop_px) if real_cash > 0 else (0, 0, 0)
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


def build_symbol_research_markdown(
    symbol: str,
    *,
    name: str = "",
    cutoff_day: str = "",
    price_krw: float | int = 0,
    change_pct: float = 0.0,
    quote_source: str = "pit_close",
    fundamental: dict[str, Any] | None = None,
    technical: dict[str, Any] | None = None,
    structural_levels: dict[str, Any] | None = None,
    real_cash_krw: int = 0,
    risk_r: float = 0.5,
    sector_name: str = "",
    market: str = "",
    is_promoted: bool = False,
    veto_reasons_korean: list[str] | None = None,
) -> str:
    """Build an institutional single-stock equity research Markdown report (pure stdlib)."""
    sym = str(symbol).strip()
    sname = name.strip() if name else sym
    lbl = f"{sname}({sym})" if sname != sym else sym
    fnd = fundamental if isinstance(fundamental, dict) else {}
    f_ev = fnd.get("evidence") or {}
    q = f_ev.get("company_quality") or {}
    val_obj = f_ev.get("valuation") or {}
    mult = val_obj.get("multiples") or {}
    dil = f_ev.get("dilution_counts") or {}
    lp = f_ev.get("latest_period") or {}
    ev4 = f_ev.get("event_4part_packet") or {}
    tec = technical if isinstance(technical, dict) else {}
    t_ev = tec.get("evidence") or {}
    mtf = t_ev.get("mtf_3role") or {}
    b10 = t_ev.get("breakout_10s") or {}
    fk7 = t_ev.get("fakeout_7") or {}
    pbv = t_ev.get("pbv_zones") or {}
    lvl = structural_levels if isinstance(structural_levels, dict) else {}

    cur_px = float(price_krw or 0)
    ec = int(lvl.get("entry_cap_krw") or round(cur_px))
    sp = int(lvl.get("protect_stop_krw") or 0)
    tp = int(lvl.get("target_1_krw") or 0)
    eff_mkt = market or str(f_ev.get("market") or "-")
    src_ko = "실시간 KIS" if quote_source == "live_kis" else "PIT 종가"
    veto_list = list(veto_reasons_korean or [])
    if veto_list:
        tier_tag = "주의 · 진입 차단"
    elif is_promoted:
        prom_ids = list(t_ev.get("routing_promoted_ids") or [])
        tier_tag = f"승격 후보 · {_format_strategy_ko(prom_ids[0])}" if prom_ids else "승격 후보"
    else:
        tier_tag = "참고 · 관찰 전용"

    mtf_raw = str(mtf.get("status") or "UNCONFIRMED")
    mtf_ko = format_mtf_korean(mtf)
    wk_dir_ko = _TF_DIR_KO.get(str(mtf.get("higher_tf_weekly") or "UNKNOWN"), "미산출")
    day_dir_ko = _TF_DIR_KO.get(str(mtf.get("middle_tf_daily") or "UNKNOWN"), "미산출")
    low_dir_ko = _TF_DIR_KO.get(str(mtf.get("lower_tf_entry") or "UNKNOWN"), "미산출")
    fnd_ko = "통과" if fnd.get("verdict") != "HARD_VETO" else "주의(재무 차단)"
    canon_ids = list(t_ev.get("canonical_matched_ids") or [])
    canon_ko = ", ".join(_TECH_KO.get(str(tid), str(tid)) for tid in canon_ids) or "없음"
    b10_items = b10.get("items") or {}
    b10_pass = b10.get("passed_count")
    b10_tot = b10.get("total", 10)
    active_fk_raw = list(fk7.get("active_signals") or [])
    active_fk = [_FAKEOUT_7_KO.get(str(x), str(x)) for x in active_fk_raw]

    def _pct_vs_cur(px: float | int) -> str:
        if cur_px <= 0 or not px:
            return "-"
        return f"{(float(px) / cur_px - 1.0) * 100.0:+.1f}%"

    per_v = mult.get("per")
    pbr_v = mult.get("pbr")
    high_val = (isinstance(per_v, (int, float)) and per_v > 40) or (isinstance(pbr_v, (int, float)) and pbr_v > 5)
    air_below = [
        ap for ap in (pbv.get("air_pockets") or [])
        if isinstance(ap, dict) and float(ap.get("high") or 0) <= cur_px and (sp <= 0 or float(ap.get("high") or 0) >= sp * 0.90)
    ]

    checks: list[str] = []
    if veto_list:
        checks.append(f"차단 사유: {', '.join(veto_list)}")
    if mtf.get("higher_tf_weekly") == "DOWN":
        checks.append("주봉 하락 추세 (상승 돌파 미적격)")
    if high_val:
        checks.append(f"고밸류 프리미엄 구간 (PER {_fmt_num(per_v, '배', 1)} · PBR {_fmt_num(pbr_v, '배', 1)})")
    if active_fk:
        checks.append(f"가짜돌파 징후 {len(active_fk)}건 ({', '.join(active_fk[:2])})")
    if air_below:
        ap0 = air_below[-1]
        checks.append(f"하단 에어포켓 `{int(ap0['low']):,}~{int(ap0['high']):,}원` (폭 {ap0.get('width_pct')}%)")

    fs_label = "연결(CFS)" if lp.get("fs_div") == "CFS" else str(lp.get("fs_div") or "미확인")
    cons_status = (ev4.get("expectation") or {}).get("status", "MISSING")
    dcf_reason = (val_obj.get("dcf_3scenario") or {}).get("reason", "ok")
    sec_meta = f"{eff_mkt} · {sector_name}" if sector_name else eff_mkt

    md: list[str] = [
        f"# Investment OS · 종목 심층 리서치 — {lbl}",
        "",
        f"**기준일:** `{cutoff_day or '미확인'}` | **시세 출처:** `{src_ko}` | **시장·업종:** `{sec_meta}` | **운용 권한:** 무주문 연구 모드 (`order_authorized: false`)",
        "",
        "---",
        "",
        "## 1. Executive Summary — 종목 핵심 진단",
        "",
        f"- **종합 등급:** **{tier_tag}**",
        f"- **현재가:** **`{_fmt_krw_plain(cur_px)}`** ({change_pct:+.2f}%) · 진입상한 `{_fmt_krw_plain(ec)}` · 구조손절 `{_fmt_krw_plain(sp)}` · 1차목표 `{_fmt_krw_plain(tp)}`",
        f"- **3중 타임프레임:** **{mtf_ko}** (확정 주봉 `{mtf.get('completed_weeks_used', '-')}주`) · 재무 **{fnd_ko}**",
        f"- **구조 점수:** 10초 돌파 체크 **`{b10_pass if b10_pass is not None else '-'}/{b10_tot}`** · 가짜돌파 징후 **`{fk7.get('count', len(active_fk))}/7`**",
        f"- **포착 기법:** {canon_ko}",
        "",
    ]
    if checks:
        md.append(f"> **⚠️ 핵심 체크:** {' · '.join(checks)}.")
        md.append("")
    else:
        md.append("> **✅ 핵심 체크:** 재무 차단·고밸류·가짜돌파 다중 경보 없음. 가격 구조와 비중 규율을 준수하세요.")
        md.append("")

    # Section 2: 3-branch price scenario
    md.extend([
        "---",
        "",
        "## 2. 3분기 가격 시나리오 (강화 / 예상 / 무효화)",
        "",
        "| 시나리오 | 가격 | 현재가 대비 | 대응 원칙 |",
        "| --- | ---: | ---: | --- |",
        f"| **강화** (1차 목표 2.5R) | {_fmt_krw_plain(tp)} | {_pct_vs_cur(tp)} | 분할 익절 검토 · 잔여 물량 추세 추적 |",
        f"| **예상** (진입 상한) | {_fmt_krw_plain(ec)} | {_pct_vs_cur(ec)} | 상한 초과 추격 금지 · 돌파 안착 확인 |",
        f"| **현재가** (기준) | {_fmt_krw_plain(cur_px)} | +0.0% | 실시간 체결·호가 정합성 확인 |",
        f"| **무효화** (구조 손절) | {_fmt_krw_plain(sp)} | {_pct_vs_cur(sp)} | 종가 하향 이탈 시 셋업 폐기 · 방어 우선 |",
        "",
    ])

    # Section 3: OpenDART PIT Fundamentals & Valuation
    val_note = "⚠️ **고밸류 프리미엄 구간** — 변동성 유의" if high_val else ("밸류에이션 부담 보통 수준" if isinstance(per_v, (int, float)) and per_v > 0 else "밸류에이션 산출 정보 부족")
    md.extend([
        "---",
        "",
        f"## 3. 펀더멘털 & 밸류에이션 (OpenDART PIT · `{lp.get('bsns_year', '-')}년` {fs_label})",
        "",
        f"공시 접수일: `{lp.get('rcept_dt', '미확인')}` · {val_note}",
        "",
        "| 항목 | 수치 | 해석 / 비고 |",
        "| --- | ---: | --- |",
        f"| 매출 성장률 (YoY) | {_fmt_num(q.get('rev_yoy_pct'), '%', 1, signed=True)} | 외형 성장 탄력 |",
        f"| 영업이익률 | {_fmt_num(q.get('operating_margin_pct'), '%', 1)} | 본업 수익성 |",
        f"| 부채비율 | {_fmt_num(q.get('debt_ratio_pct'), '%', 1)} | 재무 레버리지 안전도 |",
        f"| ROE 프록시 | {_fmt_num(q.get('roe_proxy_pct'), '%', 2)} | 자본 효율성 |",
        f"| 희석 이벤트 (1년 / 2년) | {dil.get('days_365', 0)}건 / {dil.get('days_730', 0)}건 | CB·BW·유상증자 오버행 |",
        f"| PER | {_fmt_num(mult.get('per'), '배', 1)} | 이익 대비 주가 배수 |",
        f"| PBR | {_fmt_num(mult.get('pbr'), '배', 1)} | 순자산 대비 주가 배수 |",
        f"| PSR | {_fmt_num(mult.get('psr'), '배', 1)} | 매출 대비 주가 배수 |",
        "",
        f"- **결측 고지:** 컨센서스(`{cons_status}`), FCF(`{dcf_reason}`), 업종 중앙값 미연결",
        "",
    ])

    # Section 4: Technicals, 10s breakout checklist, 7 fakeout signals, PBV
    md.extend([
        "---",
        "",
        "## 4. 기술적 구조 · 10초 돌파 체크 · 가짜돌파 · 매물대(PBV)",
        "",
        f"- **3중 타임프레임:** **{mtf_ko}** — 주봉 `{wk_dir_ko}` (`{mtf.get('completed_weeks_used', '-')}주`) · 일봉 `{day_dir_ko}` · 진입 `{low_dir_ko}` (`{mtf_raw}`)",
        f"- **포착 기법:** {canon_ko}",
        "",
        "### 10초 돌파 체크리스트 (전체 10항목)",
        "",
        "| # | 점검 항목 | 결과 |",
        "| :---: | --- | :---: |",
    ])
    for idx, (k, label_ko) in enumerate(_BREAKOUT_10S_KO.items(), 1):
        md.append(f"| {idx} | {label_ko} | {_bool_badge(b10_items.get(k))} |")

    md.extend([
        "",
        "### 가짜돌파 7징후 점검표",
        "",
        "| # | 징후 항목 | 상태 |",
        "| :---: | --- | :---: |",
    ])
    active_fk_set = {str(x) for x in active_fk_raw}
    for idx, (k, label_ko) in enumerate(_FAKEOUT_7_KO.items(), 1):
        state = "⚠️ 감지" if k in active_fk_set else "✅ 정상"
        md.append(f"| {idx} | {label_ko} | {state} |")

    air_str = (
        f"⚠️ 하단 거래공백(에어포켓) 존재: `{int(air_below[-1]['low']):,}~{int(air_below[-1]['high']):,}원` (폭 {air_below[-1].get('width_pct')}%)"
        if air_below else "손절선 직하 뚜렷한 거래공백 없음"
    )
    md.extend([
        "",
        "### 매물대(PBV) 구조",
        "",
        f"- **최대 거래 가격대 (POC):** **`{_fmt_krw_plain(pbv.get('poc_price'))}`**",
        f"- **에어포켓 점검:** {air_str}",
        "",
    ])

    # Section 5: Multi-R sizing comparison table
    per_share_risk = max(1, ec - sp)
    pos_cap_krw = int(real_cash_krw * 0.25)
    md.extend([
        "---",
        "",
        "## 5. 다중 리스크(R) 사이징 비교표",
        "",
        f"실계좌 예수금 `{_fmt_krw_plain(real_cash_krw)}` · 정본 `1R = 1.5%` · 단일종목 상한 `25%` (`{_fmt_krw_plain(pos_cap_krw)}`)",
        "",
        "| 리스크 단계 | 허용손실 | 주당위험 | 매수 수량 | 매수금(비중) | 최대손실 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ])
    cap_bound_notes: list[str] = []
    for r_tier, r_desc in ((0.25, "보수"), (0.50, "기본"), (1.00, "표준")):
        budget = int(real_cash_krw * 0.015 * r_tier)
        q_real, l_real, c_real = _calc_shares(real_cash_krw, r_tier, ec, sp) if real_cash_krw > 0 else (0, 0, 0)
        wt = (c_real / real_cash_krw * 100.0) if real_cash_krw > 0 else 0.0
        by_risk = budget // per_share_risk if ec > 0 else 0
        by_cap = pos_cap_krw // ec if ec > 0 else 0
        mark = " *" if by_risk > by_cap and ec > 0 else ""
        if mark:
            cap_bound_notes.append(f"{r_tier:.2f}R")
        marker_cur = " **(선택)**" if abs(r_tier - float(risk_r)) < 0.01 else ""
        qty_cell = f"**{q_real}주**{mark}" if q_real > 0 else "0주 (예수금 부족)"
        md.append(
            f"| {r_tier:.2f}R ({r_desc}){marker_cur} | {_fmt_krw_plain(budget)} | {_fmt_krw_plain(per_share_risk)} | "
            f"{qty_cell} | {_fmt_krw_plain(c_real)} ({wt:.1f}%) | {_fmt_krw_plain(l_real)} |"
        )
    if cap_bound_notes:
        md.append("")
        md.append(f"> `*` 표시 구간({', '.join(cap_bound_notes)})은 **단일종목 비중 상한(25%)**이 먼저 적용되어 수량이 제한되었습니다.")
    md.append("")

    # Section 6: Audit trail & missing fields
    rules = list(dict.fromkeys([*(fnd.get("rule_ids") or []), *(tec.get("rule_ids") or [])]))
    missing = list(dict.fromkeys([*(fnd.get("missing_fields") or []), *(tec.get("missing_fields") or [])]))
    md.extend([
        "---",
        "",
        "## 6. 감사 추적 & 결측 고지",
        "",
        f"- **적용 규칙 ID:** `{', '.join(str(r) for r in rules[:20]) if rules else '없음'}`",
        f"- **결측 항목:** `{', '.join(str(m) for m in missing[:15]) if missing else '없음'}`",
        "",
        "> **고지:** 본 리포트는 로컬 읽기 전용 KIS·KRX·OpenDART PIT 데이터 기반 연구·모니터링 자료입니다. **실주문 권한은 없습니다 (`order_authorized: false`).**",
        "",
    ])
    return "\n".join(md)


def build_symbol_inspect_card(
    symbol: str,
    *,
    name: str = "",
    cutoff_day: str = "",
    price_krw: float | int = 0,
    change_pct: float = 0.0,
    quote_source: str = "pit_close",
    fundamental: dict[str, Any] | None = None,
    technical: dict[str, Any] | None = None,
    structural_levels: dict[str, Any] | None = None,
    real_cash_krw: int = 0,
    sector_name: str = "",
    market: str = "",
    is_promoted: bool = False,
    veto_reasons_korean: list[str] | None = None,
) -> dict[str, Any]:
    """Build 390px mobile tree HTML card + brokerage-grade .md for 1-shot symbol inspection."""
    sym = str(symbol).strip()
    sname = name.strip() if name else sym
    fnd = fundamental if isinstance(fundamental, dict) else {}
    f_ev = fnd.get("evidence") or {}
    q = f_ev.get("company_quality") or {}
    mult = ((f_ev.get("valuation") or {}).get("multiples")) or {}
    tec = technical if isinstance(technical, dict) else {}
    t_ev = tec.get("evidence") or {}
    mtf = t_ev.get("mtf_3role") or {}
    b10 = t_ev.get("breakout_10s") or {}
    fk7 = t_ev.get("fakeout_7") or {}
    lvl = structural_levels if isinstance(structural_levels, dict) else {}
    veto_list = list(veto_reasons_korean or [])

    if veto_list:
        icon, signal_ko = "🔴", "주의 · 보류"
    elif is_promoted:
        icon = "🟢"
        prom = list(t_ev.get("routing_promoted_ids") or [])
        signal_ko = _format_strategy_ko(str(prom[0])) if prom else "승격 후보"
    else:
        icon, signal_ko = "🟡", "참고 · 관찰"

    mtf_ko = format_mtf_korean(mtf)
    fnd_ko = "통과" if fnd.get("verdict") != "HARD_VETO" else "주의(재무 차단)"
    src_ko = "실시간 KIS" if quote_source == "live_kis" else "PIT 종가"
    ec = int(lvl.get("entry_cap_krw") or round(float(price_krw or 0)))
    sp = int(lvl.get("protect_stop_krw") or 0)
    tp = int(lvl.get("target_1_krw") or 0)
    q_real, _lr, _cr = _calc_shares(real_cash_krw, 0.5, ec, sp) if (real_cash_krw > 0 and ec > 0 and sp > 0) else (0, 0, 0)
    real_qty_label = f"<b>{q_real}주</b>" if q_real > 0 else "예수금 부족"

    sub_parts = [f"등급: <b>{_esc(signal_ko)}</b>"]
    if sector_name:
        sub_parts.append(_esc(sector_name))

    lines = [
        f"<b>{icon} {_esc(sname)}</b> <code>{_esc(sym)}</code> · <b>{_fmt_krw_plain(price_krw)}</b> ({change_pct:+.1f}%)",
        " · ".join(sub_parts),
        "",
        "<b>📊 핵심 구조</b>",
        f"└ 추세 {_esc(mtf_ko)} · 재무 {_esc(fnd_ko)}",
        f"└ 돌파체크 <code>{b10.get('passed_count', '-')}/{b10.get('total', 10)}</code> · 가짜돌파 <code>{fk7.get('count', 0)}/7</code>",
    ]
    val_parts: list[str] = []
    if q.get("rev_yoy_pct") is not None:
        val_parts.append(f"매출 {_fmt_num(q.get('rev_yoy_pct'), '%', 1, signed=True)}")
    if mult.get("per") is not None:
        val_parts.append(f"PER {_fmt_num(mult.get('per'), '배', 1)}")
    if mult.get("pbr") is not None:
        val_parts.append(f"PBR {_fmt_num(mult.get('pbr'), '배', 1)}")
    if val_parts:
        lines.append(f"└ {' · '.join(val_parts)}")

    lines.extend([
        "",
        "<b>🎯 가격 구조</b>",
        f"└ 상한 <code>{ec:,}</code> · 손절 <code>{sp:,}</code> ({lvl.get('stop_pct', 0):+.1f}%)",
        f"└ 목표 <code>{tp:,}</code> ({lvl.get('target_pct', 0):+.0f}%) · 실계좌(0.5R) {real_qty_label}",
    ])
    if lvl.get("cancel_above_open_krw"):
        lines.append(f"└ 아침 갭 상한 <code>{int(lvl['cancel_above_open_krw']):,}</code> 초과 시 취소")
    if lvl.get("partial_tp1_krw"):
        lines.append(f"└ 1차 반매도 <code>{int(lvl['partial_tp1_krw']):,}</code> (절반 익절 후 본전 손절)")
    if lvl.get("time_stop_bars"):
        lines.append(f"└ 시간 손절 {int(lvl['time_stop_bars'])}거래일 무반응 시 정리")
    if veto_list:
        lines.extend(["", f"<blockquote>⚠️ 차단 사유: {_esc(', '.join(veto_list))}</blockquote>"])
    prom_ids_insp = list(t_ev.get("routing_promoted_ids") or [])
    if prom_ids_insp:
        rat = _format_strategy_rationale_ko(str(prom_ids_insp[0]))
        if rat:
            lines.extend(["", f"<i>💡 {_esc(rat)}</i>"])
    lines.extend(["", f"<blockquote>🔒 무주문 연구 모드 · {_esc(cutoff_day or '미확인')} · {_esc(src_ko)}</blockquote>"])

    detail_markdown = build_symbol_research_markdown(
        sym,
        name=sname,
        cutoff_day=cutoff_day,
        price_krw=price_krw,
        change_pct=change_pct,
        quote_source=quote_source,
        fundamental=fnd,
        technical=tec,
        structural_levels=lvl,
        real_cash_krw=real_cash_krw,
        sector_name=sector_name,
        market=market,
        is_promoted=is_promoted,
        veto_reasons_korean=veto_list,
    )
    return {
        "html_text": "\n".join(lines),
        "detail_markdown": detail_markdown,
        "order_authorized": False,
    }


def build_post_close_detail_markdown(
    report: dict[str, Any],
    *,
    market_envelope: dict[str, Any] | None = None,
    symbol_names: dict[str, str] | None = None,
) -> str:
    """Build STRICTLY DUAL-BLIND post-close process review Markdown (NO PnL/returns/totals)."""
    day = str(report.get("day") or "")
    obs = str(report.get("observed_at") or "")
    hhmm = obs[11:16] if len(obs) >= 16 else "15:45"
    acct = report.get("account") or {}
    fills = report.get("daily_fills") or {}
    names = dict(symbol_names or {})
    m_ev = (market_envelope or {}).get("evidence") or {}
    macro = m_ev.get("macro_7step") or {}
    gate5 = m_ev.get("chart_last_5step_gate") or {}
    regime_ko = _regime_label_ko(market_envelope)

    md: list[str] = [
        f"# Investment OS · 장후 과정 복기 리포트 ({day} · 이중가림)",
        "",
        f"**발행 시각:** `{day} {hhmm} KST` | **모드:** 이중가림 (과정 우선) | **운용 권한:** 무주문 연구 모드 (`order_authorized: false`)",
        "",
        "---",
        "",
        "## 1. Executive Summary — 장후 과정 복기 (이중가림)",
        "",
        f"- **시장 국면:** **{regime_ko}**",
        f"- **보유 현황:** `{acct.get('holding_count', 0) if acct.get('status') == 'ok' else '미확인'}`종목 (보호 조건 점검 대기)",
        f"- **당일 체결:** 주문 `{fills.get('tot_ord_qty', 0) if fills.get('status') == 'ok' else '미확인'}주` · 체결 `{fills.get('tot_ccld_qty', 0) if fills.get('status') == 'ok' else '미확인'}주` (`{fills.get('row_count', 0) if fills.get('status') == 'ok' else 0}`건)",
        "- **성과 지표:** 🔒 과정 확정 후 공개",
        "",
        "> 🔒 **이중가림 원칙:** 손익·수익률·평가합계·지수 등락률은 **과정 확정 직후** 공개됩니다. 결과 편향 없이 계획 준수 여부만 먼저 판단하세요.",
        "",
    ]

    # Section 2: Structural market check (no index change_pct!)
    md.extend(["---", "", "## 2. 마감 시장 구조 점검 (손익 비노출)", ""])
    if gate5:
        md.extend([
            "### Chart-Last 5단계 시장 허가 점검표",
            "",
            "| 단계 | 점검 항목 | 결과 |",
            "| :---: | --- | :---: |",
            f"| 1 | 지수 방향성 | {_bool_badge(gate5.get('1_index_direction'))} |",
            f"| 2 | 거래대금 유입 | {_bool_badge(gate5.get('2_turnover_flow'))} |",
            f"| 3 | 업종 지속성 | {_bool_badge(gate5.get('3_sector_persistence'))} |",
            f"| 4 | 대장주 유지 | {_bool_badge(gate5.get('4_leader_retention'))} |",
            f"| 5 | **최종 진입 게이트** | **{_bool_badge(gate5.get('5_chart_entry_allowed'), '✅ 개방', '🔒 잠김(보수)')}** |",
            "",
        ])
    if macro:
        style_ko = _STYLE_KO.get(str(macro.get("6_favored_style_sector") or ""), str(macro.get("6_favored_style_sector") or "미확인"))
        fx_ko = _FX_PRESSURE_KO.get(str((macro.get("4_fx_and_flows") or {}).get("pressure") or ""), "중립")
        md.extend([
            f"- **매크로 스타일 / 환율 압력:** **{style_ko}** · {fx_ko}",
            "",
        ])
    if not gate5 and not macro:
        md.extend(["- 마감 시장 국면 세부 데이터 미연결 (마감 국면 데이터 미수집)", ""])

    # Section 3: Holdings & fills process table (PnL strictly masked)
    md.extend(["---", "", "## 3. 보유 · 체결 과정 점검표 (손익 마스킹)", ""])
    holdings = (acct.get("holdings") or []) if acct.get("status") == "ok" else []
    if holdings:
        md.extend([
            "| 종목 | 수량 | 보호 점검 | 손익 |",
            "| --- | ---: | :---: | :---: |",
        ])
        for h in holdings[:10]:
            sym = str(h.get("symbol") or "")
            lbl = _label(sym, names) if sym else str(h.get("name") or "미확인")
            md.append(f"| **{lbl}** | {h.get('qty', '-')}주 | 대기 | 🔒 확정 후 공개 |")
    else:
        md.append("- 보유 종목 없음 (현금 비중 유지 · 보호선 위반 없음)")
    md.extend([
        "",
        "| 구분 | 주문 수량 | 체결 수량 | 건수 | 평가합계 |",
        "| --- | ---: | ---: | ---: | :---: |",
        f"| 당일 대사 | {fills.get('tot_ord_qty', 0) if fills.get('status') == 'ok' else '-'}주 | "
        f"{fills.get('tot_ccld_qty', 0) if fills.get('status') == 'ok' else '-'}주 | "
        f"{fills.get('row_count', 0) if fills.get('status') == 'ok' else 0}건 | 🔒 확정 후 공개 |",
        "",
    ])

    # Section 4: 4 MNF discipline check bullets & audit trail
    rules = (market_envelope.get("rule_ids") or []) if isinstance(market_envelope, dict) else []
    md.extend([
        "---",
        "",
        "## 4. 과정 자가점검 & 감사 추적",
        "",
        "- **① 사전 계획 준수:** 진입 상한·손절선을 장중에 임의로 변경하지 않았는가?",
        "- **② 비중·위험 규율:** 정본 `1R = 1.5%` 및 단일종목 `25%` 상한을 지켰는가?",
        "- **③ 뇌동매매 배제:** 미승격 종목 추격·감정적 재진입이 없었는가?",
        "- **④ 복기 정직성:** 결과 수익/손실과 무관하게 과정 이탈을 기록했는가?",
        "",
        f"- **적용 규칙 ID:** `{', '.join(str(r) for r in rules[:15]) if rules else 'MNF-REV-BLIND'}`",
        "",
        "> **고지:** 본 문서는 이중가림 과정 복기 자료이며 실주문 권한이 없습니다 (`order_authorized: false`).",
        "",
    ])
    return "\n".join(md)


def build_post_close_reveal_markdown(
    report: dict[str, Any],
    *,
    symbol_names: dict[str, str] | None = None,
    adherence_label: str = "계획 준수",
    note: str = "",
) -> str:
    """Build unlocked post-close performance report Markdown sent AFTER process confirmation."""
    day = str(report.get("day") or "")
    indices = report.get("indices") or {}
    acct = report.get("account") or {}
    fills = report.get("daily_fills") or {}
    names = dict(symbol_names or {})

    md: list[str] = [
        f"# Investment OS · 장후 성과 공개 리포트 ({day})",
        "",
        f"**과정 판정:** `{adherence_label}` | **운용 권한:** 무주문 연구 모드 (`order_authorized: false`)",
        "",
        "---",
        "",
        "## 1. 장후 성과 요약",
        "",
        f"- **확정 과정:** **{adherence_label}**" + (f" (메모: {note})" if note else ""),
    ]
    if acct.get("status") == "ok":
        md.append(f"- **실계좌 평가합계:** **`{_fmt_krw_plain(acct.get('total_eval_krw'))}`** · 예수금 `{_fmt_krw_plain(acct.get('cash_krw'))}`")
    else:
        md.append("- **실계좌:** 조회 불가")
    md.extend(["", "---", "", "## 2. 마감 지수 현황표", "", "| 지수 | 종가 | 등락률 |", "| --- | ---: | ---: |"])
    for mkt in ("KOSPI", "KOSDAQ"):
        info = indices.get(mkt) or {}
        if info.get("status") == "ok":
            md.append(f"| **{mkt}** | {_fmt_index_level(info.get('index_level'))} | {_fmt_signed_pct(info.get('change_pct'))} |")
        else:
            md.append(f"| **{mkt}** | 미확인 | - |")

    md.extend(["", "---", "", "## 3. 보유 종목 평가손익 · 대사표", ""])
    holdings = (acct.get("holdings") or []) if acct.get("status") == "ok" else []
    if holdings:
        md.extend(["| 종목 | 수량 | 평가손익률 |", "| --- | ---: | ---: |"])
        for h in holdings[:10]:
            sym = str(h.get("symbol") or "")
            lbl = _label(sym, names) if sym else str(h.get("name") or "미확인")
            md.append(f"| **{lbl}** | {h.get('qty', '-')}주 | {h.get('eval_pnl_pct', '-')}% |")
    else:
        md.append("- 보유 종목 없음")

    md.extend([
        "",
        "---",
        "",
        "## 4. 당일 주문·체결 대사 & 고지",
        "",
        f"- **주문 / 체결:** `{fills.get('tot_ord_qty', 0) if fills.get('status') == 'ok' else '-'}주` / `{fills.get('tot_ccld_qty', 0) if fills.get('status') == 'ok' else '-'}주` (`{fills.get('row_count', 0) if fills.get('status') == 'ok' else 0}`건)",
        "",
        "> **고지:** 본 리포트는 과정 확정 이후 공개된 대사 자료입니다. **실주문 권한은 없습니다 (`order_authorized: false`).**",
        "",
    ])
    return "\n".join(md)


def build_intraday_alert_markdown(
    alert_event: dict[str, Any],
    *,
    symbol_names: dict[str, str] | None = None,
    frozen_plan: dict[str, Any] | None = None,
    ws_triangle: dict[str, Any] | None = None,
    quote: dict[str, Any] | None = None,
    ws_snapshot: dict[str, Any] | None = None,
) -> str:
    """Build institutional intraday exception report Markdown with WS 3-screen triangle."""
    kind = str(alert_event.get("kind") or "info")
    sym = str(alert_event.get("symbol") or "")
    lbl = _label(sym, symbol_names) if sym else "시장 전체"
    severity = str(alert_event.get("severity") or ("urgent" if kind in {"holding_stop", "entry_trigger", "over_gap_cancel", "partial_tp1_hit", "ws_stale"} else "info"))
    sev_ko = "긴급(알림음 ON)" if severity == "urgent" else "참고(무음)"
    msg = str(alert_event.get("message") or "장중 상태 변동 감지")
    px_raw = alert_event.get("price_krw") if alert_event.get("price_krw") is not None else (quote or {}).get("price_krw")
    cur_px = float(px_raw) if px_raw not in (None, "") else 0.0
    kind_ko = {
        "holding_stop": "보유 보호 경보",
        "entry_trigger": "진입 조건 충족",
        "vi_alert": "VI 변동성 알림",
        "ws_stale": "실시간 시세 지연",
    }.get(kind, "장중 참고 변화")

    def _dist_str(ref_px: Any) -> str:
        try:
            rp = float(ref_px)
            if cur_px <= 0 or rp <= 0:
                return "-"
            return f"{(cur_px / rp - 1.0) * 100.0:+.2f}%"
        except (ValueError, TypeError):
            return "-"

    md: list[str] = [
        f"# Investment OS · 장중 경보 리포트 — {lbl}",
        "",
        f"**경보 유형:** `{kind_ko}` | **심각도:** `{sev_ko}` | **운용 권한:** 무주문 연구 모드 (`order_authorized: false`)",
        "",
        "---",
        "",
        "## 1. Executive Summary — 장중 경보 요약",
        "",
        f"- **대상:** **{lbl}**",
        f"- **유형 / 심각도:** **{kind_ko}** · {sev_ko}",
        f"- **현재가:** **`{_fmt_krw_plain(cur_px) if cur_px > 0 else '미확인'}`**",
        f"- **발생 사유:** {msg}",
        "",
        "> ⚠️ **대응 원칙:** 급박한 장중에도 사전 동결 계획과 3-스크린(차트·체결·호가) 정합성 확인 전 뇌동 대응을 금지합니다.",
        "",
        "---",
        "",
        "## 2. 실시간 시세 · VI · 동결 계획 대비 위치",
        "",
        "| 항목 | 수치 | 현재가 대비 거리 |",
        "| --- | ---: | ---: |",
        f"| 현재가 | {_fmt_krw_plain(cur_px) if cur_px > 0 else '미확인'} | 기준 |",
    ]
    if quote and quote.get("change_pct") is not None:
        md.append(f"| 전일 대비 등락률 | {_fmt_signed_pct(quote.get('change_pct'))} | - |")
    if quote is not None:
        md.append(f"| VI 상태 | {'⚠️ 발동 중' if quote.get('vi_active') else '정상'} | - |")
    if isinstance(frozen_plan, dict) and frozen_plan:
        ec = frozen_plan.get("entry_cap_krw")
        sp = frozen_plan.get("protect_stop_krw")
        tp = frozen_plan.get("target_1_krw")
        md.append(f"| 동결 진입 상한 | {_fmt_krw_plain(ec)} | {_dist_str(ec)} |")
        md.append(f"| 동결 구조 손절 | {_fmt_krw_plain(sp)} | {_dist_str(sp)} |")
        md.append(f"| 동결 1차 목표 | {_fmt_krw_plain(tp)} | {_dist_str(tp)} |")
    else:
        md.append("| 동결 계획 | 연결 없음 | - |")
    if isinstance(ws_snapshot, dict):
        age = ws_snapshot.get("age_seconds")
        stale_txt = "지연(stale)" if ws_snapshot.get("stale") else "정상"
        md.append(f"| WS 스냅샷 상태 | {ws_snapshot.get('status', '-')} ({stale_txt}) | {f'{age}초 전' if age is not None else '-'} |")

    # Section 3: WS 3-screen triangle
    md.extend(["", "---", "", "## 3. 실시간 3-스크린 삼각 검증 (Chart × Tape × Orderbook)", ""])
    if isinstance(ws_triangle, dict):
        tri_ev = ws_triangle.get("evidence") or {}
        tri_status = str(tri_ev.get("triangle_status") or "NO_LIVE_WS_DATA")
        opening = tri_ev.get("opening_behavior") or {}
        tape = tri_ev.get("screen2_tape") or {}
        ob = tri_ev.get("screen3_orderbook") or {}
        vwap = tri_ev.get("vwap_krw")
        md.extend([
            f"- **종합 판정:** **{_TRIANGLE_KO.get(tri_status, tri_status)}** (`{ws_triangle.get('verdict', 'UNKNOWN')}`)",
            "",
            "| 검증 축 | 핵심 지표 | 상태 / 해석 |",
            "| --- | --- | --- |",
            f"| 장초반 거동 | 갭 {_fmt_num(opening.get('gap_pct'), '%', 2, signed=True)} · 시가범위 {_fmt_num(opening.get('opening_range_pct'), '%', 2)} | {_OPENING_KO.get(str(opening.get('state') or 'UNKNOWN'), '미확인')} |",
            f"| 체결(Tape) | 매수주도율 {_fmt_num((tape.get('buy_share') or 0) * 100 if tape.get('buy_share') is not None else None, '%', 1)} · 진행 {_fmt_num(tape.get('price_progress_pct'), '%', 2, signed=True)} | {_TAPE_BIAS_KO.get(str(tape.get('tape_bias') or 'UNKNOWN'), '미확인')} |",
            f"| 호가(Orderbook) | 스프레드 {_fmt_num(ob.get('spread_bps'), 'bps', 1)} · 매수/매도비 {_fmt_num(ob.get('bid_ask_ratio'), '', 2)} | {_OB_BIAS_KO.get(str(ob.get('orderbook_bias') or 'UNKNOWN'), '미확인')} (허수벽: {'⚠️ 감지' if ob.get('spoof_wall_detected') else '없음'}) |",
            f"| VWAP 대비 | VWAP {_fmt_krw_plain(vwap) if vwap else '미확인'} | {_dist_str(vwap) if vwap else '-'} |",
            "",
        ])
    else:
        md.extend(["- 실시간 WS 3-스크린 미수신/비대상 (승인·보유 종목 전용 수집 또는 스냅샷 미연결)", ""])

    # Section 4: Action checklist & audit trail
    checklist_by_kind = {
        "holding_stop": [
            "호가 스프레드와 VI 발동 여부를 확인해 일시적 휩소인지 구조 이탈인지 구분한다.",
            "종가·확정봉 기준 손절선 이탈 여부와 허용손실(`1R=1.5%`) 한도를 재확인한다.",
            "감정적 물타기 금지 — `[🛡 보호 유지]` 또는 `[✂️ 축소/청산 검토]`로 대응을 기록한다.",
        ],
        "entry_trigger": [
            "장초반 허수 갭 밀림 여부와 체결(Tape) 매수주도율 정합성을 확인한다.",
            "동결된 진입 상한 초과 추격 여부를 점검하고, 초과 시 진입을 보류한다.",
            "허수벽·스프레드 확대가 없으면 연구 원장에 `[✅ 계획 확인]`, 불확실하면 `[⏸ 오늘 보류]`한다.",
        ],
        "vi_alert": [
            "VI 해제 직후 1~2분간 시초 체결량과 호가 공백을 관찰한다.",
            "뉴스/공시 원인이 있는 급등락인지 OpenDART·거래소 공시를 확인한다.",
            "계획 없는 신규 진입 금지 — 기존 보유·관심 종목 상태 변화만 체크한다.",
        ],
        "ws_stale": [
            "장중 실시간 시세 지연 상태이므로 WS 호가·체결 기반 신규 진입 판단을 중지한다.",
            "로컬 `kis-investment-market` 및 `kis-ws` 데몬 상태를 점검한다.",
            "지연이 반복되면 자동 `Hermes → agy` 백로그 티켓 생성 여부를 확인한다.",
        ],
    }
    steps = checklist_by_kind.get(kind, checklist_by_kind["vi_alert"])
    tri_rules = (ws_triangle.get("rule_ids") or []) if isinstance(ws_triangle, dict) else []
    md.extend([
        "---",
        "",
        "## 4. CIO 대응 체크리스트 & 감사 추적",
        "",
        f"- **①** {steps[0]}",
        f"- **②** {steps[1]}",
        f"- **③** {steps[2]}",
        "",
        f"- **적용 규칙 ID:** `{', '.join(str(r) for r in tri_rules) if tri_rules else 'MNF-TEC-031'}`",
        "",
        "> **고지:** 본 경보는 실시간 모니터링 참고 자료이며 **실주문 권한은 없습니다 (`order_authorized: false`).**",
        "",
    ])
    return "\n".join(md)


def build_weekly_review_markdown(week_data: dict[str, Any]) -> str:
    """Build dual-blind aware weekly review Markdown report (Z06 ticker/cost blind)."""
    monday = str(week_data.get("monday") or "")
    mode = str(week_data.get("review_mode") or "outcome_blind")
    two2 = week_data.get("two_by_two") or {}
    is_blind = bool(two2.get("blind", mode != "outcomes_revealed"))
    sessions = list(week_data.get("sessions") or [])
    missing = list(week_data.get("missing_sessions") or [])
    surv = list(week_data.get("survival_violations") or [])
    sev_counts = week_data.get("severity_counts") or {}
    err_counts = week_data.get("error_counts") or {}
    adh_pct = week_data.get("process_adherence_pct")
    fw = week_data.get("freeze_window") or {}
    z06 = list(week_data.get("portfolio_risk_blind_z06") or [])
    prohibs = list(week_data.get("proposed_conditional_prohibitions") or [])
    exp_map = week_data.get("expectancy_by_technique_grade")
    dd = week_data.get("drawdown_metrics") or {}

    md: list[str] = [
        f"# Investment OS · 주간 복기 리포트 ({monday} 주간)",
        "",
        f"**모드:** `{'이중가림(성과 비공개)' if is_blind else '성과 공개'}` | **완료 세션:** `{len(sessions)}`건 | **운용 권한:** 무주문 연구 모드 (`order_authorized: false`)",
        "",
        "---",
        "",
        "## 1. Executive Summary — 주간 복기 요약",
        "",
        f"- **과정 준수율:** **`{adh_pct}%`**" if adh_pct is not None else "- **과정 준수율:** 집계 대기",
        f"- **세션 현황:** 완료 `{len(sessions)}`건 · 누락 `{len(missing)}`건" + (f" (`{', '.join(missing[:5])}`)" if missing else ""),
        f"- **생존위반 (심각도 4):** **`{len(surv)}`건** {'(⚠️ 점수 상한 캡 적용)' if week_data.get('process_score_capped_by_survival') else '(없음)'}",
        f"- **Freeze Window (표본 보호):** `{'활성' if fw.get('active') else '해제'}` (`{fw.get('sample_count', 0)} / {fw.get('min_required', 10)}`건)",
        "",
    ]
    if is_blind:
        md.append("> 🔒 **이중가림 적용:** 2×2 성과 매트릭스, 기법별 기대값, 드로다운은 성과 공개 전까지 마스킹됩니다.")
        md.append("")
    elif surv:
        md.append(f"> ⚠️ **생존위반 경고:** 심각도 4 위반 {len(surv)}건이 감지되었습니다. 다음 주 비중 상한 축소를 최우선 검토하세요.")
        md.append("")

    # Section 2: Severity counts & 2x2 matrix
    md.extend([
        "---",
        "",
        "## 2. 오류 심각도(4~1) & 2×2 과정-성과 매트릭스",
        "",
        "| 심각도 | 건수 |",
        "| --- | ---: |",
    ])
    for s in (4, 3, 2, 1):
        md.append(f"| {_SEV_KO[s]} | {sev_counts.get(str(s), 0)}건 |")
    if err_counts:
        top_errs = ", ".join(f"{k}({_ERROR_LABEL_KO.get(k[:1], '기타')}): {v}회" for k, v in sorted(err_counts.items()))
        md.extend(["", f"- **오류 코드 분포:** {top_errs}"])

    md.extend(["", "### 2×2 과정-성과 매트릭스", ""])
    if is_blind or not isinstance(two2.get("matrix"), dict):
        md.append("- 🔒 이중가림 (성과 공개 후 표시)")
    else:
        mx = two2["matrix"]
        md.extend([
            "| 과정 \\ 성과 | 양(+) 수익 R | 비양(0/-) R |",
            "| --- | ---: | ---: |",
            f"| **준수·적응** | {mx.get('followed_positive', 0)}건 | {mx.get('followed_nonpositive', 0)}건 |",
            f"| **이탈** | {mx.get('deviation_positive', 0)}건 | {mx.get('deviation_nonpositive', 0)}건 |",
        ])

    # Section 3: Z06 ticker-blind & cost-blind portfolio risk table
    md.extend(["", "---", "", "## 3. 종목·원가 블라인드 포트폴리오 위험표 (Z06)", ""])
    if z06:
        md.extend([
            "| 슬롯 | 그룹 | 상태 | 보호선 거리 | 보유일 | 시간손절 |",
            "| :---: | --- | --- | ---: | ---: | :---: |",
        ])
        for row in z06:
            dist = f"{row.get('distance_to_protect_pct')}%" if row.get("distance_to_protect_pct") is not None else "-"
            hdays = f"{row.get('holding_days')}일" if row.get("holding_days") is not None else "-"
            ts = "⚠️ 도래" if row.get("time_stop_due") else "정상"
            md.append(f"| `{row.get('slot', '-')}` | {row.get('group', '-')} | {row.get('state', '-')} | {dist} | {hdays} | {ts} |")
    else:
        md.append("- 현재 보유 슬롯 없음")

    # Section 4: Expectancy & Drawdown
    md.extend(["", "---", "", "## 4. 기법·국면별 기대값 & 드로다운", ""])
    if is_blind or dd.get("blind"):
        md.append("- 🔒 이중가림 (성과 공개 후 표시)")
    else:
        md.extend([
            f"- **누적 R:** `{dd.get('cumulative_r', '0.00')}R` · **최대 낙폭(MDD):** `{dd.get('max_drawdown_r', '0.00')}R` · **표본:** `{dd.get('trade_count', 0)}`건",
            "",
        ])
        if isinstance(exp_map, dict) and exp_map:
            md.extend([
                "| 기법 | 시장 국면 | 표본 | 승률 | 평균 R |",
                "| --- | --- | ---: | ---: | ---: |",
            ])
            for row in exp_map.values():
                md.append(
                    f"| {row.get('technique_family', '-')} | {row.get('market_grade', '-')} | "
                    f"{row.get('trades', 0)}건 | {row.get('win_rate_pct', '-')}% | {row.get('avg_r', '-')}R |"
                )

    # Section 5: Next-week conditional prohibitions
    md.extend(["", "---", "", "## 5. 다음 주 조건부 금지 규칙 & 구조 제약", ""])
    if prohibs:
        for p in prohibs:
            md.append(f"- {p}")
    else:
        md.append("- 반복 위반 클러스터 없음 (현행 규율 유지)")
    md.extend([
        "",
        "> **고지:** 주간 복기는 연구·규율 점검 자료이며 **실주문 권한은 없습니다 (`order_authorized: false`).**",
        "",
    ])
    return "\n".join(md)


def build_weekly_review_card(
    week_data: dict[str, Any],
    *,
    detail_action_id: str = "",
) -> dict[str, Any]:
    """Build 390px mobile tree HTML card + Markdown report for weekly review."""
    monday = str(week_data.get("monday") or "")
    two2 = week_data.get("two_by_two") or {}
    is_blind = bool(two2.get("blind", week_data.get("review_mode") != "outcomes_revealed"))
    sessions = list(week_data.get("sessions") or [])
    surv = list(week_data.get("survival_violations") or [])
    adh_pct = week_data.get("process_adherence_pct")
    fw = week_data.get("freeze_window") or {}
    prohibs = list(week_data.get("proposed_conditional_prohibitions") or [])
    badge = "이중가림" if is_blind else "성과 공개"

    lines = [
        f"<b>📅 주간 복기 · {_esc(monday)} ({badge})</b>",
        "",
        "<b>📋 과정 요약</b>",
        f"└ 완료 세션 <code>{len(sessions)}건</code> · 과정 준수율 <b>{adh_pct if adh_pct is not None else '-'}%</b>",
        f"└ 생존위반(4) <code>{len(surv)}건</code> · 표본보호 <code>{fw.get('sample_count', 0)}/{fw.get('min_required', 10)}</code>",
    ]
    if is_blind:
        lines.extend(["", "<blockquote>🔒 손익·기대값·드로다운은 성과 공개 후 표시됩니다.</blockquote>"])
    if prohibs:
        lines.extend(["", "<b>⚠️ 다음 주 금지 규칙</b>"])
        for p in prohibs[:2]:
            lines.append(f"└ {_esc(p)}")
    lines.extend(["", "<blockquote>🔒 무주문 연구 모드 · 주간 규율 점검</blockquote>"])

    buttons: list[list[dict[str, str]]] = []
    if detail_action_id:
        buttons.append([{"text": "🔍 주간 리포트 (.md)", "callback_data": f"invos:detail:{detail_action_id}"}])

    detail_markdown = build_weekly_review_markdown(week_data)
    return {
        "html_text": "\n".join(lines),
        "detail_text": (
            f"<b>🔍 주간 복기 상세 ({_esc(monday)})</b>\n"
            f"세션: <code>{len(sessions)}</code> · 준수율: <code>{adh_pct}%</code> · 생존위반: <code>{len(surv)}</code>\n"
            "<i>주문 권한 없음 (order_authorized: false)</i>"
        ),
        "detail_markdown": detail_markdown,
        "inline_buttons": buttons,
        "order_authorized": False,
    }


def build_backlog_detail_markdown(backlog_data: dict[str, Any]) -> str:
    """Build Hermes -> agy development backlog report Markdown."""
    counts = backlog_data.get("counts") or {}
    items = list(backlog_data.get("items") or [])
    md: list[str] = [
        "# Investment OS · Hermes → agy 개발 백로그",
        "",
        f"**제안:** `{counts.get('proposed', 0)}` | **수락:** `{counts.get('accepted', 0)}` | **구현완료:** `{counts.get('implemented', 0)}` | **보류:** `{counts.get('rejected', 0)}`",
        "",
        "> 🔒 Hermes는 제안만 가능하며 코드 자동 수정 권한은 없습니다 (`code_edit_authorized: false`, `order_authorized: false`).",
        "",
        "---",
        "",
        "## 1. Executive Summary — 백로그 현황",
        "",
        f"- **전체 조회 티켓:** **`{len(items)}`건** (제안 대기 `{counts.get('proposed', 0)}`건 · 구현 대기 `{counts.get('accepted', 0)}`건)",
        "- **수락 권한:** CIO 명시 승인(`invos:backlog_ok`) → `agy` 개발 세션에서 구현",
        "",
        "---",
        "",
        "## 2. 백로그 티켓 현황표",
        "",
    ]
    if items:
        md.extend([
            "| ID | 상태 | 심각도 | 영역 | 제목 | 근거 교훈 |",
            "| --- | :---: | :---: | :---: | --- | --- |",
        ])
        for it in items:
            bid = str(it.get("backlog_id") or "")
            st = _BACKLOG_STATUS_KO.get(str(it.get("status") or ""), str(it.get("status") or "-"))
            sv = _BACKLOG_SEV_KO.get(str(it.get("severity") or ""), str(it.get("severity") or "-"))
            ev = ", ".join(str(x) for x in (it.get("evidence_lesson_ids") or [])[:3]) or "-"
            md.append(f"| `{bid}` | {st} | {sv} | `{it.get('target_area', '-')}` | {it.get('title', '-')} | `{ev}` |")
        md.extend(["", "---", "", "## 3. 티켓별 상세 명세", ""])
        for it in items[:15]:
            bid = str(it.get("backlog_id") or "")
            md.extend([
                f"### `{bid}` · {it.get('title', '-')}",
                f"- **문제:** {it.get('problem_statement', '-')}",
                f"- **완료 기준:** {', '.join(str(c) for c in (it.get('acceptance_criteria') or [])) or '-'}",
            ])
            if it.get("affected_files"):
                md.append(f"- **대상 파일:** `{', '.join(str(f) for f in it['affected_files'])}`")
            if it.get("proposed_patch_spec"):
                md.append(f"- **패치 제안:** {it['proposed_patch_spec']}")
            md.append("")
    else:
        md.extend(["- 현재 등록된 백로그 티켓이 없습니다.", ""])
    return "\n".join(md)


def build_backlog_board_card(
    backlog_data: dict[str, Any],
    *,
    detail_action_id: str = "",
) -> dict[str, Any]:
    """Build 390px mobile tree HTML card with [👍 수락]/[🗑 보류] triage buttons."""
    counts = backlog_data.get("counts") or {}
    items = list(backlog_data.get("items") or [])
    proposed = [it for it in items if it.get("status") == "proposed"]
    accepted = [it for it in items if it.get("status") == "accepted"]

    lines = [
        "<b>🛠 Hermes → agy 개발 백로그</b>",
        f"제안 <code>{counts.get('proposed', 0)}</code> · 수락 <code>{counts.get('accepted', 0)}</code> · 구현 <code>{counts.get('implemented', 0)}</code> · 보류 <code>{counts.get('rejected', 0)}</code>",
    ]
    focus = [*proposed, *accepted][:5]
    if focus:
        lines.extend(["", "<b>📋 대기 티켓</b>"])
        for it in focus:
            bid = str(it.get("backlog_id") or "")
            short_id = bid[-8:] if len(bid) >= 8 else bid
            st_ko = _BACKLOG_STATUS_KO.get(str(it.get("status") or ""), "-")
            sv_ko = _BACKLOG_SEV_KO.get(str(it.get("severity") or ""), "")
            lines.append(
                f"• <b>{_esc(it.get('title', '-'))}</b> <code>{short_id}</code>\n"
                f"  └ {_esc(st_ko)} · {_esc(sv_ko)} · {_esc(it.get('target_area', '-'))}"
            )
    else:
        lines.extend(["", "대기 중인 백로그 티켓이 없습니다."])
    lines.extend(["", "<blockquote>🔒 수락해도 코드는 자동 수정되지 않습니다 (code_edit_authorized: false).</blockquote>"])

    buttons: list[list[dict[str, str]]] = []
    for it in proposed[:3]:
        bid = str(it.get("backlog_id") or "")
        short_id = bid[-4:] if len(bid) >= 4 else bid
        buttons.append([
            {"text": f"👍 {short_id} 수락", "callback_data": f"invos:backlog_ok:{bid}"},
            {"text": "🗑 보류", "callback_data": f"invos:backlog_rej:{bid}"},
        ])
    if detail_action_id:
        buttons.append([{"text": "🔍 백로그 상세 (.md)", "callback_data": f"invos:detail:{detail_action_id}"}])

    detail_markdown = build_backlog_detail_markdown(backlog_data)
    return {
        "html_text": "\n".join(lines),
        "detail_text": (
            f"<b>🔍 개발 백로그 상세</b>\n"
            f"제안: <code>{counts.get('proposed', 0)}</code> · 수락: <code>{counts.get('accepted', 0)}</code>\n"
            "<i>코드 자동 수정 없음 (code_edit_authorized: false)</i>"
        ),
        "detail_markdown": detail_markdown,
        "inline_buttons": buttons,
        "code_edit_authorized": False,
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
    holding_str = f"{acct.get('holding_count', 0)}종목 · 보호선 점검 대기" if acct.get("status") == "ok" else "계좌 조회 대기"
    fills_str = (
        f"체결 <code>{fills.get('tot_ccld_qty', 0)}주</code> / 주문 {fills.get('tot_ord_qty', 0)}주 ({fills.get('row_count', 0)}건)"
        if fills.get("status") == "ok"
        else "체결 건수 확인 대기"
    )
    reconcile = report.get("reconcile_summary") if isinstance(report.get("reconcile_summary"), dict) else {}
    emergency_brake = report.get("emergency_brake") if isinstance(report.get("emergency_brake"), dict) else {}
    rest_line = ["└ 🛌 오늘 휴식 성공 (비거래 원칙 준수)"] if report.get("is_rest_day") else []
    lines = [
        f"<b>📓 {hhmm} 장후 과정 복기 · {_esc(day)}</b>",
        "<blockquote>🔒 이중가림 모드 · 손익·수익률은 과정 확정 직후 공개됩니다.</blockquote>",
        "",
        "<b>📋 오늘 운용 현황</b>",
        *rest_line,
        f"└ 보유 {holding_str}",
        f"└ {fills_str}",
        f"└ 시장 국면 <b>{_esc(_regime_label_ko(market_envelope))}</b>",
        "",
        "<b>🧭 과정 확정 요청</b>",
        "└ 사전 계획 준수 여부만 먼저 확정해 주세요.",
        "",
        f"<blockquote>🔒 무주문 연구 모드 · {_esc(day)} {hhmm} KST</blockquote>",
    ]
    html_text = "\n".join(lines)

    # Reveal card (sent immediately after user clicks followed/deviation)
    rev_lines = [f"<b>🔓 장후 성과 공개 · {_esc(day)}</b>", ""]
    idx_parts = []
    for mkt in ("KOSPI", "KOSDAQ"):
        info = indices.get(mkt) or {}
        if info.get("status") == "ok":
            idx_parts.append(f"{mkt} {_fmt_index_level(info.get('index_level'))} ({_fmt_signed_pct(info.get('change_pct'))})")
    if idx_parts:
        rev_lines.extend(["<b>📊 마감 지수</b>", "└ " + _esc(" · ".join(idx_parts)), ""])
    if acct.get("status") == "ok":
        rev_lines.extend([
            "<b>💼 계좌 대사</b>",
            f"└ 평가합계 <code>{_fmt_krw_plain(acct.get('total_eval_krw'))}</code> · 예수금 <code>{_fmt_krw_plain(acct.get('cash_krw'))}</code>",
        ])
        for h in (acct.get("holdings") or [])[:5]:
            sym = str(h.get("symbol") or "")
            lbl = _label(sym, names) if sym else str(h.get("name") or "")
            rev_lines.append(f"└ {_esc(lbl)} · {h.get('qty')}주 · 평가손익 <b>{_esc(h.get('eval_pnl_pct'))}%</b>")
        rev_lines.append("")
    if reconcile.get("avg_slippage_pct") is not None:
        n_slip = int(reconcile.get("slippage_samples") or 0)
        avg_s = float(reconcile["avg_slippage_pct"])
        rev_lines.extend([
            "<b>📏 실체결 괴리</b>",
            f"└ 누적 {n_slip}건 평균 <code>{avg_s:+.2f}%</code> (경고 기준 +0.80%)",
            "",
        ])
    viol_list = list(reconcile.get("violation_profits") or [])
    if viol_list:
        rev_lines.append("<b>⚠️ 운 좋은 위반 수익 (실력 통계 제외)</b>")
        for v in viol_list[:5]:
            lbl = _label(str(v.get("symbol") or ""), names)
            rev_lines.append(f"└ {_esc(lbl)} · 계획 외 진입 수익 <b>+{float(v.get('eval_pnl_pct', 0)):.1f}%</b>")
        rev_lines.append("")
    if emergency_brake.get("level") in {"caution", "emergency"} and emergency_brake.get("banner_ko"):
        rev_lines.append(f"<blockquote>{_esc(emergency_brake['banner_ko'])}</blockquote>")
    rev_lines.append("<blockquote>✅ 복기 저장 완료 · 무주문 연구 모드</blockquote>")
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
        "이중가림 상태: <code>손익·수익률 마스킹 유지</code>",
        f"시장 국면: {_esc(_regime_label_ko(market_envelope))}",
    ]
    if isinstance(market_envelope, dict):
        detail_lines.append(f"규칙 ID: <code>{_esc(', '.join(str(r) for r in (market_envelope.get('rule_ids') or [])[:12]))}</code>")
    detail_lines.append("<i>주문 권한 없음 (order_authorized: false)</i>")

    detail_markdown = build_post_close_detail_markdown(
        report, market_envelope=market_envelope, symbol_names=names,
    )
    outcome_reveal_markdown = build_post_close_reveal_markdown(
        report, symbol_names=names,
    )

    return {
        "html_text": html_text,
        "outcome_reveal_html": outcome_reveal_html,
        "outcome_reveal_markdown": outcome_reveal_markdown,
        "detail_text": "\n".join(detail_lines),
        "detail_markdown": detail_markdown,
        "inline_buttons": buttons,
        "order_authorized": False,
    }


def build_executive_intraday_alert_card(
    alert_event: dict[str, Any],
    *,
    symbol_names: dict[str, str] | None = None,
    action_id: str = "",
    detail_action_id: str = "",
    frozen_plan: dict[str, Any] | None = None,
    ws_triangle: dict[str, Any] | None = None,
    quote: dict[str, Any] | None = None,
    ws_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build mobile 390px tree intraday exception card with urgency-aware silent push."""
    kind = str(alert_event.get("kind") or "info")
    sym = str(alert_event.get("symbol") or "")
    sname = _short_name(sym, symbol_names) if sym else "시장 전체"
    severity = str(alert_event.get("severity") or ("urgent" if kind in {"holding_stop", "entry_trigger", "over_gap_cancel", "partial_tp1_hit", "ws_stale"} else "info"))
    disable_notification = severity != "urgent"
    msg = str(alert_event.get("message") or "장중 상태 변동 감지")

    icons = {
        "holding_stop": "🔴 보유 보호 경보",
        "entry_trigger": "🎯 진입 조건 충족",
        "over_gap_cancel": "🚫 아침 갭상한 초과 · 매수 취소",
        "partial_tp1_hit": "💰 1차 반매도 목표 도달",
        "time_stop_due": "⏳ 시간 손절 기한 도래",
        "vi_alert": "🟡 VI 변동성 알림",
        "ws_stale": "🚨 실시간 시세 지연",
    }
    title = icons.get(kind, "🟡 장중 참고 변화")
    head = f"<b>{title} · {_esc(sname)}</b>" + (f" <code>{_esc(sym)}</code>" if sym else "")
    lines = [
        head,
        "",
        f"└ {_esc(msg)}",
    ]
    px_raw = alert_event.get("price_krw") if alert_event.get("price_krw") is not None else (quote or {}).get("price_krw")
    meta_parts: list[str] = []
    if px_raw is not None:
        meta_parts.append(f"현재가 <code>{_fmt_krw_plain(px_raw)}</code>")
    if isinstance(frozen_plan, dict) and frozen_plan.get("protect_stop_krw") and px_raw:
        try:
            dist = (float(px_raw) / float(frozen_plan["protect_stop_krw"]) - 1.0) * 100.0
            meta_parts.append(f"손절대비 {dist:+.1f}%")
        except (ValueError, TypeError, ZeroDivisionError):
            pass
    if meta_parts:
        lines.append(f"└ {' · '.join(meta_parts)}")
    if isinstance(ws_triangle, dict):
        tri_status = str((ws_triangle.get("evidence") or {}).get("triangle_status") or "")
        if tri_status:
            lines.append(f"└ 실시간 <b>{_esc(_TRIANGLE_KO.get(tri_status, tri_status))}</b>")
    lines.extend(["", "<blockquote>🔒 무주문 연구 모드 · 최종 판단은 CIO</blockquote>"])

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
    detail_markdown = build_intraday_alert_markdown(
        alert_event,
        symbol_names=symbol_names,
        frozen_plan=frozen_plan,
        ws_triangle=ws_triangle,
        quote=quote,
        ws_snapshot=ws_snapshot,
    )
    return {
        "html_text": "\n".join(lines),
        "detail_text": detail_text,
        "detail_markdown": detail_markdown,
        "inline_buttons": buttons,
        "disable_notification": disable_notification,
        "order_authorized": False,
    }


def build_plan_draft_card(
    draft_data: dict[str, Any],
    *,
    action_id: str = "",
    detail_action_id: str = "",
    detail_markdown: str = "",
) -> dict[str, Any]:
    """Build single-tier (default 0.5R) 390px tree plan draft card."""
    sym = str(draft_data.get("symbol") or "")
    name = str(draft_data.get("name") or sym)
    risk_r = float(draft_data.get("risk_r") or 0.5)
    real_cash = int(draft_data.get("real_cash_krw") or 0)
    entry_cap = int(draft_data.get("entry_cap_krw") or 0)
    stop_px = int(draft_data.get("protect_stop_krw") or 0)
    target_px = int(draft_data.get("target_1_krw") or 0)
    close_px = draft_data.get("close_krw")
    real_qty = int(draft_data.get("real_qty") or 0)
    real_loss = int(draft_data.get("real_max_loss_krw") or 0)
    real_cost = int(draft_data.get("real_total_cost_krw") or (real_qty * entry_cap))
    real_weight = float(draft_data.get("real_weight_pct") or ((real_cost / real_cash * 100.0) if real_cash > 0 else 0.0))
    risk_budget = int(draft_data.get("risk_budget_krw") or int(real_cash * 0.015 * risk_r))
    per_share_risk = int(draft_data.get("risk_per_share_krw") or max(1, entry_cap - stop_px))
    expires = str(draft_data.get("expires_at") or "다음 거래일 마감")

    stop_pct = draft_data.get("stop_pct")
    if stop_pct is None and entry_cap > 0 and stop_px > 0:
        stop_pct = round((stop_px / entry_cap - 1.0) * 100.0, 1)
    tgt_pct = draft_data.get("target_pct")
    if tgt_pct is None and entry_cap > 0 and target_px > 0:
        tgt_pct = round((target_px / entry_cap - 1.0) * 100.0, 1)

    head_px = f" · <b>{_fmt_krw_plain(close_px)}</b>" if close_px else ""
    real_str = f"<b>{real_qty}주</b> ({_fmt_man_short(real_cost)} · {real_weight:.1f}% · 최대손실 {_fmt_krw_plain(real_loss)})" if real_qty > 0 else "매수 불가 (예수금 부족)"
    lines = [
        f"<b>📝 진입계획 초안 ({risk_r:.2g}R)</b>",
        f"<b>{_esc(name)}</b> <code>{_esc(sym)}</code>{head_px}",
        "",
        "<b>🎯 가격 계획</b>",
        f"└ 진입 상한 <code>{entry_cap:,}원</code>",
        f"└ 구조 손절 <code>{stop_px:,}원</code>" + (f" ({float(stop_pct):+.1f}%)" if stop_pct is not None else ""),
        f"└ 1차 목표 <code>{target_px:,}원</code>" + (f" ({float(tgt_pct):+.0f}%)" if tgt_pct is not None else ""),
        *(
            [f"└ 아침 갭 상한 <code>{int(draft_data['cancel_above_open_krw']):,}원</code> 초과 시 매수 취소"]
            if draft_data.get("cancel_above_open_krw")
            else []
        ),
        *(
            [f"└ 1차 반매도 <code>{int(draft_data['partial_tp1_krw']):,}원</code> (절반 익절 후 본전 손절)"]
            if draft_data.get("partial_tp1_krw")
            else []
        ),
        *(
            [f"└ 시간 손절 <code>{int(draft_data['time_stop_bars'])}거래일</code> 무반응 시 정리"]
            if draft_data.get("time_stop_bars")
            else []
        ),
        f"└ 유효 기한 {_esc(expires)}",
        "",
        "<b>⚖️ 수량 산정</b> <i>(정본 1R=1.5% · 상한 25%)</i>",
        f"└ 허용손실 <code>{_fmt_krw_plain(risk_budget)}</code> ÷ 주당위험 <code>{_fmt_krw_plain(per_share_risk)}</code>",
        f"└ 실계좌({_fmt_man_short(real_cash)}) {real_str}",
        *(
            [f"\n<b>⚠️ 틀릴 수 있는 이유 (반대 논리)</b>"]
            + [f"└ {_esc(b)}" for b in (draft_data.get("counter_thesis") or [])[:2]]
            if draft_data.get("counter_thesis")
            else []
        ),
        *(
            [f"\n<i>💡 {_esc(draft_data['strategy_rationale'])}</i>"]
            if draft_data.get("strategy_rationale")
            else []
        ),
        "",
        "<blockquote>🔒 계획 동결은 연구 원장 기록일 뿐 주문 승인이 아닙니다.</blockquote>",
    ]
    buttons: list[list[dict[str, str]]] = []
    if action_id:
        buttons.append([
            {"text": "✅ 계획 동결", "callback_data": f"invos:freeze_ok:{action_id}"},
            {"text": "✏️ 조건 수정", "callback_data": f"invos:edit:{action_id}"},
            {"text": "❌ 취소", "callback_data": f"invos:cancel:{action_id}"},
        ])
    row2: list[dict[str, str]] = []
    if sym:
        row2.append({"text": "📊 차트", "callback_data": f"invos:chart:{sym}"})
    if detail_action_id:
        row2.append({"text": "🔍 종목 리서치", "callback_data": f"invos:detail:{detail_action_id}"})
    if row2:
        buttons.append(row2)
    return {
        "html_text": "\n".join(lines),
        "detail_text": (
            f"<b>🔍 계획 초안 상세</b>\n"
            f"종목: <code>{_esc(sym)}</code> · 리스크: <code>{risk_r}R</code>\n"
            f"실계좌: <code>{real_cash:,}원</code>\n"
            "<i>주문 권한 없음 (order_authorized: false)</i>"
        ),
        "detail_markdown": detail_markdown,
        "inline_buttons": buttons,
        "order_authorized": False,
    }
