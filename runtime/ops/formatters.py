"""Pure Korean briefing, alert, and observation formatters for Investment OS."""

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
    "unknown": "판정 대기 · 근거 부족",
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
    "only a forward plan can accept a Telegram research reply": "합성·회고 계획은 조회 전용이에요.",
    "record is outside its trading date or phase": "이 거래일의 답변 시간이 지났어요. /invest 에서 현재 상태를 확인하세요.",
    "plan did not yet exist at the cutoff": "그 시각에는 고정된 계획이 없었어요. /invest 에서 현재 계획을 확인하세요.",
    "cannot view a future decision": "미래 시각의 기록은 조회할 수 없어요.",
    "record the process review before viewing outcomes": "과정 복기를 기록한 뒤 성과 기록을 열 수 있어요.",
    "expected an ISO trading date": "거래일을 YYYY-MM-DD 형식으로 입력해 주세요.",
    "자료가 없거나 요청을 처리할 수 없습니다.": "운용 원장을 읽지 못했어요. /invest 에서 다시 확인해 주세요.",
}
PHASES = {
    "pre_open": "장전",
    "open_gap": "시초 점검",
    "entry_check": "진입 점검",
    "intraday": "장중",
    "afternoon_risk": "오후 점검",
    "overnight_risk": "마감 점검",
    "post_close": "장후",
}
MODES = {"synthetic": "합성 테스트", "retrospective": "회고"}
PERMISSION = {"allowed": "허용", "selective": "선별 허용", "denied": "차단", "unknown": "미확인"}
OBSERVATIONS = {"missed": "조회 창을 놓침", "late": "조회 결과가 늦게 도착", "missing": "필수 자료 누락"}
METRICS = {"minutes": "운용 시간(분)", "missed_checks": "누락 점검", "intraday_interventions": "장중 개입",
           "plan_deviations": "계획 이탈"}
ERROR_GROUPS = dict(zip("MSPERLHTO", ("시장·업종", "종목 선정", "진입 위치", "진입 규율", "비중·위험",
                                    "손절·재진입", "보유 관리", "익절·보호", "운용 과정")))


def evidence_line(evidence):
    observed = f"{evidence['at'][5:16].replace('T', ' ')} KST 관측"
    available = (f" · {evidence['available_at'][5:16].replace('T', ' ')} 가용"
                 if evidence['at'] != evidence['available_at'] else "")
    return f"{observed}{available} · {evidence['source']} · {FINALITY.get(evidence['finality'], '상태 미확인')}"


def scope(row):
    return "신규" if row["scope"] == "new_candidate" else "보유"


def timing(row):
    return f" · {row['deadline'][11:16]} KST 마감" if row["deadline"] else ""


def render_stage(operation, day, result):
    as_of = result["as_of"][11:19]
    title = "장전 브리핑" if operation == "brief" else "거래일 점검"
    mode = {"synthetic": " · 합성 테스트", "retrospective": " · 회고"}.get(result["mode"], "")
    lines = [f"Investment OS · {title} · {day}{mode}", f"기준 {as_of[:5]} KST", ""]
    requests = result["decision_requests"]
    lines.append(entry_line(result))
    lines.extend(holding_line(item) for item in result["holdings"])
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
            lines.extend([f"{scope(row)} {row['symbol']}{timing(row)}{state}", f"`/invest_options {day} {identifier} {as_of}`"])
    lines += ["", "주문 권한 없음"]
    return "\n".join(lines)


def render_options(day, result, *, guided=False):
    state = "답변 기록됨" if result["cio_record"] else "연구 답변 가능" if result["can_record"] else "조회 전용"
    mode = f" · {MODES[result['mode']]}" if result.get("mode") in MODES else ""
    lines = [f"{scope(result)} {result['symbol']} · 전체 선택지", f"{day}{mode} · {state}{timing(result)}", ""]
    if result.get("saved_choice"):
        lines.extend([f"기록한 답변 · {result['saved_choice']}", ""])
    for number, option in enumerate(result["options"], 1):
        lines += [f"{number}. {option['label']}", f"   {option['effect']}"]
        if result["can_record"] and not guided:
            lines.append(f"   선택지 ID `{option['id']}`")
    if result["excluded_options"]:
        lines.append("")
        for choice, reason in result["excluded_options"].items():
            label = "후보 검토 확인" if choice == "confirm_candidate" else choice
            lines.append(f"제외 · {label} ({EXCLUDED.get(reason, '원장에 사유 기록')})")
    if result["evidence"] and not guided:
        lines += ["", "근거"] + [evidence_line(item) for item in result["evidence"].values()]
    if result["can_record"] and not guided:
        if result["allows_other"]:
            lines += ["", "다른 의견은 선택지 ID `other`로 기록할 수 있어요."]
        lines += ["", f"`/invest_decide {day} {result['request_id']} 선택지ID 사유`"]
    lines += ["", "연구 답변 · 주문 권한 없음"]
    return "\n".join(lines)


