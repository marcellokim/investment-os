"""Render the deterministic MNF data as short Telegram messages."""

from collections import Counter


STATUS = {
    "manual_required": "CIO 확인 대기",
    "new_risk_blocked": "보류 · 시장 조건 미충족",
    "no_entry_plan": "계획 없음",
    "pre_open_missing": "보류 · 장전 점검 누락",
    "information_missing": "판정 대기 · 근거 부족",
    "price_at_or_below_protection": "보류 · 보호가 이하",
    "price_cap_exceeded": "보류 · 진입 상한 초과",
    "condition_met": "사전 조건 충족",
    "conditions_unmet": "사전 조건 미충족",
    "unmet": "사전 조건 미충족",
    "awaiting_open": "개장 대기",
    "not_due": "점검 시각 대기",
    "expired": "계획 만료",
    "stale": "판정 대기 · 근거 유효기간 경과",
    "halted": "거래 정지",
    "no_trade": "체결 자료 없음",
    "different_basis": "판정 대기 · 가격 기준 불일치",
    "awaiting_close": "종가 확인 대기",
    "no_close_condition": "종가 보호 조건 없음",
    "review_required": "보호 기준 별도 검토",
    "no_material_exception_recorded": "중요한 예외 기록 없음",
    "recorded": "기록 완료",
    "pending": "대기",
    "missed": "점검 누락",
    "missing": "미확인",
}
FINALITY = {"final": "확정", "provisional": "잠정", "conflicting": "자료 상충", "missing": "미확인"}
EXCLUDED = {"unresolved_exception": "해결되지 않은 예외", "pre_open_confirmation_window_closed": "장전 확인 종료"}
ACTIONS = {"watch": "주의 관찰", "reduce": "사전 축소 조건", "exit": "사전 청산 조건"}
ERRORS = {
    "decision request is absent or its evidence has changed at this cutoff": "요청이 만료됐거나 근거가 바뀌었어요. 브리핑에서 현재 요청을 확인하세요.",
    "decision is outside the eligible review options": "이 요청에서 선택할 수 없는 답변이에요. 전체 선택지를 다시 열어주세요.",
    "a research reply is already recorded for this request": "이 요청에는 이미 연구 답변을 기록했어요.",
    "the research request expired": "이 요청의 답변 시간이 지났어요.",
    "expected the complete request ID": "연구 답변에는 선택지 화면의 전체 요청 ID를 사용하세요.",
    "ambiguous request ID; use the full ID": "같은 짧은 ID가 두 건 이상 있어요. 전체 요청 ID를 사용하세요.",
}


def evidence_line(evidence):
    return f"{evidence['available_at'][11:16]} KST · {evidence['source']} · {FINALITY.get(evidence['finality'], '상태 미확인')}"


def scope(row):
    return "신규" if row["scope"] == "new_candidate" else "보유"


def timing(row):
    return f" · {row['deadline'][11:16]} KST 마감" if row["deadline"] else ""


def render_stage(operation, day, result):
    as_of = result["as_of"][11:19]
    title = "장전 브리핑" if operation == "brief" else "거래일 점검"
    mode = {"synthetic": " · 합성 테스트", "retrospective": " · 회고"}.get(result["mode"], "")
    lines = [f"{title} · {day}{mode}", f"기준 {as_of[:5]} KST", ""]
    entry = result["entry"]
    requests = result["decision_requests"]
    review = next((row for row in requests if row["scope"] == "new_candidate"), None)
    entry_status = STATUS.get(entry["status"], "판정 미확인")
    if review and review["excluded_options"].get("confirm_candidate") == "unresolved_exception":
        reason = "공시 정정 영향 확인 대기" if review["has_correction"] else "미해결 예외 확인 대기"
        entry_status = f"보류 · {reason}"
    symbol = f" {entry['symbol']}" if "symbol" in entry else ""
    lines.append(f"신규{symbol} · {entry_status}")
    for item in result["holdings"]:
        status = STATUS.get(item["status"], "보호 판정 미확인")
        if item.get("planned_response") in ACTIONS:
            status = f"{status} · {ACTIONS[item['planned_response']]}"
        lines.append(f"보유 {item['symbol']} · {status}")
    if operation == "brief":
        pre = result["pre_open"]
        source = evidence_line(pre["evidence"]) if pre["evidence"] else STATUS.get(pre["status"], "미확인")
        lines.append(f"장전 근거 · {source}")
    else:
        lines.append(f"장전 {STATUS.get(result['pre_open'], '미확인')} · 장중 기록 {result['intraday_count']}건")
        close = result["post_close"]
        lines.append(f"장후 복기 · {STATUS.get(close['status'], '미확인')}")
        if close["evidence"]:
            lines.append(evidence_line(close["evidence"]))
    pending = sum(row["cio_record"] is None for row in requests)
    if requests:
        lines += ["", f"CIO 검토 {pending}건 대기" if pending else "CIO 답변 기록"]
        prefixes = Counter(row["request_id"][:12] for row in requests)
        for row in requests:
            full = row["request_id"]
            identifier = full[:12] if prefixes[full[:12]] == 1 else full
            state = " · 답변 기록됨" if row["cio_record"] else ""
            lines.extend([f"{scope(row)} {row['symbol']}{timing(row)}{state}", f"`/mnf_options {day} {identifier} {as_of}`"])
    lines += ["", "주문 권한 없음"]
    return "\n".join(lines)


def render_options(day, result):
    state = "답변 기록됨" if result["cio_record"] else "연구 답변 가능" if result["can_record"] else "조회 전용"
    lines = [f"{scope(result)} {result['symbol']} · 전체 선택지", f"{day} · {state}{timing(result)}", ""]
    for number, option in enumerate(result["options"], 1):
        lines += [f"{number}. {option['label']}", f"   {option['effect']}"]
        if result["can_record"]:
            lines.append(f"   선택지 ID `{option['id']}`")
    if result["excluded_options"]:
        lines.append("")
        for choice, reason in result["excluded_options"].items():
            label = "후보 검토 확인" if choice == "confirm_candidate" else choice
            lines.append(f"제외 · {label} ({EXCLUDED.get(reason, '원장에 사유 기록')})")
    if result["evidence"]:
        lines += ["", "근거"] + [evidence_line(item) for item in result["evidence"].values()]
    if result["can_record"]:
        if result["allows_other"]:
            lines += ["", "다른 의견은 선택지 ID `other`로 기록할 수 있어요."]
        lines += ["", f"`/mnf_decide {day} {result['request_id']} 선택지ID 사유`"]
    lines += ["", "연구 답변 · 주문 권한 없음"]
    return "\n".join(lines)


def render_week(result):
    lines = [f"주간 복기 · {result['monday']} 주간"]
    names = {"minutes": "운용 시간(분)", "missed_checks": "누락 점검", "intraday_interventions": "장중 개입",
             "plan_deviations": "계획 이탈"}
    for key, label in names.items():
        item = result["metrics"][key]
        value = f"{item['sum']} (관측 {item['measured_days']}일)" if item["measured_days"] else "미확인"
        lines.append(f"{label} · {value}")
    if result["missing_sessions"]:
        lines.append("복기 결측 · " + ", ".join(result["missing_sessions"]))
    return "\n".join(lines)
