"""Deliver a claimed MNF notice to the approved Telegram personal chat."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler
import uuid

from runtime.ops.delivery import DeliveryQueue
from runtime.ops.gateway import SOCKET, call

DEFAULT_HERMES_ENV = Path.home() / ".hermes" / "profiles" / "invos" / ".env"
_ALLOWED_TELEGRAM_KEYS = frozenset({"TELEGRAM_BOT_TOKEN", "TELEGRAM_HOME_CHANNEL", "TELEGRAM_ALLOWED_USERS"})


def load_hermes_telegram_env(path: Path | None = None) -> dict[str, str]:
    """Load ONLY allowlisted Telegram settings from a private (0600, non-symlink) Hermes .env."""
    target = Path(path) if path is not None else DEFAULT_HERMES_ENV
    if not target.exists() and not target.is_symlink():
        return {}
    if target.is_symlink() or not target.is_file():
        raise ValueError("Hermes .env must be a regular non-symlink file")
    if target.stat().st_mode & 0o077:
        raise ValueError("Hermes .env must have 0600 permissions")
    values: dict[str, str] = {}
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k not in _ALLOWED_TELEGRAM_KEYS:
            continue
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in {"'", '"'}:
            v = v[1:-1]
        values[k] = v
    return values


def _send_telegram_message(
    chat_id: str,
    token: str,
    text: str,
    *,
    parse_mode: str | None = None,
    reply_markup: dict | None = None,
    disable_notification: bool = False,
    opener=None,
) -> tuple[str, dict]:
    if not re.fullmatch(r"[1-9][0-9]{0,19}", chat_id) or not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise ValueError("Telegram delivery credentials are not configured")
    payload: dict = {"chat_id": chat_id, "text": text}
    if parse_mode:
        payload["parse_mode"] = parse_mode
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    if disable_notification:
        payload["disable_notification"] = True
    opener = opener or build_opener(RejectRedirect()).open
    request = Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=json.dumps(payload, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        try:
            response = opener(request, timeout=10)
        except HTTPError as exc:
            response = exc
        with response:
            body = json.loads(response.read(65536))
        if body.get("ok") is True and response.status == 200:
            message_id = body["result"]["message_id"]
            if type(message_id) is not int or message_id < 1 or str(body["result"]["chat"]["id"]) != chat_id:
                return "uncertain", {}
            return "sent", {"status": "sent", "message_id": message_id}
        if body.get("ok") is False and response.status == 429 and body.get("error_code") == 429:
            wait = body.get("parameters", {}).get("retry_after", 60)
            if type(wait) is not int or wait < 1:
                return "uncertain", {}
            return "retry", {"status": "retry", "retry_after": wait}
        if body.get("ok") is False and response.status in {400, 401, 403, 404}:
            return "rejected", {"status": "rejected"}
        return "uncertain", {}
    except (OSError, URLError, ValueError, TypeError, KeyError, AttributeError):
        return "uncertain", {}


def _resolve_telegram_credentials(env_path: Path | None = None) -> tuple[str, str] | None:
    cfg = load_hermes_telegram_env(env_path)
    token = cfg.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = cfg.get("TELEGRAM_HOME_CHANNEL", "").strip()
    if not chat_id:
        allowed = cfg.get("TELEGRAM_ALLOWED_USERS", "")
        chat_id = allowed.split(",", 1)[0].strip() if allowed else ""
    if not token or not chat_id:
        return None
    return token, chat_id


def _build_multipart_form(
    fields: dict[str, str],
    *,
    file_field: str,
    filename: str,
    content: bytes,
    content_type: str = "text/markdown; charset=utf-8",
) -> tuple[bytes, str]:
    boundary = f"----InvOS{uuid.uuid4().hex}"
    safe_name = Path(filename).name.replace('"', "").replace("\r", "").replace("\n", "") or "report.md"
    parts: list[bytes] = []
    for key, value in fields.items():
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{key}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )
    parts.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{file_field}"; filename="{safe_name}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
        + content
        + f"\r\n--{boundary}--\r\n".encode("utf-8")
    )
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _send_telegram_document(
    chat_id: str,
    token: str,
    doc_path: Path,
    caption: str = "",
    *,
    opener=None,
) -> tuple[str, dict]:
    if not re.fullmatch(r"[1-9][0-9]{0,19}", chat_id) or not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise ValueError("Telegram delivery credentials are not configured")
    target = Path(doc_path)
    if target.is_symlink() or not target.is_file():
        return "rejected", {"status": "rejected"}
    content = target.read_bytes()
    if not content or len(content) > 5 * 1024 * 1024:
        return "rejected", {"status": "rejected"}
    cap = caption.strip()
    if "주문 권한 없음" not in cap:
        cap = f"{cap}\n주문 권한 없음".strip() if cap else "주문 권한 없음"
    if len(cap) > 1000:
        cap = cap[:980] + "\n...\n주문 권한 없음"
    body_bytes, content_type = _build_multipart_form(
        {"chat_id": chat_id, "caption": cap},
        file_field="document",
        filename=target.name,
        content=content,
    )
    opener = opener or build_opener(RejectRedirect()).open
    request = Request(
        f"https://api.telegram.org/bot{token}/sendDocument",
        data=body_bytes,
        headers={"Content-Type": content_type},
    )
    try:
        try:
            response = opener(request, timeout=15)
        except HTTPError as exc:
            response = exc
        with response:
            body = json.loads(response.read(65536))
        if body.get("ok") is True and response.status == 200:
            message_id = body["result"]["message_id"]
            if type(message_id) is not int or message_id < 1 or str(body["result"]["chat"]["id"]) != chat_id:
                return "uncertain", {}
            return "sent", {"status": "sent", "message_id": message_id}
        if body.get("ok") is False and response.status == 429 and body.get("error_code") == 429:
            wait = body.get("parameters", {}).get("retry_after", 60)
            if type(wait) is not int or wait < 1:
                return "uncertain", {}
            return "retry", {"status": "retry", "retry_after": wait}
        if body.get("ok") is False and response.status in {400, 401, 403, 404}:
            return "rejected", {"status": "rejected"}
        return "uncertain", {}
    except (OSError, URLError, ValueError, TypeError, KeyError, AttributeError):
        return "uncertain", {}


def _send_telegram_photo(
    chat_id: str,
    token: str,
    photo_path: Path,
    caption: str = "",
    *,
    parse_mode: str | None = None,
    reply_markup: dict | None = None,
    disable_notification: bool = False,
    opener=None,
) -> tuple[str, dict]:
    if not re.fullmatch(r"[1-9][0-9]{0,19}", chat_id) or not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise ValueError("Telegram delivery credentials are not configured")
    target = Path(photo_path)
    if target.is_symlink() or not target.is_file():
        return "rejected", {"status": "rejected"}
    content = target.read_bytes()
    if not content or len(content) > 5 * 1024 * 1024:
        return "rejected", {"status": "rejected"}
    cap = caption.strip()
    if len(cap) > 950:
        cap = cap[:940] + "…"
    fields: dict[str, str] = {"chat_id": chat_id}
    if cap:
        fields["caption"] = cap
    if parse_mode:
        fields["parse_mode"] = parse_mode
    if reply_markup is not None:
        fields["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    if disable_notification:
        fields["disable_notification"] = "true"
    body_bytes, content_type = _build_multipart_form(
        fields,
        file_field="photo",
        filename=target.name,
        content=content,
        content_type="image/png",
    )
    opener = opener or build_opener(RejectRedirect()).open
    request = Request(
        f"https://api.telegram.org/bot{token}/sendPhoto",
        data=body_bytes,
        headers={"Content-Type": content_type},
    )
    try:
        try:
            response = opener(request, timeout=20)
        except HTTPError as exc:
            response = exc
        with response:
            body = json.loads(response.read(65536))
        if body.get("ok") is True and response.status == 200:
            message_id = body["result"]["message_id"]
            if type(message_id) is not int or message_id < 1 or str(body["result"]["chat"]["id"]) != chat_id:
                return "uncertain", {}
            return "sent", {"status": "sent", "message_id": message_id}
        if body.get("ok") is False and response.status == 429 and body.get("error_code") == 429:
            wait = body.get("parameters", {}).get("retry_after", 60)
            if type(wait) is not int or wait < 1:
                return "uncertain", {}
            return "retry", {"status": "retry", "retry_after": wait}
        if body.get("ok") is False and response.status in {400, 401, 403, 404}:
            return "rejected", {"status": "rejected"}
        return "uncertain", {}
    except (OSError, URLError, ValueError, TypeError, KeyError, AttributeError):
        return "uncertain", {}


def send_executive_push(
    store: Path,
    *,
    key: str,
    html_text: str,
    reply_markup: dict | None = None,
    photo_paths: list[Path] | None = None,
    photo_captions: list[str] | None = None,
    disable_notification: bool = False,
    env_path: Path | None = None,
    opener=None,
) -> dict:
    """Send deduplicated HTML summary card + optional Top 1-3 chart PNGs (no .md upload)."""
    creds = _resolve_telegram_credentials(env_path)
    if creds is None:
        return {"summary_status": "not_configured", "photo_statuses": [], "order_authorized": False}
    token, chat_id = creds
    body = html_text.strip()
    if "주문 권한 없음" not in body and "무주문" not in body:
        body += "\n\n<i>주문 권한 없음</i>"
    if len(body) > 3900:
        body = body[:3850] + "\n...\n<i>주문 권한 없음</i>"

    queue = DeliveryQueue(Path(store) / "delivery.sqlite3")
    if queue.status(key) is not None:
        summary_status = "duplicate_skipped"
    else:
        queue.enqueue(key, chat_id, body)
        claimed = queue.claim(chat_id)
        if claimed is None or claimed["id"] != key:
            summary_status = "duplicate_skipped"
        else:
            status, outcome = _send_telegram_message(
                chat_id,
                token,
                claimed["text"],
                parse_mode="HTML",
                reply_markup=reply_markup,
                disable_notification=disable_notification,
                opener=opener,
            )
            if status == "uncertain":
                summary_status = "uncertain"
            else:
                summary_status = queue.finish(chat_id, claimed["id"], claimed["attempt"], **outcome)

    photo_statuses: list[str] = []
    caps = list(photo_captions or [])
    for idx, p in enumerate(photo_paths or []):
        p_path = Path(p)
        if not p_path.is_file() or p_path.is_symlink():
            photo_statuses.append("missing_photo")
            continue
        p_key = f"{key}:photo:{idx}"
        if queue.status(p_key) is not None:
            photo_statuses.append("duplicate_skipped")
            continue
        queue.enqueue(p_key, chat_id, f"[PHOTO] {p_path.name}")
        claimed = queue.claim(chat_id)
        if claimed is None or claimed["id"] != p_key:
            photo_statuses.append("duplicate_skipped")
            continue
        cap = caps[idx] if idx < len(caps) else ""
        status, outcome = _send_telegram_photo(
            chat_id,
            token,
            p_path,
            caption=cap,
            disable_notification=disable_notification,
            opener=opener,
        )
        if status == "uncertain":
            photo_statuses.append("uncertain")
        else:
            photo_statuses.append(queue.finish(chat_id, claimed["id"], claimed["attempt"], **outcome))

    return {
        "summary_status": summary_status,
        "photo_statuses": photo_statuses,
        "order_authorized": False,
    }


def send_daily_summary(
    store: Path,
    *,
    key: str,
    text: str,
    env_path: Path | None = None,
    opener=None,
) -> str:
    """Enqueue & send a deduplicated personal Telegram DM summary (never retries uncertain)."""
    creds = _resolve_telegram_credentials(env_path)
    if creds is None:
        return "not_configured"
    token, chat_id = creds
    body = text.strip()
    if "주문 권한 없음" not in body:
        body += "\n\n주문 권한 없음"
    if len(body) > 3800:
        body = body[:3760] + "\n...\n주문 권한 없음"
    queue = DeliveryQueue(Path(store) / "delivery.sqlite3")
    if queue.status(key) is not None:
        return "duplicate_skipped"
    queue.enqueue(key, chat_id, body)
    claimed = queue.claim(chat_id)
    if claimed is None or claimed["id"] != key:
        return "duplicate_skipped"
    status, outcome = _send_telegram_message(chat_id, token, claimed["text"], opener=opener)
    if status == "uncertain":
        return "uncertain"
    return queue.finish(chat_id, claimed["id"], claimed["attempt"], **outcome)


def send_daily_bundle(
    store: Path,
    *,
    key: str,
    summary_text: str,
    md_report_path: Path | None = None,
    caption: str = "",
    env_path: Path | None = None,
    opener=None,
) -> dict:
    """Send 1-page summary DM plus optional deduplicated Markdown report attachment."""
    summary_status = send_daily_summary(
        store, key=key, text=summary_text, env_path=env_path, opener=opener
    )
    document_status = "skipped_no_document"
    if md_report_path is not None:
        doc_path = Path(md_report_path)
        if not doc_path.is_file() or doc_path.is_symlink():
            document_status = "missing_document"
        else:
            creds = _resolve_telegram_credentials(env_path)
            if creds is None:
                document_status = "not_configured"
            else:
                token, chat_id = creds
                doc_key = f"{key}:doc"
                queue = DeliveryQueue(Path(store) / "delivery.sqlite3")
                if queue.status(doc_key) is not None:
                    document_status = "duplicate_skipped"
                else:
                    queue.enqueue(doc_key, chat_id, f"[DOC] {doc_path.name}")
                    claimed = queue.claim(chat_id)
                    if claimed is None or claimed["id"] != doc_key:
                        document_status = "duplicate_skipped"
                    else:
                        status, outcome = _send_telegram_document(
                            chat_id, token, doc_path, caption=caption, opener=opener
                        )
                        if status == "uncertain":
                            document_status = "uncertain"
                        else:
                            document_status = queue.finish(
                                chat_id, claimed["id"], claimed["attempt"], **outcome
                            )
    return {
        "summary_status": summary_status,
        "document_status": document_status,
        "order_authorized": False,
    }


def send_backlog_alert(
    store: Path,
    ticket: dict,
    *,
    env_path: Path | None = None,
    opener=None,
) -> str:
    """Send immediate deduplicated `[개발백로그]` Telegram alert for a proposed ticket."""
    if not isinstance(ticket, dict) or not isinstance(ticket.get("backlog_id"), str):
        raise ValueError("ticket requires backlog_id")
    affected = ticket.get("affected_files") or []
    affected_str = ", ".join(str(x) for x in affected) if affected else "미지정"
    lessons = ", ".join(str(x) for x in (ticket.get("evidence_lesson_ids") or [])) or "없음"
    text = (
        f"[개발백로그] {ticket['backlog_id']}\n"
        f"심각도: {ticket.get('severity', 'medium')} | 영역: {ticket.get('target_area', 'unknown')}\n"
        f"제목: {ticket.get('title', '')}\n"
        f"대상 파일: {affected_str}\n"
        f"근거 교훈: {lessons}\n"
        f"코드 자동수정 없음 · 주문 권한 없음"
    )
    return send_daily_summary(
        store,
        key=f"backlog:{ticket['backlog_id']}",
        text=text,
        env_path=env_path,
        opener=opener,
    )


class RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def notify(socket_path, chat_id, token, *, opener=None):
    if not re.fullmatch(r"[1-9][0-9]{0,19}", chat_id) or not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise ValueError("Telegram delivery credentials are not configured")
    opener = opener or build_opener(RejectRedirect()).open
    claimed = call(socket_path, {"op": "delivery_claim"})
    if not claimed["ok"]:
        raise RuntimeError("failed to claim a local delivery")
    item = claimed["result"]
    if item is None:
        return "empty"
    if item["chat_id"] != chat_id:
        return "uncertain"
    request = Request(f"https://api.telegram.org/bot{token}/sendMessage",
                      data=json.dumps({"chat_id": chat_id, "text": item["text"]}, ensure_ascii=False).encode(),
                      headers={"Content-Type": "application/json"})
    try:
        try:
            response = opener(request, timeout=10)
        except HTTPError as exc:
            response = exc
        with response:
            body = json.loads(response.read(65536))
        if body.get("ok") is True and response.status == 200:
            message_id = body["result"]["message_id"]
            if type(message_id) is not int or message_id < 1 or str(body["result"]["chat"]["id"]) != chat_id:
                return "uncertain"
            outcome = {"status": "sent", "message_id": message_id}
        elif body.get("ok") is False and response.status == 429 and body.get("error_code") == 429:
            wait = body.get("parameters", {}).get("retry_after", 60)
            if type(wait) is not int or wait < 1:
                return "uncertain"
            outcome = {"status": "retry", "retry_after": wait}
        elif body.get("ok") is False and response.status in {400, 401, 403, 404}:
            outcome = {"status": "rejected"}
        else:
            return "uncertain"
    except (OSError, URLError, ValueError, TypeError, KeyError, AttributeError):
        return "uncertain"
    receipt = call(socket_path, {"op": "delivery_finish", "key": item["id"], "attempt": item["attempt"], **outcome})
    if not receipt["ok"]:
        return "uncertain"
    return receipt["result"]


def main():
    try:
        credential = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "telegram-token"
        status = notify(SOCKET, os.environ["MNF_TELEGRAM_CHAT_ID"], credential.read_text().strip())
    except (OSError, ValueError, RuntimeError, KeyError):
        print("Telegram delivery unavailable")
        return 1
    print(status)
    return int(status in {"rejected", "uncertain"})


if __name__ == "__main__":
    raise SystemExit(main())
