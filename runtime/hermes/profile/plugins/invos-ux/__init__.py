"""Native Hermes Telegram UX plugin for Investment OS (`invos-ux`).

Handles:
- `CallbackQueryHandler(pattern=r"^invos:")` for inline card buttons
- `MessageHandler(_PendingEditFilter(), _on_edit_reply)` for 30-min TTL edit follow-ups
- `on_stream_end` hook to attach queued inline buttons after conversational tool turns

Enforces strict allowlist authentication against profile `.env` and NEVER authorizes
orders (`order_authorized: False`) or code edits (`code_edit_authorized: False`).
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
from pathlib import Path
import re
import sys
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

_PLUGIN_DIR = Path(__file__).resolve().parent
_PATHS_FILE = _PLUGIN_DIR / "paths.json"
_CALLBACK_PATTERN = r"^invos:"
_GEMINI_MODELS = ("gemini-3.6-flash", "gemini-3.8-flash")


def _load_gemini_key(env_path: Path) -> str:
    """Read ONLY GOOGLE_API_KEY from a private non-symlink 0600 .env (never logs value)."""
    if not env_path.is_file() or env_path.is_symlink():
        return ""
    try:
        if env_path.stat().st_mode & 0o077:
            return ""
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "GOOGLE_API_KEY":
                return v.strip().strip("'\"")
    except OSError:
        return ""
    return ""


def _explain_detail_with_llm(
    detail_text: str,
    payload: dict[str, Any] | None = None,
    *,
    env_path: Path,
    opener=None,
) -> str:
    """Explain deterministic detail evidence in clear Korean analyst prose via Gemini Flash.

    Strictly grounded in `detail_text`; falls back safely to raw `detail_text` on any failure.
    Never logs or exposes API keys.
    """
    api_key = _load_gemini_key(env_path)
    if not api_key:
        return detail_text

    plain_facts = re.sub(r"<[^>]+>", "", str(detail_text or "")).strip()
    if not plain_facts:
        return detail_text

    prompt = (
        "너는 한국 주식 스윙매매 전담 애널리스트(Co-CIO)다.\n"
        "아래 [고정 사실 근거]만 사용해 스마트폰으로 10초 안에 읽는 쉬운 한국어 해설을 작성하라.\n"
        "규칙:\n"
        "- 주어진 숫자·종목·사실 밖의 뉴스나 가격을 절대 지어내지 마라.\n"
        "- 영문 내부 코드(EXPANSION, SIDEWAYS_CHOP, T32 등)는 쉬운 한국어로 풀어서 설명하라.\n"
        "- 8~12줄 이내로 ① 시장·종목이 왜 이런 판정인지 ② 수량·손절·비중 계산 이유(1R=정본 1.5%, 단일종목 상한 25% 등) ③ 주의할 반증·결측 포인트를 정리하라.\n"
        "- HTML 태그 없이 순수 텍스트와 불릿(•)만 사용해라.\n"
        "- '주문하세요', '매수하세요' 같은 지시 대신 검토 관점으로 써라.\n\n"
        f"[고정 사실 근거]\n{plain_facts[:3000]}"
    )
    body = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "maxOutputTokens": 2048,
                "thinkingConfig": {"thinkingBudget": 0},
            },
        },
        ensure_ascii=False,
    ).encode("utf-8")

    do_open = opener or urlopen
    for model in _GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        req = Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with do_open(req, timeout=12) as resp:
                data = json.loads(resp.read(131072).decode("utf-8"))
            cands = data.get("candidates") or []
            if not cands:
                continue
            cand0 = cands[0]
            if cand0.get("finishReason") == "MAX_TOKENS":
                continue
            parts = ((cand0.get("content") or {}).get("parts")) or []
            text = "".join(str(p.get("text") or "") for p in parts if not p.get("thought")).strip()
            if len(text) >= 40:
                safe_body = html.escape(text, quote=False)
                # Keep short rule-ID footer from original detail_text for auditability
                code_lines = re.findall(r"(?:규칙 ID|결측 항목|결측)[^\n]*", detail_text)
                footer = ("\n\n" + "\n".join(code_lines[:2])) if code_lines else ""
                return (
                    f"<b>🧠 상세 근거 해설 (애널리스트 요약)</b>\n\n"
                    f"{safe_body}{footer}\n\n"
                    "<i>원본 수치 기반 해설 · 주문 권한 없음 (order_authorized: false)</i>"
                )
        except (HTTPError, URLError, OSError, ValueError, KeyError, IndexError, TypeError):
            continue
    return detail_text


def _load_paths() -> tuple[Path, Path]:
    if _PATHS_FILE.is_file():
        data = json.loads(_PATHS_FILE.read_text(encoding="utf-8"))
        repo = Path(str(data.get("repo_root", ""))).expanduser()
        home = Path(str(data.get("user_home", ""))).expanduser()
        return repo, home
    return Path.cwd(), Path.home()


def _ensure_repo_on_path(repo_root: Path) -> None:
    s = str(repo_root.resolve())
    if s not in sys.path:
        sys.path.insert(0, s)


def _allowed_chat_ids(env_path: Path) -> set[str]:
    if not env_path.is_file() or env_path.is_symlink():
        return set()
    allowed: set[str] = set()
    try:
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip("'\"")
            if k in {"TELEGRAM_HOME_CHANNEL", "TELEGRAM_ALLOWED_USERS"} and v:
                for tok in v.split(","):
                    t = tok.strip()
                    if re.fullmatch(r"[1-9][0-9]{0,19}", t):
                        allowed.add(t)
    except OSError:
        return set()
    return allowed


def _is_authorized(user_id: int | str | None, chat_id: int | str | None, allowed: set[str]) -> bool:
    if not allowed:
        return False
    return str(user_id or "") in allowed and str(chat_id or "") in allowed


def _make_markup(buttons: list[list[dict[str, str]]]):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup

    rows = [
        [InlineKeyboardButton(text=str(b["text"]), callback_data=str(b["callback_data"])) for b in row]
        for row in buttons
        if row
    ]
    return InlineKeyboardMarkup(rows) if rows else None


def _parse_edit_text(text: str) -> dict[str, Any]:
    """Extract simple Korean risk/capital/stop overrides from a single natural-language edit reply."""
    out: dict[str, Any] = {"note": text.strip()}
    m_r = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*(?:R|r|%|퍼센트)", text)
    if m_r:
        try:
            out["risk_r"] = float(m_r.group(1))
        except ValueError:
            pass
    m_man = re.search(r"([0-9,]+)\s*만\s*원?", text)
    if m_man:
        try:
            out["research_capital_krw"] = int(m_man.group(1).replace(",", "")) * 10_000
        except ValueError:
            pass
    m_stop = re.search(r"손절\s*([0-9,]+)\s*원?", text)
    if m_stop:
        try:
            out["stop_price_krw"] = int(m_stop.group(1).replace(",", ""))
        except ValueError:
            pass
    return out


def _dispatch_callback_sync(
    data: str,
    *,
    chat_id: str,
    repo_root: Path,
    store: Path,
    backlog_root: Path,
) -> dict[str, Any]:
    """Pure synchronous callback router (testable without PTB live loop)."""
    _ensure_repo_on_path(repo_root)
    from runtime.hermes import mnf_mcp
    from runtime.ops import chart_renderer, ux_state

    parts = data.split(":")
    if len(parts) < 3 or parts[0] != "invos":
        return {"toast": "알 수 없는 요청", "order_authorized": False}
    action = parts[1]
    arg = parts[2]

    if action == "chart":
        out_png = store / "charts" / "ondemand" / f"{arg}.png"
        c_res = chart_renderer.render_symbol_chart_png(arg, out_png)
        return {
            "toast": "📊 차트 생성 완료",
            "photo_path": c_res.get("path", ""),
            "photo_caption": f"📊 {ux_state.format_symbol_label(arg)} · 60일 캔들 (연구용 · 주문 권한 없음)",
            "order_authorized": False,
        }

    if action == "detail":
        rec = ux_state.get_pending_action(store, arg)
        if not rec or not rec.get("detail_text"):
            return {"toast": "만료된 항목", "reply_html": "⚠️ 해당 상세 근거가 만료됐어요. 다시 질문해 주세요.", "order_authorized": False}
        return {
            "toast": "상세 근거 정리 중…",
            "detail_action": rec,
            "order_authorized": False,
        }

    if action == "draft":
        res = mnf_mcp.prepare_plan_card_tool(arg, store=store)
        if res.get("status") != "ok":
            return {"toast": "초안 생성 실패", "reply_html": f"⚠️ 초안을 만들 수 없어요: {arg}", "order_authorized": False}
        return {
            "toast": "📝 초안 생성 완료",
            "reply_html": res["html_text"],
            "buttons": res.get("inline_buttons") or [],
            "order_authorized": False,
        }

    if action == "freeze_ok":
        res = mnf_mcp.manage_ux_action_tool("confirm_freeze", action_id=arg, store=store)
        if res.get("status") != "ok":
            return {"toast": "만료됨", "reply_html": "⚠️ 초안이 만료됐어요. 다시 요청해 주세요.", "order_authorized": False}
        return {
            "toast": "✅ 계획 동결 완료",
            "edit_append": "\n\n<b>✅ 계획 동결 완료 (무주문 연구 원장 저장)</b>",
            "clear_buttons": True,
            "order_authorized": False,
        }

    if action == "cancel":
        mnf_mcp.manage_ux_action_tool("cancel", action_id=arg, store=store)
        ux_state.clear_active_edit(store, chat_id)
        return {
            "toast": "취소됨",
            "edit_append": "\n\n<i>❌ 취소됨</i>",
            "clear_buttons": True,
            "order_authorized": False,
        }

    if action == "review_ok":
        mode = parts[3] if len(parts) >= 4 else "followed"
        note = "일부 이탈" if mode == "deviation" else "계획 준수"
        res = mnf_mcp.manage_ux_action_tool("confirm_review", action_id=arg, note=note, store=store)
        if res.get("status") != "ok":
            return {"toast": "만료됨", "reply_html": "⚠️ 복기 초안이 만료됐어요.", "order_authorized": False}
        reveal = res.get("outcome_reveal_html") or "<b>🔓 성과 공개 완료</b>"
        return {
            "toast": "✅ 복기 저장 · 성과 공개",
            "reply_html": reveal,
            "edit_append": f"\n\n<b>✅ {note} 확정 · 성과 공개됨</b>",
            "clear_buttons": True,
            "order_authorized": False,
        }

    if action == "edit":
        entry = ux_state.set_active_edit(store, chat_id, arg)
        if entry is None:
            return {"toast": "만료됨", "reply_html": "⚠️ 수정할 초안이 만료됐어요.", "order_authorized": False}
        return {
            "toast": "✏️ 수정 대기",
            "reply_html": "✏️ 수정할 내용을 그냥 편하게 톡으로 보내주세요.\n<i>예: 리스크 1%로 바꿔줘 · 연구자본 2,000만 원으로 · 점심에 추격매수 실수함</i>",
            "order_authorized": False,
        }

    if action in {"alert_ack", "alert_mute", "hold_keep", "hold_trim"}:
        rec = ux_state.get_pending_action(store, arg)
        payload = (rec or {}).get("payload") or {}
        sym = str(payload.get("symbol") or (rec or {}).get("symbol") or "")
        day = str(payload.get("day") or ux_state.now()[:10])
        labels = {
            "alert_ack": "✅ 계획 확인 기록됨",
            "alert_mute": "⏸ 오늘 보류 · 당일 경보 음소거",
            "hold_keep": "🛡 보호 유지 기록됨",
            "hold_trim": "✂️ 축소/청산 검토 기록됨",
        }
        if action == "alert_mute" and sym:
            ux_state.mute_intraday_today(store, day_iso=day, symbol=sym, alert_kind=str(payload.get("kind") or ""))
        ux_state.save_intraday_decision_record(store, day, {"action": action, "symbol": sym, "action_id": arg})
        ux_state.update_pending_action(store, arg, status="confirmed")
        return {
            "toast": labels[action],
            "edit_append": f"\n\n<b>{labels[action]}</b> (주문 권한 없음)",
            "clear_buttons": True,
            "order_authorized": False,
        }

    if action in {"backlog_ok", "backlog_rej"}:
        op = "backlog_accept" if action == "backlog_ok" else "backlog_reject"
        res = mnf_mcp.manage_ux_action_tool(op, backlog_id=arg, store=store, backlog_root=backlog_root)
        label = "🛠 agy 백로그 수락" if action == "backlog_ok" else "🗑 백로그 보류"
        return {
            "toast": label if res.get("status") == "ok" else "처리 실패",
            "edit_append": f"\n\n<b>{label}</b> (코드 자동 수정 없음)",
            "clear_buttons": res.get("status") == "ok",
            "code_edit_authorized": False,
            "order_authorized": False,
        }

    return {"toast": "알 수 없는 버튼", "order_authorized": False}


def register(ctx) -> None:
    repo_root, _user_home = _load_paths()
    profile_dir = _PLUGIN_DIR.parents[1]
    env_path = profile_dir / ".env"
    store = repo_root / ".local" / "daily"
    backlog_root = repo_root / "backlog"
    bot_holder: dict[str, Any] = {}

    def _wire_telegram(app, _adapter) -> None:
        from telegram.ext import CallbackQueryHandler, MessageHandler, filters

        bot_holder["bot"] = getattr(app, "bot", None)

        async def _on_callback(update, _context) -> None:
            query = update.callback_query
            if query is None:
                return
            user_id = getattr(update.effective_user, "id", None)
            chat_id = getattr(update.effective_chat, "id", None)
            allowed = _allowed_chat_ids(env_path)
            if not _is_authorized(user_id, chat_id, allowed):
                return
            data = str(query.data or "")
            await query.answer("처리 중…")
            result = await asyncio.to_thread(
                _dispatch_callback_sync,
                data,
                chat_id=str(chat_id),
                repo_root=repo_root,
                store=store,
                backlog_root=backlog_root,
            )
            if result.get("detail_action"):
                rec = result["detail_action"]
                pending_msg = await app.bot.send_message(
                    chat_id=chat_id,
                    text="🧠 상세 근거를 애널리스트 관점으로 정리 중…",
                )
                explained = await asyncio.to_thread(
                    _explain_detail_with_llm,
                    rec.get("detail_text", ""),
                    rec.get("payload"),
                    env_path=env_path,
                )
                await pending_msg.edit_text(text=explained, parse_mode="HTML")
                return
            if result.get("photo_path") and Path(result["photo_path"]).is_file():
                with Path(result["photo_path"]).open("rb") as fh:
                    await app.bot.send_photo(
                        chat_id=chat_id,
                        photo=fh,
                        caption=result.get("photo_caption", ""),
                    )
            if result.get("reply_html"):
                markup = _make_markup(result.get("buttons") or [])
                await app.bot.send_message(
                    chat_id=chat_id,
                    text=result["reply_html"],
                    parse_mode="HTML",
                    reply_markup=markup,
                )
            if result.get("edit_append") and query.message is not None:
                try:
                    base_txt = query.message.text_html or query.message.text or ""
                    await query.edit_message_text(
                        text=f"{base_txt}{result['edit_append']}",
                        parse_mode="HTML",
                        reply_markup=None if result.get("clear_buttons") else query.message.reply_markup,
                    )
                except Exception as exc:
                    logger.debug("invos-ux edit_message_text skipped: %s", exc)

        class _PendingEditFilter(filters.MessageFilter):
            def filter(self, message) -> bool:
                try:
                    if not message or not getattr(message, "text", None):
                        return False
                    txt = str(message.text).strip()
                    if not txt or txt.startswith("/"):
                        return False
                    uid = getattr(getattr(message, "from_user", None), "id", None)
                    cid = getattr(message, "chat_id", None)
                    if not _is_authorized(uid, cid, _allowed_chat_ids(env_path)):
                        return False
                    _ensure_repo_on_path(repo_root)
                    from runtime.ops import ux_state
                    return ux_state.get_active_edit(store, cid) is not None
                except Exception:
                    return False

        async def _on_edit_reply(update, _context) -> None:
            msg = update.effective_message
            if msg is None or not msg.text:
                return
            cid = str(update.effective_chat.id)
            _ensure_repo_on_path(repo_root)
            from runtime.hermes import mnf_mcp
            from runtime.ops import ux_state

            active = ux_state.get_active_edit(store, cid)
            if not active:
                return
            aid = active["action_id"]
            edits = _parse_edit_text(msg.text)
            res = await asyncio.to_thread(
                mnf_mcp.manage_ux_action_tool,
                "revise_active",
                action_id=aid,
                note=edits.get("note", ""),
                risk_r=edits.get("risk_r"),
                stop_price_krw=edits.get("stop_price_krw"),
                research_capital_krw=edits.get("research_capital_krw"),
                store=store,
            )
            ux_state.clear_active_edit(store, cid)
            if res.get("html_text"):
                await app.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text=res["html_text"],
                    parse_mode="HTML",
                    reply_markup=_make_markup(res.get("inline_buttons") or []),
                )
            elif res.get("status") == "ok":
                await app.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text=f"✅ 메모 반영 완료: {edits.get('note', '')}\n<i>복기 확정 버튼을 눌러 성과를 공개하세요.</i>",
                    parse_mode="HTML",
                )

        app.add_handler(CallbackQueryHandler(_on_callback, pattern=_CALLBACK_PATTERN))
        app.add_handler(MessageHandler(_PendingEditFilter() & filters.TEXT & ~filters.COMMAND, _on_edit_reply))

    def _on_stream_end(**_kwargs) -> None:
        bot = bot_holder.get("bot")
        if bot is None:
            return
        allowed = _allowed_chat_ids(env_path)
        if not allowed:
            return
        _ensure_repo_on_path(repo_root)
        from runtime.ops import ux_state

        queued = ux_state.pop_fresh_reply_ui(store, max_age_seconds=90)
        if not queued or not queued.get("buttons"):
            return
        chat_id = int(sorted(allowed)[0])
        markup = _make_markup(queued["buttons"])
        if markup is None:
            return
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(bot.send_message(chat_id=chat_id, text=queued.get("caption") or "빠른 실행", reply_markup=markup))
        except RuntimeError:
            pass

    ctx.register_telegram_handler(_wire_telegram)
    ctx.register_hook("on_stream_end", _on_stream_end)
