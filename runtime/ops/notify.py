"""Deliver a claimed MNF notice to the approved Telegram personal chat."""

import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler

from runtime.ops.gateway import SOCKET, call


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
