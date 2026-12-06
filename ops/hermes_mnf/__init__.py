"""Hermes deterministic commands for a single Investment OS Telegram DM."""

from functools import partial
import os
import re

from ops.hermes_mnf.presentation import ERRORS, render_options, render_stage, render_week
from ops.mnf_gateway import SOCKET, call, configured_identity


COMMANDS = {
    "brief": "거래일 장전 브리핑",
    "day": "거래일 상태와 복기",
    "options": "CIO 요청의 전체 선택지",
    "week": "주간 복기",
    "decide": "CIO 연구 답변 기록",
}


def allowed(source, identity):
    platform = getattr(getattr(source, "platform", None), "value", None)
    return (platform == "telegram" and getattr(source, "chat_type", None) == "dm"
            and not getattr(source, "is_bot", True) and not getattr(source, "delivered_via_upstream_relay", True)
            and getattr(source, "user_id", None) == identity["user_id"]
            and getattr(source, "chat_id", None) == identity["chat_id"])


def restrict(event, *, identity, **_):
    command = event.get_command() if isinstance(getattr(event, "text", None), str) else None
    eligible = command and command.replace("_", "-") in {f"mnf-{name}" for name in COMMANDS}
    if not eligible or not allowed(getattr(event, "source", None), identity):
        return {"action": "skip", "reason": "outside MNF personal DM commands"}
    return None


def respond(raw_args, *, operation, identity, socket_path=SOCKET, source=None):
    if not allowed(source, identity):
        return "승인된 CIO의 Telegram 개인 DM에서만 사용할 수 있습니다."
    parts = raw_args.split(maxsplit=3) if operation == "decide" else raw_args.split()
    expected = {"brief": (1, 2), "day": (1, 2), "options": (2, 3), "week": (1,), "decide": (4,)}
    if len(parts) not in expected[operation]:
        arguments = {"decide": "거래일 요청ID 선택지ID 사유", "options": "거래일 요청ID [기준시각]",
                     "week": "월요일 날짜"}.get(operation, "거래일 [기준시각]")
        return f"사용법 /mnf_{operation} {arguments}"
    packet = {"op": operation, **identity, "day": parts[0]}
    if operation == "decide":
        packet.update(request_id=parts[1], option_id=parts[2], reason=parts[3])
    if operation == "options":
        packet["request_id"] = parts[1]
    if operation in {"brief", "day", "options"} and len(parts) == max(expected[operation]):
        cutoff = parts[-1]
        if re.fullmatch(r"[0-9]{2}:[0-9]{2}(:[0-9]{2})?", cutoff):
            cutoff = f"{parts[0]}T{cutoff}+09:00"
        packet["at"] = cutoff
    try:
        reply = call(socket_path, packet)
    except (ValueError, OSError):
        return "운용 서비스 응답을 확인할 수 없습니다."
    if not reply["ok"]:
        return ERRORS.get(reply["reason"], reply["reason"])
    result = reply["result"]
    if operation == "decide":
        return f"CIO 연구 답변을 기록했어요.\n기록 {result['record_id'][:12]} · 주문 권한 없음"
    if operation == "options":
        text = render_options(parts[0], result)
    elif operation == "week":
        text = render_week(result)
    else:
        text = render_stage(operation, parts[0], result)
    return text if len(text) <= 3800 else "표시 한도를 넘었습니다. 운용 CLI에서 원장을 조회하세요."


def register(ctx):
    identity = configured_identity()
    if any(not re.fullmatch(r"[1-9][0-9]{0,19}", value) for value in identity.values()):
        raise ValueError("MNF Telegram identity is not configured")
    ctx.register_hook("pre_gateway_dispatch", partial(restrict, identity=identity))
    for name, description in COMMANDS.items():
        handler = partial(respond, operation=name, identity=identity,
                          socket_path=os.environ.get("MNF_SOCKET", SOCKET))
        ctx.register_command(f"mnf-{name}", handler, description, args_hint="거래일과 조회 범위")
