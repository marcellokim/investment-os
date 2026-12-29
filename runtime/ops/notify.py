"""Deliver a claimed MNF notice to the approved Telegram personal chat."""

import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler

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


def _send_telegram_message(chat_id: str, token: str, text: str, *, opener=None) -> tuple[str, dict]:
    if not re.fullmatch(r"[1-9][0-9]{0,19}", chat_id) or not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise ValueError("Telegram delivery credentials are not configured")
    opener = opener or build_opener(RejectRedirect()).open
    request = Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=json.dumps({"chat_id": chat_id, "text": text}, ensure_ascii=False).encode(),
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


def send_daily_summary(
    store: Path,
    *,
    key: str,
    text: str,
    env_path: Path | None = None,
    opener=None,
) -> str:
    """Enqueue & send a deduplicated personal Telegram DM summary (never retries uncertain)."""
    cfg = load_hermes_telegram_env(env_path)
    token = cfg.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = cfg.get("TELEGRAM_HOME_CHANNEL", "").strip()
    if not chat_id:
        allowed = cfg.get("TELEGRAM_ALLOWED_USERS", "")
        chat_id = allowed.split(",", 1)[0].strip() if allowed else ""
    if not token or not chat_id:
        return "not_configured"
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
