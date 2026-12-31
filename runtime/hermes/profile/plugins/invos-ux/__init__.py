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
_GEMINI_MODELS = ("gemini-4-neon", "gemini-4-hydrogen", "gemini-3.8-flash")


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


def _markdown_to_telegram_html(md_text: str) -> str:
    """Convert subset of Markdown (headers, bold, inline code, blockquotes, bullets) safely to Telegram HTML."""
    out_lines: list[str] = []
    quote_buf: list[str] = []

    def _inline(s: str) -> str:
        esc = html.escape(s, quote=False)
        esc = re.sub(r"`([^`]+)`", r"<code>\1</code>", esc)
        esc = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", esc)
        return esc

    def _flush_quote() -> None:
        if quote_buf:
            out_lines.append("<blockquote>" + "\n".join(_inline(q) for q in quote_buf) + "</blockquote>")
            quote_buf.clear()

    for raw in str(md_text or "").splitlines():
        line = raw.rstrip()
        if line.startswith(">"):
            quote_buf.append(line.lstrip("> ").strip())
            continue
        _flush_quote()
        if not line.strip():
            out_lines.append("")
            continue
        if re.match(r"^#{1,3}\s+", line):
            title = re.sub(r"^#{1,3}\s+", "", line).strip()
            out_lines.append(f"<b>▸ {_inline(title)}</b>")
        elif re.match(r"^[-*•]\s+", line):
            body = re.sub(r"^[-*•]\s+", "", line).strip()
            out_lines.append(f"• {_inline(body)}")
        else:
            out_lines.append(_inline(line))
    _flush_quote()
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip()


def _sanitize_md_filename(raw: str, fallback: str) -> str:
    """Sanitize a suggested Markdown attachment filename (prevents path traversal)."""
    cleaned = str(raw or "").strip().replace("\\", "/").split("/")[-1]
    cleaned = cleaned.replace("..", "")
    cleaned = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]+", "_", cleaned).strip(" ._")
    if not cleaned:
        return fallback
    if not cleaned.lower().endswith(".md"):
        cleaned = f"{cleaned}.md"
    if len(cleaned) > 80:
        stem = cleaned[:-3][:77].rstrip("._- ")
        cleaned = f"{stem}.md" if stem else fallback
    return cleaned


