"""Read-only decision options and validation of local CIO review records."""

from research.scenarios.data import digest, timestamp
from research.scenarios.rules import text


OPTIONS = {
    "confirm_candidate": ("후보 검토를 확인", "장전 연구용 확인을 별도로 기록. 이후 가격·위험 조건을 계속 대조."),
    "preserve_protection": ("현재 보호 기준으로 관찰", "고정된 보호 평가를 유지. 보호가나 보유 수량 변경 없음."),
    "request_evidence": ("추가 근거 확인 후 재검토", "결측과 다음 확인을 기록. 신규 위험 또는 보호 기준 변경은 대기."),
    "defer_new_risk": ("이번 신규 후보 보류", "선택 사유를 기록. 이미 정해진 보유 보호는 별도 평가."),
    "review_successor": ("다음 계획의 변경안 검토", "검토 내용을 새 시나리오 초안으로 이월. 현재 고정 계획에 소급하지 않음."),
    "approve_draft_for_freeze": ("초안 고정 승인 검토", "연구용 시나리오 동결 후보로 표시. 실제 주문 권한 없음."),
    "revise_draft": ("초안 수정 요청", "가격·위험·시간 조건 재작성 후 다음 연구에서 재검토."),
    "review_holding_reduce": ("보유 비중 축소 검토", "가설 약화 또는 기한 만료에 따라 분할 축소 안을 다음 계획에 반영."),
    "review_trailing_tighten": ("보호 기준 상향 검토", "새 구조 지지 근거를 확인한 뒤 트레일링 보호 상향만 검토(하향 금지)."),
}


def exceptions(rows, symbol=None):
    found = {}
    for row in rows:
        for item in row["value"]["exceptions"]:
            if item["material"] is not False and (symbol is None or item["scope"] in {symbol, "market"}):
                found.setdefault(digest(item), (row, item))
    return list(found.values())


def _request(plan_id, scope, symbol, question, source_rows, issues, deadline, allowed, excluded, choices):
    references = {row["record_id"]: row["value"]["evidence"] for row in source_rows}
    payload = {
        "plan_id": plan_id, "scope": scope, "symbol": symbol, "question": question,
        "deadline": deadline, "evidence": references, "exceptions": issues,
        "options": [{"id": code, "label": OPTIONS[code][0], "effect": OPTIONS[code][1]} for code in allowed],
        "excluded_options": excluded, "allows_other": True, "order_authorized": False,
    }
    request_id = digest(payload)
    return {**payload, "request_id": request_id, "cio_record": choices.get(request_id)}


def requests(plan_id, plan, entry, pre, intra, close, decisions, at):
    result = []
    choices = {row["value"]["request_id"]: row["record_id"] for row in decisions}
    opening = timestamp(plan["session"]["open"])
    closing = timestamp(plan["session"]["close"])
    events = (*pre, *intra)
    if entry["status"] == "manual_required":
        symbol = entry["symbol"]
        relevant = exceptions(events, symbol)
        allowed = ["request_evidence", "defer_new_risk"]
        excluded = {}
        if relevant:
            allowed.append("review_successor")
            excluded["confirm_candidate"] = "unresolved_exception"
        elif at < opening:
            allowed.insert(0, "confirm_candidate")
        else:
            excluded["confirm_candidate"] = "pre_open_confirmation_window_closed"
        source_rows = [*pre[-1:], *(row for row, _ in relevant)]
        result.append(_request(
            plan_id, "new_candidate", symbol, "신규 후보를 어떻게 검토할지 결정",
            source_rows, [item for _, item in relevant],
            plan["session"]["open"] if at < opening else plan["entry"]["expires_at"], allowed, excluded, choices,
        ))
    for holding in plan["holdings"]:
        symbol = holding["symbol"]
        relevant = exceptions(events, symbol)
        if close and close["value"]["held_decisions"][symbol]["decision"] == "manual_required":
            source_rows = [close, *(row for row, _ in relevant)]
        elif not close and relevant:
            source_rows = [row for row, _ in relevant]
        else:
            continue
        allowed_holding = ["preserve_protection", "request_evidence", "review_successor"]
        has_lifecycle = holding.get("state") in {"watch", "reduce"} or "reaction_deadline" in holding
        if has_lifecycle:
            allowed_holding.extend(["review_holding_reduce", "review_trailing_tighten"])
        result.append(_request(
            plan_id, "holding", symbol, "보유 가설과 다음 확인 범위를 검토",
            source_rows, [item for _, item in relevant], plan["session"]["close"] if at < closing else None,
            tuple(allowed_holding), {}, choices,
        ))
    return result


def _find(requests, request_id):
    request = next((item for item in requests if item["request_id"] == request_id), None)
    if request is None:
        raise ValueError("decision request is absent or its evidence has changed at this cutoff")
    return request


def compare(requests, request_id, focus):
    request = _find(requests, request_id)
    ids = {item["id"] for item in request["options"]}
    if len(focus) > 4 or len(set(focus)) != len(focus) or set(focus) - ids:
        raise ValueError("focus requires up to four distinct eligible option IDs")
    return {**request, "focus": [item for item in request["options"] if not focus or item["id"] in focus]}


def validate(requests, value):
    fields = {"request_id", "option_id", "decided_by", "reason", "evidence"}
    if set(value) != fields or not all(text(value[key]) for key in fields - {"evidence"}):
        raise ValueError("decision requires request_id, option_id, decided_by, reason and evidence")
    request = _find(requests, value["request_id"])
    if value["option_id"] not in {"other", *(item["id"] for item in request["options"])}:
        raise ValueError("decision is outside the eligible review options")
    return {key: item for key, item in request.items() if key != "cio_record"}
