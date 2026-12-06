"""Hermes deterministic commands for a single Investment OS Telegram DM."""

from functools import partial
import os
import re

from ops.hermes_mnf.interaction import CONNECTION, Interaction
from ops.hermes_mnf.presentation import ERRORS, render_day, render_home, render_options, render_stage, render_week
from ops.mnf_gateway import SOCKET, call, configured_identity


COMMANDS = {
    "invest": "오늘 · 검토할 일과 복기",
    "invest-brief": "장전 브리핑",
    "invest-day": "거래일 상태와 복기",
    "invest-options": "CIO 요청의 전체 선택지",
    "invest-week": "주간 복기",
    "invest-reason": "열린 연구 초안에 사유 입력",
    "invest-cancel": "연구 초안 취소",
    "invest-decide": "CIO 연구 답변 기록",
}


def allowed(source, identity):
    platform = getattr(getattr(source, "platform", None), "value", None)
    return (platform == "telegram" and getattr(source, "chat_type", None) == "dm"
            and not getattr(source, "is_bot", True) and not getattr(source, "delivered_via_upstream_relay", True)
            and getattr(source, "user_id", None) == identity["user_id"]
            and getattr(source, "chat_id", None) == identity["chat_id"])


def restrict(event, *, identity, **_):
    command = event.get_command() if isinstance(getattr(event, "text", None), str) else None
    if not command or not allowed(getattr(event, "source", None), identity):
        return {"action": "skip", "reason": "outside Investment OS personal DM commands"}
    normalized = command.replace("_", "-")
    if normalized == "start":
        return {"action": "rewrite", "text": "/invest"}
    if normalized in COMMANDS:
        return None
    if normalized == "mnf" or normalized.startswith("mnf-"):
        target = "invest" + normalized[3:]
        if target in COMMANDS:
            return {"action": "rewrite", "text": f"/{target.replace('-', '_')} {event.get_command_args()}".rstrip()}
    return {"action": "skip", "reason": "outside Investment OS personal DM commands"}


def guard(event, *, gateway, identity, **_):
    disposition = restrict(event, identity=identity)
    source = getattr(event, "source", None)
    if not disposition or disposition["action"] != "skip" or not allowed(source, identity):
        return disposition
    if not getattr(event, "allow_gateway_control", False):
        return disposition
    text = event.text.strip() if isinstance(event.text, str) else ""
    if not text or text.startswith("/") or event.get_command():
        return disposition
    try:
        from tools.clarify_gateway import get_pending_for_session, resolve_gateway_clarify

        # Hermes' Other button enables text capture. Only accept the exact label of an active choice.
        pending = get_pending_for_session(gateway._session_key_for_source(source))
        if pending and pending.choices and text in pending.choices:
            resolve_gateway_clarify(pending.clarify_id, text)
    except Exception:
        # The Hermes hook runner allows normal dispatch if a hook raises.
        return disposition
    return disposition


def query(socket_path, identity, operation, **params):
    try:
        reply = call(socket_path, {"op": operation, **identity, **params})
    except (ValueError, OSError):
        return None, CONNECTION
    if not reply["ok"]:
        return None, ERRORS.get(reply["reason"], reply["reason"])
    return reply["result"], None


def limit(text):
    if len(text) <= 3800:
        return text
    return text[:3550].rsplit("\n", 1)[0] + "\n\n나머지 원장과 자유 메모는 Codex 운용 CLI에서 확인해 주세요."


def interact(raw_args, *, command, identity, interaction, source=None):
    if not allowed(source, identity):
        return "승인된 CIO의 Telegram 개인 DM에서만 사용할 수 있습니다."
    return limit(interaction.run(command, raw_args))


def respond(raw_args, *, operation, identity, socket_path=SOCKET, source=None):
    if not allowed(source, identity):
        return "승인된 CIO의 Telegram 개인 DM에서만 사용할 수 있습니다."
    parts = raw_args.split(maxsplit=3) if operation == "decide" else raw_args.split()
    if operation == "day" and not parts:
        result, error = query(socket_path, identity, "home")
        if error:
            return error
        return limit(render_day(result) if result["snapshot"] else render_home(result))
    expected = {"brief": (1, 2), "day": (1, 2), "options": (2, 3), "week": (1,), "decide": (4,)}
    if len(parts) not in expected[operation]:
        arguments = {"decide": "거래일 요청ID 선택지ID 사유", "options": "거래일 요청ID [기준시각]",
                     "week": "월요일 날짜"}.get(operation, "거래일 [기준시각]")
        return f"사용법 /invest_{operation} {arguments}"
    packet = {"day": parts[0]}
    if operation == "decide":
        packet.update(request_id=parts[1], option_id=parts[2], reason=parts[3])
    if operation == "options":
        packet["request_id"] = parts[1]
    if operation in {"brief", "day", "options"} and len(parts) == max(expected[operation]):
        cutoff = parts[-1]
        if re.fullmatch(r"[0-9]{2}:[0-9]{2}(:[0-9]{2})?", cutoff):
            cutoff = f"{parts[0]}T{cutoff}+09:00"
        packet["at"] = cutoff
    result, error = query(socket_path, identity, operation, **packet)
    if error:
        return error
    if operation == "decide":
        return f"CIO 연구 답변을 기록했어요.\n기록 {result['record_id'][:12]} · 주문 권한 없음"
    if operation == "options":
        text = render_options(parts[0], result)
    elif operation == "week":
        text = render_week(result)
    else:
        text = render_stage(operation, parts[0], result)
    return limit(text)


def register(ctx):
    identity = configured_identity()
    if any(not re.fullmatch(r"[1-9][0-9]{0,19}", value) for value in identity.values()):
        raise ValueError("MNF Telegram identity is not configured")
    ctx.register_hook("pre_gateway_dispatch", partial(guard, identity=identity))
    socket_path = os.environ.get("MNF_SOCKET", SOCKET)
    interaction = Interaction(ctx.ask_choice, partial(query, socket_path, identity))
    for name, description in COMMANDS.items():
        suffix = name.removeprefix("invest-")
        if suffix in {"invest", "reason", "cancel"}:
            handler = partial(interact, command=suffix, identity=identity, interaction=interaction)
        else:
            handler = partial(respond, operation=suffix, identity=identity, socket_path=socket_path)
        ctx.register_command(name, handler, description)