def render_week(result):
    lines = [f"Investment OS · 주간 복기 · {result['monday']} 주간"]
    modes = Counter(MODES.get(row["mode"], "시점 기록") for row in result.get("sessions", []))
    if modes:
        lines.append("복기 범위 · " + " · ".join(f"{label} {count}일" for label, count in modes.items()))
    for key, label in METRICS.items():
        item = result["metrics"][key]
        value = f"{item['sum']} (관측 {item['measured_days']}일)" if item["measured_days"] else "미확인"
        lines.append(f"{label} · {value}")
    if result["missing_sessions"]:
        lines.append("복기 결측 · " + ", ".join(result["missing_sessions"]))
    if result["errors"]:
        lines.append("\n복기에 남긴 실수")
        lines.extend(f"{code} {ERROR_GROUPS.get(code[:1], '기타')} · {count}건"
                     for code, count in sorted(result["errors"].items(), key=lambda item: (-item[1], item[0])))
    if result.get("correction_count"):
        lines.append(f"다음 주 교정안 {result['correction_count']}건 제안 · 채택 여부는 다음 고정 계획에서 확인")
    return "\n".join(lines)


def priority(row):
    return row["scope"] != "holding", row["deadline"] or "9999", row["symbol"]


def holding_line(item):
    text = f"보유 {item['symbol']} · {STATUS.get(item['status'], '보호 판정 미확인')}"
    if item.get("planned_response") in ACTIONS:
        text += f" · {ACTIONS[item['planned_response']]} (계획상)"
    return text


def entry_line(result):
    entry = result["entry"]
    symbol = f" {entry['symbol']}" if "symbol" in entry else ""
    status = STATUS.get(entry["status"], "판정 미확인")
    if entry["status"] == "pre_open_missing" and isinstance(result["pre_open"], dict) and result["pre_open"]["status"] == "pending":
        status = "장전 근거 대기"
    if entry["status"] == "condition_met":
        status += " · 체결 확인 없음"
    review = next((row for row in result["decision_requests"] if row["scope"] == "new_candidate"), None)
    if review and review["excluded_options"].get("confirm_candidate") == "unresolved_exception":
        status = "보류 · 공시 정정 영향 확인 대기" if review["has_correction"] else "보류 · 미해결 예외 확인 대기"
    return f"신규{symbol} · {status}"


def issues(home):
    result = []
    for phase, status in home["observations"].items():
        if status in OBSERVATIONS or status.startswith("blocked_"):
            label = PHASES.get(phase, f"장중({phase})" if phase.startswith("intraday_") else phase)
            result.append(f"{label} 관측 · {OBSERVATIONS.get(status, '계획 또는 자료 확인 필요')}")
    for status, label in (("uncertain", "수신 여부 미확인 · 자동 재전송 중지"), ("rejected", "발송 거절")):
        if count := home["delivery"].get(status):
            result.append(f"알림 {count}건 · {label}")
    return result


def review_rows(home):
    snapshot = home["snapshot"] or {}
    return sorted(snapshot.get("decision_requests", []), key=lambda row: (bool(row["cio_record"]), *priority(row)))