def _explain_detail_with_llm(
    detail_text: str,
    payload: dict[str, Any] | None = None,
    *,
    env_path: Path,
    opener=None,
) -> dict[str, str]:
    """Generate both concise chat summary HTML and full Markdown `.md` analyst report.

    Strictly grounded in `detail_text` / `detail_markdown`. Falls back cleanly on any failure.
    Never logs or exposes API keys.
    """
    p = dict(payload or {})
    day = str(p.get("day") or "latest")
    base_md = str(p.get("detail_markdown") or "").strip()
    plain_facts = base_md or re.sub(r"<[^>]+>", "", str(detail_text or "")).strip()
    filename = _sanitize_md_filename(
        str(p.get("report_filename") or ""),
        f"InvestmentOS_리서치리포트_{day}.md",
    )
    report_title = str(p.get("report_title") or f"모닝 리서치 핵심 요약 ({day})").strip()

    def _fallback() -> dict[str, str]:
        fallback_md = (
            base_md
            if base_md
            else f"# {report_title}\n\n{plain_facts}\n\n> 주문 권한 없음 (`order_authorized: false`)\n"
        )
        # Render concise executive bullets extracted from Section 1 of the institutional report
        if base_md:
            short_lines: list[str] = [f"<b>▸ {html.escape(report_title)}</b>", ""]
            in_exec = False
            bullet_count = 0
            quote_line = ""
            for ln in base_md.splitlines():
                s = ln.strip()
                if s.startswith("## 1."):
                    in_exec = True
                    continue
                if in_exec and (s.startswith("### ") or s.startswith("## ") or s == "---"):
                    break
                if in_exec and re.match(r"^[-*•]\s+", s) and bullet_count < 8:
                    short_lines.append("• " + _markdown_to_telegram_html(re.sub(r"^[-*•]\s+", "", s)))
                    bullet_count += 1
                elif in_exec and s.startswith("> ") and not quote_line:
                    quote_line = s
            if quote_line:
                short_lines.extend(["", _markdown_to_telegram_html(quote_line)])
            short_lines.extend([
                "",
                "<blockquote>📎 전체 정량 표 · 체크리스트 · 감사 추적은 첨부 마크다운(.md) 리포트에서 확인하세요.</blockquote>",
                "<i>주문 권한 없음 (order_authorized: false)</i>",
            ])
            chat = "\n".join(short_lines)
        else:
            chat = (
                f"<b>▸ {html.escape(report_title)}</b>\n\n"
                f"{detail_text}\n\n"
                "<blockquote>📎 전체 내용은 첨부 마크다운(.md) 리포트를 확인하세요.</blockquote>\n"
                "<i>주문 권한 없음 (order_authorized: false)</i>"
            )
        return {"chat_html": chat, "full_markdown": fallback_md, "filename": filename}

    api_key = _load_gemini_key(env_path)
    if not api_key or not plain_facts:
        return _fallback()

    prompt = (
        "너는 한국 주식 스윙매매 전담 애널리스트(Co-CIO)다.\n"
        "아래 [고정 사실 근거]만 사용해 깔끔한 **마크다운(.md)** 형식의 상세 해설 리포트를 작성하라.\n"
        "절대 규칙:\n"
        "- 주어진 숫자·종목·사실 밖의 뉴스나 가격을 절대 지어내지 마라.\n"
        "- 2줄 이상의 뭉친 문단은 금지한다. 모든 섹션은 짧은 불릿(1줄 이내)과 **볼드 키워드**로 정리하라.\n"
        "- 반드시 아래 3개 섹션 헤더를 정확히 사용하라:\n"
        "## 핵심 3줄 요약\n"
        "(정확히 불릿 3개, 각 1줄)\n\n"
        "## 시장 국면 & 종목 선정 이유\n"
        "(짧은 불릿 3~5개, 영문 코드는 쉬운 한글로 풀이)\n\n"
        "## 리스크 · 반증 · 무효화 조건\n"
        "(짧은 불릿 2~3개 + 마지막 줄에 '> 주의: ...' 인용구 1줄)\n\n"
        "- '매수하세요' 같은 지시 대신 검토 관점으로 써라.\n\n"
        f"[고정 사실 근거]\n{plain_facts[:3500]}"
    )
    body = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "maxOutputTokens": 4096,
                "thinkingConfig": {"thinkingLevel": "LOW"},
            },
        },
        ensure_ascii=False,
    ).encode("utf-8")

    do_open = opener or urlopen
    for model in _GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        req = Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with do_open(req, timeout=20) as resp:
                data = json.loads(resp.read(131072).decode("utf-8"))
            cands = data.get("candidates") or []
            if not cands:
                continue
            cand0 = cands[0]
            if cand0.get("finishReason") == "MAX_TOKENS":
                continue
            parts = ((cand0.get("content") or {}).get("parts")) or []
            md_prose = "".join(str(x.get("text") or "") for x in parts if not x.get("thought")).strip()
            if len(md_prose) >= 60:
                # Extract concise section (핵심 3줄 요약 + quote) for clean phone chat message
                short_md = md_prose
                m_sum = re.search(r"(##\s*핵심 3줄 요약[\s\S]*?)(?=\n##\s+시장|\Z)", md_prose)
                m_quote = re.findall(r"^>.*$", md_prose, flags=re.MULTILINE)
                if m_sum:
                    short_md = m_sum.group(1).strip()
                    if m_quote:
                        short_md += "\n\n" + m_quote[-1]
                chat_html = (
                    f"{_markdown_to_telegram_html(short_md)}\n\n"
                    "📎 <i>전체 해설·정량 표는 첨부 마크다운(.md) 리포트에서 확인하세요.</i>\n"
                    "<i>주문 권한 없음 (order_authorized: false)</i>"
                )
                full_md = (
                    f"# {report_title}\n\n"
                    f"{md_prose}\n\n"
                    "---\n\n"
                    f"{base_md if base_md else plain_facts}\n"
                )
                return {"chat_html": chat_html, "full_markdown": full_md, "filename": filename}
        except (HTTPError, URLError, OSError, ValueError, KeyError, IndexError, TypeError):
            continue
    return _fallback()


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
    env_path: Path | None = None,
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
            "buttons": [[
                {"text": "🧪 VTS 모의주문 승인", "callback_data": f"invos:vts_order:{arg}"},
                {"text": "🛑 VTS 킬스위치", "callback_data": "invos:vts_kill:global"},
            ]],
            "reply_html": "<b>🧪 VTS 모의투자 실행 옵션</b>\n<i>실거래 호스트는 영구 차단되어 있습니다. 모의주문 실행 시에만 아래 버튼을 눌러주세요.</i>",
            "clear_buttons": True,
            "order_authorized": False,
        }

    if action == "vts_order":
        from datetime import datetime, timedelta
        from hashlib import sha256
        import secrets
        from runtime.broker import kis_exec_mcp
        from runtime.core import ledger as approval_ledger

        rec = ux_state.get_pending_action(store, arg)
        if not rec or rec.get("kind") != "plan_freeze":
            return {"toast": "만료됨", "reply_html": "⚠️ 동결된 계획이 만료됐거나 찾을 수 없습니다.", "order_authorized": False}
        payload = dict(rec.get("payload") or {})
        symbol = str(payload.get("symbol") or rec.get("symbol") or "").strip()
        if not re.fullmatch(r"\d{6}", symbol):
            return {
                "toast": "종목코드 오류",
                "reply_html": f"⚠️ 유효하지 않은 종목코드입니다: <code>{html.escape(symbol)}</code>",
                "order_authorized": False,
            }
        limit_price = int(payload.get("entry_cap_krw") or payload.get("close_krw") or 0)
        if limit_price <= 0:
            return {
                "toast": "가격 정보 없음",
                "reply_html": "⚠️ 유효한 진입 상한가 정보가 없어 VTS 모의주문을 차단했습니다.",
                "order_authorized": False,
            }
        raw_stop = int(payload.get("stop_price_krw") or round(limit_price * 0.95))
        stop_loss = max(1, min(raw_stop, limit_price - 1))
        raw_tp = int(payload.get("target_price_krw") or round(limit_price * 1.10))
        take_profit = max(limit_price + 1, raw_tp)
        qty = max(1, int(payload.get("research_qty") or 1))
        at_iso = ux_state.now()
        at_dt = datetime.fromisoformat(at_iso)
        expires_iso = (at_dt + timedelta(hours=8)).isoformat()
        plan_sha = sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()

        vts_dir = repo_root / ".local" / "vts"
        vts_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        key_file = vts_dir / "ledger.key"
        if not key_file.is_file():
            key_file.write_bytes(secrets.token_bytes(32))
            key_file.chmod(0o600)
        secret_key = key_file.read_bytes()
        ledger_db = vts_dir / "approval_ledger.sqlite3"
        approval_ledger.init_ledger(ledger_db)

        draft = approval_ledger.create_draft(
            ledger_db,
            {
                "scenario_id": str(payload.get("scenario_id") or f"tg-{arg}"),
                "version": "1",
                "plan_sha256": plan_sha,
                "symbol": symbol,
                "side": "buy",
                "entry_day": at_iso[:10],
                "max_quantity": qty,
                "limit_price": str(limit_price),
                "stop_loss": str(stop_loss),
                "take_profit": str(take_profit),
                "expires_at": expires_iso,
            },
            at=at_iso,
        )
        approval_ledger.validate_draft(ledger_db, draft["approval_id"], at=at_iso)
        approval_ledger.sign_approval(
            ledger_db, draft["approval_id"], secret_key, approved_by="cio_telegram", at=at_iso
        )

        env_file = Path(env_path) if env_path is not None else (_PLUGIN_DIR.parents[1] / ".env")
        executor = kis_exec_mcp.VTSPaperExecutor(
            env_path=env_file, approval_db=ledger_db, approval_secret=secret_key
        )
        ctrl = kis_exec_mcp.NarrowExecutionController(ledger_db, secret_key, executor)
        res = ctrl.submit_approved_intent(draft["approval_id"], plan_sha, f"tg:{arg}", at=at_iso)
        status = str(res.get("status") or "")
        reason = str(res.get("reason") or "")
        if status == "vts_credentials_not_configured":
            return {
                "toast": "VTS 키 미설정",
                "reply_html": (
                    "<b>⚠️ KIS VTS 모의투자 키 미설정</b>\n"
                    "실거래 키와 분리된 모의투자 키를 프로필 <code>.env</code>(0600)에 추가해 주세요:\n"
                    "<code>KIS_VTS_APP_KEY</code> · <code>KIS_VTS_APP_SECRET</code> · <code>KIS_VTS_CANO</code>\n"
                    "<i>실거래 호스트는 영구 차단 유지 (live_order_authorized: false)</i>"
                ),
                "status": status,
                "order_authorized": False,
            }
        if status == "rejected_by_approval_gate" or status == "rejected_by_narrow_mcp":
            return {
                "toast": "🛑 VTS 주문 차단",
                "reply_html": (
                    f"<b>🛑 VTS 모의주문 차단</b>\n"
                    f"상태: <code>{html.escape(status)}</code>\n"
                    f"사유: <code>{html.escape(reason)}</code>\n"
                    f"종목: <code>{html.escape(symbol)}</code>\n"
                    "<i>실거래 호스트는 영구 차단 유지 (live_order_authorized: false)</i>"
                ),
                "status": status,
                "reason": reason,
                "edit_append": f"\n\n<b>🛑 VTS 차단: {html.escape(reason or status)}</b>",
                "clear_buttons": True,
                "order_authorized": False,
            }
        return {
            "toast": "VTS 모의주문 처리",
            "reply_html": (
                f"<b>🧪 VTS 모의주문 결과</b>\n"
                f"상태: <code>{html.escape(status)}</code>\n"
                f"종목: <code>{html.escape(symbol)}</code> · 주문번호: <code>{html.escape(str(res.get('order_no') or '-'))}</code>\n"
                "<i>모의투자 호스트 전용 (live_order_authorized: false)</i>"
            ),
            "status": status,
            "reason": reason,
            "edit_append": f"\n\n<b>🧪 VTS 처리: {html.escape(status)}</b>",
            "clear_buttons": True,
            "order_authorized": False,
        }

    if action == "vts_kill":
        import secrets
        from runtime.core import ledger as approval_ledger

        vts_dir = repo_root / ".local" / "vts"
        vts_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        key_file = vts_dir / "ledger.key"
        if not key_file.is_file():
            key_file.write_bytes(secrets.token_bytes(32))
            key_file.chmod(0o600)
        ledger_db = vts_dir / "approval_ledger.sqlite3"
        approval_ledger.init_ledger(ledger_db)
        approval_ledger.engage_kill_switch(ledger_db, scope="global", reason="cio_telegram_vts_kill", actor="cio_telegram", at=ux_state.now())
        return {
            "toast": "🛑 VTS 킬스위치 발동",
            "reply_html": "<b>🛑 VTS 전역 킬스위치 발동 완료</b>\n모든 모의투자 신규 주문이 차단되었습니다.",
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
        rev_day = str(res.get("day") or "latest")
        return {
            "toast": "✅ 복기 저장 · 성과 공개",
            "reply_html": reveal,
            "reveal_action_id": arg,
            "reveal_markdown": res.get("outcome_reveal_markdown") or "",
            "reveal_filename": _sanitize_md_filename(f"InvestmentOS_장후성과공개_{rev_day}.md", "InvestmentOS_장후성과공개.md"),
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
                    text="🧠 상세 근거 마크다운 리포트 작성 중…",
                )
                pack = await asyncio.to_thread(
                    _explain_detail_with_llm,
                    rec.get("detail_text", ""),
                    rec.get("payload"),
                    env_path=env_path,
                )
                await pending_msg.edit_text(text=pack["chat_html"], parse_mode="HTML")
                rep_day = str((rec.get("payload") or {}).get("day") or "latest")
                md_path = store / "reports" / rep_day / f"detail_{rec['action_id']}.md"
                md_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                md_path.write_text(pack["full_markdown"], encoding="utf-8")
                with md_path.open("rb") as fh:
                    await app.bot.send_document(
                        chat_id=chat_id,
                        document=fh,
                        filename=pack.get("filename", f"detail_{rep_day}.md"),
                        caption="📄 상세 근거 마크다운 리포트 · 주문 권한 없음",
                    )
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
            if result.get("reveal_markdown"):
                rev_aid = _sanitize_md_filename(str(result.get("reveal_action_id") or "latest"), "latest.md")[:-3]
                rev_path = store / "reports" / "reveal" / f"{rev_aid}.md"
                rev_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                rev_path.write_text(str(result["reveal_markdown"]), encoding="utf-8")
                with rev_path.open("rb") as fh:
                    await app.bot.send_document(
                        chat_id=chat_id,
                        document=fh,
                        filename=result.get("reveal_filename", "InvestmentOS_장후성과공개.md"),
                        caption="📄 장후 성과 공개 마크다운 리포트 · 주문 권한 없음",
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
