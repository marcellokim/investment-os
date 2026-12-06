"""Guided Telegram views and short-lived CIO research drafts."""

from threading import Lock
from time import monotonic

from ops.hermes_mnf.presentation import (
    evidence_line, render_day, render_home, render_options, render_week, review_rows, scope, timing,
)
from ops.mnf_gateway import choice_label


BACK = "오늘로 돌아가기"
CANCEL = "취소"
NO_WRITE = "연구 답변을 저장하지 않았어요."
CONNECTION = "운용 서비스 응답을 받지 못했어요. /invest 에서 다시 확인해 주세요."
DRAFT_TTL = 300
REASONS = {
    "request_evidence": "빠진 근거를 확인한 뒤 재검토",
    "defer_new_risk": "현재 근거에서 신규 위험을 늘리지 않음",
    "review_successor": "변경 검토를 다음 고정 계획으로 이월",
    "preserve_protection": "현재 보호 조건 유지",
    "confirm_candidate": "제시된 근거로 후보 검토를 확인",
}


class Interaction:
    def __init__(self, ask, query):
        self.ask = ask
        self.query = query
        self.lock = Lock()
        self.draft = None

    def run(self, command, args):
        if not self.lock.acquire(blocking=False):
            return "열려 있는 화면에서 답하거나 취소해 주세요. /invest_day 로 원장도 조회할 수 있어요."
        try:
            if command == "cancel":
                self.draft = None
                return f"{NO_WRITE} /invest 에서 다시 열 수 있어요."
            if command == "reason":
                return self.add_reason(args.strip())
            parts = args.split()
            if len(parts) > 1:
                return "사용법 /invest 또는 /invest YYYY-MM-DD"
            return self.home(parts[0] if parts else None)
        finally:
            self.lock.release()

    def home(self, day):
        for _ in range(12):
            home, error = self.query("home", **({"day": day} if day else {}))
            if error:
                return error
            text = render_home(home)
            if home["state"] == "future":
                return text + "\n\n/invest 오늘 보기"
            rows = review_rows(home)
            items = []
            if rows:
                label = ("당시 검토" if home["read_only"] else "검토할 일"
                         if any(not row["cio_record"] for row in rows) else "연구 답변 보기")
                items.append({"value": "review", "label": label})
            if home["snapshot"]:
                label = "오늘 기록" if home["day"] == home["as_of"][:10] else "이날 기록"
                items.append({"value": "record", "label": label})
            elif home["observations"] or home["delivery"]:
                items.append({"value": "record", "label": "관측·알림 상태"})
            if home["recent_day"]:
                items.append({"value": "recent", "label": "최근 복기"})
            if home["recent_week"]:
                items.append({"value": "week", "label": "최근 주간 복기"})
            if home["successor"]:
                items.append({"value": "successor", "label": "다음 고정 계획"})
            if day:
                items.append({"value": "today", "label": BACK})
            if not items:
                return text + "\n\n/invest YYYY-MM-DD · 거래일 기록 열기"
            picked = self.ask(text, items + [{"value": "close", "label": "닫기"}])
            if picked is None:
                return text + "\n\n/invest 다시 열기"
            if picked == "today":
                day = None
                continue
            if picked == "successor":
                day = home["successor"]
                continue
            if picked == "record":
                message = self.show_record(home)
                if message is not None:
                    return message
                day = None
                continue
            if picked == "recent":
                recent, error = self.query("home", day=home["recent_day"])
                if error:
                    return error
                message = self.show_record(recent)
                if message is not None:
                    return message
                continue
            if picked == "week":
                week, error = self.query("week", day=home["recent_week"])
                return error or render_week(week) + "\n\n/invest 오늘 보기"
            if picked == "review":
                message = self.review(home, rows)
                if message is None:
                    continue
                return message
            return "화면을 닫았어요. /invest 오늘 보기"
        return "/invest 에서 현재 화면을 다시 열어 주세요."

    def show_record(self, home):
        snapshot = home["snapshot"]
        text = render_day(home) if snapshot else render_home(home)
        if len(text) > 3200:
            return text
        choices = [BACK, "닫기"]
        if snapshot and snapshot.get("post_close", {}).get("record_id"):
            choices.insert(0, "성과 기록 확인")
        picked = self.ask(text, choices)
        if picked == BACK:
            return None
        if picked == "성과 기록 확인":
            result, error = self.query("outcomes", day=home["day"])
            if error:
                return error
            evidence = result["evidence"]
            lines = [f"성과 기록 · {home['day']} · 조회 전용"]
            if evidence:
                lines.extend([f"원장 기록 {len(evidence)}건", *(evidence_line(item) for item in evidence)])
                lines.append("자유 형식의 성과 메모는 Codex 운용 원장에서 확인해 주세요.")
            else:
                lines.append("성과 기록이 아직 없어요.")
            return "\n".join([*lines, "", "/invest 오늘 보기"])
        return text if picked is None else "화면을 닫았어요. /invest 오늘 보기"

    def review(self, home, rows):
        day, at = home["day"], home["snapshot"]["as_of"]
        if len(rows) == 1:
            selected = rows[0]["request_id"]
        else:
            for start in range(0, len(rows), 5):
                page = rows[start:start + 5]
                choices = [{"value": row["request_id"], "label": f"{scope(row)} {row['symbol']}{timing(row)}"
                            + (" · 답변 기록" if row["cio_record"] else "")} for row in page]
                if start + 5 < len(rows):
                    choices.append({"value": "more", "label": "다음 요청 보기"})
                choices.append({"value": "back", "label": "뒤로"})
                selected = self.ask(f"CIO 검토 · {day} · {len(rows)}건", choices)
                if selected != "more":
                    break
            if selected in {None, "back"}:
                return None
        result, error = self.query("options", day=day, request_id=selected, at=at)
        if error:
            return error + "\n/invest 현재 요청 다시 열기"
        if home["read_only"]:
            result["can_record"] = False
        text = render_options(day, result, guided=True)
        menus = ["근거 보기", "뒤로"]
        if result["can_record"]:
            menus.insert(0, "연구 답변 작성")
        while True:
            step = self.ask(text, menus)
            if step == "뒤로":
                return None
            if step == "근거 보기":
                notes = [evidence_line(item) for item in result["evidence"].values()]
                if result["excluded_options"].get("confirm_candidate") == "unresolved_exception":
                    notes.append("미해결 예외의 영향 범위를 확인해야 해요.")
                detail = "\n".join([f"근거 · {scope(result)} {result['symbol']}", *(
                    notes or ["이 시점에 연결된 근거가 없어요."])])
                action = self.ask(detail, ["선택지 보기", CANCEL])
                if action == "선택지 보기":
                    continue
                return detail + "\n/invest 검토 다시 열기" if action is None else "/invest 검토 다시 열기"
            if step == "연구 답변 작성":
                return self.compose(day, result)
            return text + "\n/invest 검토 다시 열기"

    def compose(self, day, result):
        options = [{"value": row["id"], "label": row["label"]} for row in result["options"]]
        if result["allows_other"]:
            options.append({"value": "other", "label": "다른 의견"})
        choice = self.ask(f"연구 답변 · {scope(result)} {result['symbol']}\n기록할 의견을 선택해 주세요.",
                          options + [{"value": "cancel", "label": CANCEL}])
        if choice not in {item["value"] for item in options}:
            return f"{NO_WRITE} /invest 에서 다시 검토할 수 있어요."
        self.draft = None
        draft = {"day": day, "result": result, "choice": choice, "expires": monotonic() + DRAFT_TTL}
        suggested = REASONS.get(choice)
        if suggested:
            reason = self.ask(f"연구 사유 · {choice_label(choice)}", [suggested, "사유 직접 입력", CANCEL])
            if reason == suggested:
                return self.confirm(draft, suggested)
            if reason != "사유 직접 입력":
                return NO_WRITE
        self.draft = draft
        return (f"{scope(result)} {result['symbol']} · {choice_label(choice)}\n"
                "5분 안에 /invest_reason 뒤에 사유를 적어 주세요.\n"
                "예시 /invest_reason 공시 첨부를 확인한 뒤 검토\n/invest_cancel 초안 취소")

    def add_reason(self, reason):
        draft = self.draft
        if draft is None or monotonic() >= draft["expires"]:
            self.draft = None
            return "진행 중인 초안이 없어요. /invest 에서 현재 요청을 다시 열어 주세요."
        if not reason or len(reason) > 500:
            return "사용법 /invest_reason 사유 (1~500자) · /invest_cancel 초안 취소"
        self.draft = None
        return self.confirm(draft, reason)

    def confirm(self, draft, reason):
        day, result, choice = draft["day"], draft["result"], draft["choice"]
        current, error = self.query("options", day=day, request_id=result["request_id"])
        if error or not current["can_record"] or monotonic() >= draft["expires"]:
            return error or "이 요청이 만료됐거나 이미 답변했어요. /invest 에서 현재 상태를 확인해 주세요."
        label = choice_label(choice)
        step = self.ask(f"연구 답변 최종 확인\n{day} · {scope(result)} {result['symbol']}{timing(result)}\n"
                        f"선택 · {label}\n사유 · {reason}\n\n저장 범위 · CIO 연구 기록",
                        ["연구 답변 기록", CANCEL])
        if step != "연구 답변 기록" or monotonic() >= draft["expires"]:
            return NO_WRITE
        params = {"day": day, "request_id": result["request_id"], "option_id": choice, "reason": reason}
        _, error = self.query("decide", **params)
        if error == CONNECTION:
            step = self.ask("저장 응답을 받지 못했어요. 같은 답변으로 기록 여부를 확인할 수 있어요.",
                            ["같은 답변 확인", CANCEL])
            if step == "같은 답변 확인":
                _, error = self.query("decide", **params)
            if error == CONNECTION:
                return "저장 결과 미확인 · /invest 의 오늘 기록에서 확인해 주세요."
        return error or f"연구 답변 기록 완료\n{scope(result)} {result['symbol']} · {label}\n\n/invest 오늘 기록 보기"