def render_home(home):
    day, state = home["day"], home["state"]
    today = home["as_of"][:10]
    title = "오늘" if day == today else "다음 계획" if day > today and state == "ready" else "거래일 기록"
    title = f"Investment OS · {title}"
    if state != "ready":
        message = {"holiday": "등록된 휴장일이에요.", "unknown_calendar": "이 날짜는 확인된 거래일 달력 밖이에요.",
                   "missing_plan": "등록된 거래일이에요. 고정 계획을 아직 확인하지 못했어요.",
                   "future": "이 날짜의 운용 기록은 아직 열 수 없어요."}[state]
        if state == "missing_plan" and home["opening"]:
            message += f"\n등록된 개장 {home['opening'][11:16]} KST"
        return "\n".join([f"{title} · {day}", message, *issues(home)] if state != "future" else
                         [f"{title} · {day}", message])
    snapshot = home["snapshot"]
    phase = snapshot["phase"]
    mode = MODES.get(snapshot["mode"], "과거 기록" if day < today else "고정 계획" if day > today else "")
    suffix = f" · {mode} · 조회 전용" if mode else ""
    stamp = snapshot["as_of"][11:16] if day == snapshot["as_of"][:10] else snapshot["as_of"][:16].replace("T", " ")
    lines = [f"{title} · {day} · {PHASES[phase]}{suffix}", f"기준 {stamp} KST", ""]
    rows = review_rows(home)
    outstanding = [row for row in rows if not row["cio_record"] and
                   (row["deadline"] is None or snapshot["as_of"] < row["deadline"])]
    urgent = [holding_line(row) for row in snapshot["holdings"]
              if row["status"] in {"condition_met", "review_required"}]
    unverified = any(row["status"] in {"unknown", "information_missing", "missing", "stale", "different_basis", "halted", "no_trade"}
                     for row in snapshot["holdings"])
    lines.extend(urgent[:2])
    if len(urgent) > 2:
        lines.append(f"보유 보호 확인 {len(urgent)}건 · 거래일 기록에서 보기")
    problems = issues(home)
    lines.extend(problems[:2])
    if outstanding:
        first = outstanding[0]
        lines.append(f"{'당시 ' if home['read_only'] else ''}CIO 검토 {len(outstanding)}건 · {scope(first)} {first['symbol']}{timing(first)}")
    elif not (urgent or unverified or problems or snapshot["entry"]["status"] in
              {"pre_open_missing", "new_risk_blocked", "information_missing", "missing", "stale", "halted", "no_trade"} or
              snapshot["entry"]["status"] == "manual_required" and not any(row["cio_record"] for row in rows)):
        lines.append("지금 확인할 일 없음" if not home["read_only"] else "이 시점에 대기 중인 검토 없음")
    if not urgent and snapshot["holdings"]:
        lines.append(holding_line(snapshot["holdings"][0]))
        if len(snapshot["holdings"]) > 1:
            lines.append(f"외 보유 {len(snapshot['holdings']) - 1}건 · 거래일 기록에서 보기")
    lines.append(entry_line(snapshot))
    observed = (snapshot["pre_open"].get("evidence") if phase == "pre_open" else
                snapshot["post_close"].get("evidence") if phase == "post_close" else snapshot.get("holding_observation"))
    if observed:
        lines.append("자료 · " + evidence_line(observed))
    if rows and not outstanding:
        answered = sum(bool(row["cio_record"]) for row in rows)
        lines.append(f"연구 답변 {answered}건 기록 · 기한 종료 {len(rows) - answered}건")
    return "\n".join(lines)


def render_day(home):
    result = home["snapshot"]
    phase = result["phase"]
    lines = [render_home(home), "", "고정 계획과 관측"]
    lines.append(f"시장 · {PERMISSION[result['market_permission']]} · 고정 금지사항 {result['prohibition_count']}건")
    if result["prior_plan_id"]:
        lines.append("직전 계획 연결 · " + ("장후 복기 포함" if result["prior_post_close_id"] else "복기 결측"))
    if result["accepted_corrections"]:
        lines.append(f"이번 계획에 주간 교정 {result['accepted_corrections']}건 채택")
    candidates = [row["symbol"] for row in result["candidates"] if row["role"] == "observe"]
    if candidates:
        lines.append("관찰 후보 · " + ", ".join(candidates))
    lines.extend(holding_line(row) for row in result["holdings"])
    lines.append("계획 · " + evidence_line(result["plan_evidence"]))
    if phase == "pre_open":
        pre = result["pre_open"]
        lines.append("장전 · " + (evidence_line(pre["evidence"]) if pre["evidence"] else "관측 대기"))
    else:
        lines.append(f"장전 {STATUS[result['pre_open']]} · 장중 기록 {result['intraday_count']}건")
        if result["intraday"]:
            lines.append("최근 장중 · " + evidence_line(result["intraday"][-1]["evidence"]))
        if result["deferred_candidates"]:
            lines.append("다음 계획에서 검토 · " + ", ".join(result["deferred_candidates"]))
        close = result["post_close"]
        if close["evidence"]:
            lines += ["", "장후 과정 복기", evidence_line(close["evidence"])]
            adherence = {"followed": "계획 준수", "adaptation": "상황 대응", "deviation": "계획 이탈", "unknown": "판정 미확인"}
            lines.extend(f"{adherence[key]} {count}건" for key, count in sorted(close["adherence"].items()))
            if not close["adherence"]:
                lines.append("기록된 행동 없음")
            thesis = {"intact": "유지", "weakening": "약화", "invalidated": "무효", "unknown": "미확인"}
            steps = {**ACTIONS, "maintain": "보유 유지 검토", "manual_required": "CIO 검토"}
            lines.extend(f"{symbol} · 가설 {thesis[row['thesis']]} · {steps[row['decision']]}"
                         for symbol, row in close["assessment"].items())
            lines.extend(f"{METRICS[key]} · {value if value is not None else '미확인'}"
                         for key, value in close["metrics"].items())
            lines.append("성과는 과정 복기 완료 후 별도로 확인")
        elif phase == "post_close":
            lines.append("장후 복기 · 원장에 아직 없음")
        if phase == "post_close":
            lines.append(f"다음 고정 계획 · {home['successor'] or '미확인'}")
    if result["decisions"]:
        lines += ["", "기록된 연구 답변"]
        lines.extend(f"{row['at'][11:16]} KST · {scope(row)} {row['symbol']} · {row['choice']}"
                     for row in result["decisions"])
    lines.append("\n/invest 오늘 · /invest YYYY-MM-DD 거래일 이동")
    return "\n".join(lines)
