"""Isolated root-owned KIS execution service for Gate D (read-only) and Gate F-dev (<=10,000 KRW).

Security model mirrors `ops/kis_market_service.py`:
- Sealed systemd credential (`/etc/kis-investment-exec/exec.cred`) never leaves the process.
- Private AF_UNIX socket (`/run/kis-investment-exec.sock`, mode 0600, operator UID peercred check).
- Immutable dev-micro-live hard caps:
    * DEV_MAX_ORDER_KRW = 10_000
    * DEV_MAX_QTY = 1
    * DEV_ALLOWED_ORDER_TYPE = "00"
SENSITIVE_PII_KEYS = frozenset({"ctac_tlno", "inqr_ip_addr", "ip_addr", "phone_number"}) (limit only)
    * Requires valid KRX tick, hashkey header, and one-time owner confirmation token.
    * Auto-relocks permanently (`dev-live-lock`) after 1 order/cancel cycle completes.
- Full dependency injection (`transport`) allows 100% offline unit verification.
"""

from __future__ import annotations

import argparse
from base64 import urlsafe_b64encode
from datetime import datetime
from getpass import GetPassWarning, getpass
from hashlib import sha256
import hmac
from http.client import HTTPException, HTTPSConnection
import json
import os
from pathlib import Path
import re
import resource
import secrets
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode
import warnings
from zoneinfo import ZoneInfo

if __package__:
    from research import kis_contract, krx_market_rules
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from research import kis_contract, krx_market_rules

ADDRESS = "/run/kis-investment-exec.sock"
CREDENTIAL = "kis-exec.json"
SEALED_PATH = Path("/etc/kis-investment-exec/exec.cred")
MAX_REQ = 1024
MAX_REPLY = 131072

KIS_LIVE_HOST = "openapi.koreainvestment.com"
KIS_LIVE_PORT = 9443
TOKEN_PATH = "/oauth2/tokenP"
TOKEN_COOLDOWN = 65
CA_FILE = "/etc/ssl/certs/ca-certificates.crt"
SEOUL = ZoneInfo("Asia/Seoul")
HEADER_VALUE = re.compile(r"[\x21-\x7e]{1,8192}")

HASHKEY_PATH = "/uapi/hashkey"
ALLOWED_MODES = frozenset({"account-read-only", "dev-micro-live"})
DEV_MAX_ORDER_KRW = 10_000
DEV_MAX_QTY = 1
DEV_ALLOWED_ORDER_TYPE = "00"
SENSITIVE_PII_KEYS = frozenset({"ctac_tlno", "inqr_ip_addr", "ip_addr", "phone_number"})


class ExecServiceError(ValueError):
    """Bounded safe error message (never leaks credentials or raw broker payloads)."""


class _LiveKISHTTPTransport:
    """Direct TLS KIS transport wired only inside root-owned `serve()`."""

    def __init__(
        self,
        app_key: str,
        app_secret: str,
        state_dir: Path,
        *,
        clock=time.time,
        connection_factory=HTTPSConnection,
    ) -> None:
        from cryptography.fernet import Fernet, InvalidToken

        if not all(isinstance(v, str) and HEADER_VALUE.fullmatch(v) for v in (app_key, app_secret)):
            raise ExecServiceError("invalid credential format")
        self.app_key = app_key
        self.app_secret = app_secret
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.stamp = self.state_dir / "last-token-attempt"
        self.cache = self.state_dir / "token.enc"
        key = sha256(f"investment-os-kis-exec-token-v1\0{app_key}\0{app_secret}".encode()).digest()
        self._cipher = Fernet(urlsafe_b64encode(key))
        self._invalid_token = InvalidToken
        self._clock = clock
        self._connection_factory = connection_factory
        self._token: str | None = None
        self._deadline: float = 0.0
        try:
            cached = json.loads(self._cipher.decrypt(self.cache.read_bytes()))
            self._token = cached["token"]
            self._deadline = float(cached["deadline"])
        except (OSError, InvalidToken, TypeError, ValueError, KeyError):
            self._token, self._deadline = None, 0.0

    def _request_json(
        self,
        stage: str,
        method: str,
        path: str,
        *,
        headers: dict[str, str],
        body: bytes | None = None,
    ) -> dict:
        # Single direct TLS attempt — NEVER retry POST or print raw broker bodies/exceptions.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        try:
            context.load_verify_locations(cafile=CA_FILE)
            conn = self._connection_factory(KIS_LIVE_HOST, KIS_LIVE_PORT, context=context, timeout=12)
            try:
                conn.request(method, path, body=body, headers=headers)
                reply = conn.getresponse()
                if reply.status != 200:
                    raise ExecServiceError(f"{stage}: HTTP {reply.status}")
                data = reply.read(MAX_REPLY + 1)
            finally:
                conn.close()
        except ExecServiceError:
            raise
        except (OSError, HTTPException):
            raise ExecServiceError(f"{stage}: transport or TLS failure") from None
        if len(data) > MAX_REPLY:
            raise ExecServiceError(f"{stage}: response too large")
        try:
            decoded = json.loads(data)
        except (ValueError, RecursionError):
            raise ExecServiceError(f"{stage}: invalid JSON") from None
        if not isinstance(decoded, dict):
            raise ExecServiceError(f"{stage}: unexpected response shape")
        return decoded

    def _ensure_token(self) -> str:
        now = self._clock()
        if self._token is not None and now < self._deadline:
            return self._token
        try:
            last = float(self.stamp.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            last = float("-inf")
        if now - last < TOKEN_COOLDOWN:
            raise ExecServiceError("KIS token issuance cooldown; retry later")
        tmp = self.stamp.with_suffix(".tmp")
        tmp.write_text(str(now), encoding="utf-8")
        tmp.replace(self.stamp)
        common = {"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"}
        payload = json.dumps({
            "grant_type": "client_credentials",
            "appkey": self.app_key,
            "appsecret": self.app_secret,
        }).encode("utf-8")
        reply = self._request_json("token", "POST", TOKEN_PATH, headers=common, body=payload)
        token = reply.get("access_token")
        if not isinstance(token, str) or not HEADER_VALUE.fullmatch(token):
            raise ExecServiceError("token: no valid access token returned")
        ttl = reply.get("expires_in", 86400)
        if isinstance(ttl, str) and ttl.isascii() and ttl.isdigit() and len(ttl) <= 6:
            ttl = int(ttl)
        if type(ttl) is not int or not 66 <= ttl <= 7 * 86400:
            raise ExecServiceError("token: invalid expiry")
        expiry = now + ttl
        expires_at = reply.get("access_token_token_expired")
        if expires_at:
            try:
                reported = datetime.strptime(expires_at, "%Y-%m-%d %H:%M:%S").replace(tzinfo=SEOUL)
                expiry = min(expiry, reported.timestamp())
            except (TypeError, ValueError):
                raise ExecServiceError("token: invalid expiry timestamp") from None
        deadline = expiry - min(60, ttl // 10)
        if deadline <= now:
            raise ExecServiceError("token: already expired")
        ctmp = self.cache.with_suffix(".tmp")
        ctmp.write_bytes(self._cipher.encrypt(json.dumps({"token": token, "deadline": deadline}).encode("utf-8")))
        ctmp.replace(self.cache)
        self._token, self._deadline = token, deadline
        return token

    def __call__(self, req: dict) -> dict:
        method = req.get("method")
        path = req.get("path")
        if method not in {"GET", "POST"} or not isinstance(path, str) or not path.startswith("/"):
            raise ExecServiceError("invalid broker request descriptor")
        if path == HASHKEY_PATH:
            token = self._ensure_token()
            raw_body = json.dumps(req.get("body", {})).encode("utf-8")
            headers = {
                "Content-Type": "application/json",
                "Accept": "text/plain",
                "charset": "UTF-8",
                "authorization": f"Bearer {token}",
                "appkey": self.app_key,
                "appsecret": self.app_secret,
            }
            return self._request_json("hashkey", "POST", HASHKEY_PATH, headers=headers, body=raw_body)
        token = self._ensure_token()
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
            "authorization": f"Bearer {token}",
            "appkey": self.app_key,
            "appsecret": self.app_secret,
            "custtype": "P",
        }
        extra_headers = req.get("headers")
        if isinstance(extra_headers, dict):
            for k, v in extra_headers.items():
                if isinstance(k, str) and isinstance(v, str):
                    headers[k] = v
        if method == "GET":
            params = req.get("params")
            full_path = f"{path}?{urlencode(params)}" if isinstance(params, dict) and params else path
            return self._request_json("exec_get", "GET", full_path, headers=headers)
        raw_body = json.dumps(req.get("body", {})).encode("utf-8")
        return self._request_json("exec_post", "POST", path, headers=headers, body=raw_body)


class ExecService:
    """Isolated Gate D / Gate F-dev socket dispatcher with immutable hard caps."""

    def __init__(
        self,
        app_key: str,
        app_secret: str,
        account_no: str,
        account_prod: str,
        state_dir: Path,
        *,
        mode: str = "account-read-only",
        transport=None,
        cio_confirmation_token_hash: str | None = None,
    ) -> None:
        if mode not in ALLOWED_MODES:
            raise ExecServiceError(f"unsupported exec service mode: {mode}")
        if not (isinstance(app_key, str) and app_key and isinstance(app_secret, str) and app_secret):
            raise ExecServiceError("invalid credential format")
        kis_contract._validate_account(account_no, account_prod)
        self.app_key = app_key
        self.app_secret = app_secret
        self.account_no = account_no
        self.account_prod = account_prod
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.mode = mode
        self._transport = transport
        self._token_hash = cio_confirmation_token_hash
        self._lock_file = self.state_dir / "dev-live-lock"
        self._used_token_file = self.state_dir / "dev-token-used"
        self._cycle_count_file = self.state_dir / "dev-cycle-count"
        self._cursors: dict[str, tuple[str, str, str]] = {}

    def _redact_obj(self, obj: object) -> object:
        if isinstance(obj, str):
            out = obj
            if self.account_no:
                out = out.replace(self.account_no, "[REDACTED_CANO]")
            if self.app_key:
                out = out.replace(self.app_key, "[REDACTED]")
            if self.app_secret:
                out = out.replace(self.app_secret, "[REDACTED]")
            return out
        if isinstance(obj, list):
            return [self._redact_obj(item) for item in obj]
        if isinstance(obj, dict):
            redacted_dict: dict = {}
            for k, v in obj.items():
                if isinstance(k, str) and k.lower() in SENSITIVE_PII_KEYS and isinstance(v, str) and v.strip():
                    redacted_dict[k] = "[REDACTED_PII]"
                else:
                    redacted_dict[k] = self._redact_obj(v)
            return redacted_dict
        return obj

    def _sanitize_response(self, op: str, resp: object) -> dict:
        if not isinstance(resp, dict):
            return {"raw": self._redact_obj(resp)}
        cleaned = dict(resp)
        fk100 = ""
        nk100 = ""
        for k in list(cleaned.keys()):
            lk = k.lower() if isinstance(k, str) else ""
            if lk == "ctx_area_fk100":
                val = cleaned.pop(k)
                if isinstance(val, str):
                    fk100 = val
            elif lk == "ctx_area_nk100":
                val = cleaned.pop(k)
                if isinstance(val, str):
                    nk100 = val
        redacted = self._redact_obj(cleaned)
        assert isinstance(redacted, dict)
        if op in {"balance", "daily_fills"}:
            tr_cont = str(cleaned.get("tr_cont", "")).strip().upper()
            has_cursor = bool(tr_cont in {"F", "M"} or fk100.strip() or nk100.strip())
            if has_cursor:
                if len(self._cursors) >= 32:
                    oldest = next(iter(self._cursors))
                    del self._cursors[oldest]
                cursor_id = f"cur-{secrets.token_hex(8)}"
                self._cursors[cursor_id] = (op, fk100, nk100)
                redacted["page_cursor"] = cursor_id
            else:
                redacted["page_cursor"] = None
        return redacted

    def _resolve_pagination(self, op: str, payload: dict) -> tuple[str, str, str]:
        cursor = payload.get("page_cursor")
        if cursor is not None and cursor != "":
            if not isinstance(cursor, str) or cursor not in self._cursors:
                raise ExecServiceError("invalid or expired page_cursor")
            saved_op, fk100, nk100 = self._cursors[cursor]
            if saved_op != op:
                raise ExecServiceError("invalid or expired page_cursor")
            tr_cont = str(payload.get("tr_cont", "N"))
            return fk100, nk100, tr_cont
        return str(payload.get("fk100", "")), str(payload.get("nk100", "")), str(payload.get("tr_cont", ""))

    def is_dev_live_locked(self) -> bool:
        if self.mode != "dev-micro-live":
            return True
        if self._lock_file.exists():
            return self._lock_file.read_text(encoding="utf-8").strip() != "0"
        return False

    def engage_dev_live_lock(self, reason: str = "auto_relock") -> None:
        tmp = self._lock_file.with_suffix(".tmp")
        tmp.write_text(f"1\n# {reason}\n", encoding="utf-8")
        tmp.replace(self._lock_file)

    def _call(self, req: dict) -> dict:
        if self._transport is None:
            raise ExecServiceError("live HTTP transport is not armed in offline build; owner enrollment required")
        return self._transport(req)

    def _fetch_hashkey(self, body: dict) -> str | None:
        # Per official KIS XLSX 20261201 Sheet 20 & kis_auth.py, hashkey is optional over TLS.
        try:
            resp = self._call({
                "method": "POST",
                "path": HASHKEY_PATH,
                "headers": {"appkey": self.app_key, "appsecret": self.app_secret},
                "body": body,
            })
        except ExecServiceError:
            return None
        hk = resp.get("HASH")
        if not isinstance(hk, str) or not hk.strip():
            return None
        return hk.strip()

    def _verify_one_time_token(self, token: object) -> None:
        if not self._token_hash:
            raise ExecServiceError("no CIO confirmation token hash configured")
        if not isinstance(token, str) or not token.strip():
            raise ExecServiceError("cio_confirmation_token is required")
        if self._used_token_file.exists():
            raise ExecServiceError("cio_confirmation_token already consumed")
        from hashlib import sha256
        got_hash = sha256(token.strip().encode("utf-8")).hexdigest()
        if not hmac.compare_digest(got_hash, self._token_hash):
            raise ExecServiceError("invalid cio_confirmation_token")

    def _mark_token_used_and_relock(self) -> None:
        self._used_token_file.write_text("1\n", encoding="utf-8")
        count = 0
        if self._cycle_count_file.exists():
            try:
                count = int(self._cycle_count_file.read_text(encoding="utf-8").strip())
            except ValueError:
                count = 0
        self._cycle_count_file.write_text(f"{count + 1}\n", encoding="utf-8")
        self.engage_dev_live_lock("cycle_complete_auto_relock")

    def dispatch(self, payload: object) -> dict:
        if not isinstance(payload, dict):
            raise ExecServiceError("invalid request object")
        op = payload.get("op")
        if op == "health":
            return {
                "status": "ok",
                "mode": self.mode,
                "dev_live_locked": self.is_dev_live_locked(),
                "dev_max_order_krw": DEV_MAX_ORDER_KRW,
                "dev_max_qty": DEV_MAX_QTY,
                "order_authorized": False,
            }
        if op == "engage_lock":
            self.engage_dev_live_lock(str(payload.get("reason", "manual_lock")))
            return {
                "status": "ok",
                "dev_live_locked": True,
                "order_authorized": False,
            }
        if op == "balance":
            fk100, nk100, tr_cont = self._resolve_pagination("balance", payload)
            req = kis_contract.build_balance_request(
                self.account_no,
                self.account_prod,
                fk100=fk100,
                nk100=nk100,
                tr_cont=tr_cont,
            )
            resp = self._call(req)
            return {"status": "ok", "op": "balance", "response": self._sanitize_response("balance", resp), "order_authorized": False}
        if op == "daily_fills":
            fk100, nk100, tr_cont = self._resolve_pagination("daily_fills", payload)
            req = kis_contract.build_daily_fills_request(
                self.account_no,
                self.account_prod,
                start_date=str(payload.get("start_date", "")),
                end_date=str(payload.get("end_date", "")),
                fk100=fk100,
                nk100=nk100,
                tr_cont=tr_cont,
            )
            resp = self._call(req)
            return {"status": "ok", "op": "daily_fills", "response": self._sanitize_response("daily_fills", resp), "order_authorized": False}

        if op in {"dev_order_cash", "dev_cancel_order"}:
            if self.mode != "dev-micro-live":
                raise ExecServiceError("order operations disabled in account-read-only mode (Gate D)")
            if self.is_dev_live_locked():
                raise ExecServiceError("dev-micro-live is locked (auto-relock active)")
            self._verify_one_time_token(payload.get("cio_confirmation_token"))

            if op == "dev_order_cash":
                qty = payload.get("quantity")
                px = payload.get("price_krw")
                ord_type = str(payload.get("order_type", DEV_ALLOWED_ORDER_TYPE))
                inst_type = str(payload.get("instrument_type", "stock"))
                if ord_type != DEV_ALLOWED_ORDER_TYPE:
                    raise ExecServiceError("dev-micro-live permits limit orders ('00') only")
                if type(qty) is not int or not (1 <= qty <= DEV_MAX_QTY):
                    raise ExecServiceError(f"dev-micro-live quantity must be 1..{DEV_MAX_QTY}")
                if type(px) is not int or px <= 0:
                    raise ExecServiceError("price_krw must be a positive integer")
                if qty * px > DEV_MAX_ORDER_KRW:
                    raise ExecServiceError(f"dev-micro-live notional exceeds {DEV_MAX_ORDER_KRW} KRW cap")
                if not krx_market_rules.is_valid_krx_tick(px, instrument_type=inst_type):
                    raise ExecServiceError(f"invalid_krx_tick:{px}")
                req = kis_contract.build_cash_order_request(
                    self.account_no,
                    self.account_prod,
                    side=str(payload.get("side", "")),
                    symbol=str(payload.get("symbol", "")),
                    quantity=qty,
                    price_krw=px,
                    order_type=DEV_ALLOWED_ORDER_TYPE,
                    enforce_krx_tick=True,
                    enforce_limit_only=True,
                    instrument_type=inst_type,
                )
                hk = self._fetch_hashkey(req["body"])
                if hk is not None:
                    req["headers"]["hashkey"] = hk
                resp = self._call(req)
                self._mark_token_used_and_relock()
                return {
                    "status": "ok",
                    "op": op,
                    "dev_live_locked": True,
                    "hashkey_used": hk is not None,
                    "response": self._sanitize_response(op, resp),
                    "order_authorized": False,
                }

            qty = payload.get("quantity")
            if type(qty) is not int or not (1 <= qty <= DEV_MAX_QTY):
                raise ExecServiceError(f"dev-micro-live cancel quantity must be 1..{DEV_MAX_QTY}")
            req = kis_contract.build_cancel_request(
                self.account_no,
                self.account_prod,
                org_branch=str(payload.get("org_branch", "")),
                org_order_no=str(payload.get("org_order_no", "")),
                quantity=qty,
            )
            hk = self._fetch_hashkey(req["body"])
            if hk is not None:
                req["headers"]["hashkey"] = hk
            resp = self._call(req)
            self._mark_token_used_and_relock()
            return {
                "status": "ok",
                "op": op,
                "dev_live_locked": True,
                "hashkey_used": hk is not None,
                "response": self._sanitize_response(op, resp),
                "order_authorized": False,
            }

        raise ExecServiceError(f"unsupported op: {op}")

    def handle(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(2)
            with conn.makefile("rb") as reader:
                raw = reader.readline(MAX_REQ + 1)
            if len(raw) > MAX_REQ or not raw.endswith(b"\n"):
                raise ExecServiceError("invalid request size or framing")
            response = self.dispatch(json.loads(raw))
        except (ExecServiceError, kis_contract.ContractViolationError) as exc:
            response = {"status": "error", "error": str(exc), "order_authorized": False}
        except (ValueError, OSError, RecursionError):
            response = {"status": "error", "error": "exec request unavailable", "order_authorized": False}
        try:
            conn.sendall(json.dumps(response, separators=(",", ":")).encode() + b"\n")
        except OSError:
            pass


def request(address: str, payload: dict) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(20)
        conn.connect(address)
        conn.sendall(json.dumps(payload, separators=(",", ":")).encode() + b"\n")
        with conn.makefile("rb") as reader:
            raw = reader.readline(MAX_REPLY + 1)
    if len(raw) > MAX_REPLY or not raw.endswith(b"\n"):
        raise ValueError("invalid exec reply")
    return json.loads(raw)


def serve() -> None:
    uid = int(os.environ["KIS_OPERATOR_UID"])
    if int(os.environ.get("LISTEN_PID", "0")) != os.getpid() or os.environ.get("LISTEN_FDS") != "1":
        raise RuntimeError("service requires its system socket")
    credential = Path(os.environ["CREDENTIALS_DIRECTORY"]) / CREDENTIAL
    with credential.open("rb") as fh:
        data = json.loads(fh.read(32768))
    state_dir = Path(os.environ["STATE_DIRECTORY"])
    transport = _LiveKISHTTPTransport(data["appkey"], data["appsecret"], state_dir)
    svc = ExecService(
        data["appkey"],
        data["appsecret"],
        data["cano"],
        data["acnt_prdt_cd"],
        state_dir,
        mode=data.get("mode", "account-read-only"),
        transport=transport,
        cio_confirmation_token_hash=data.get("cio_confirmation_token_hash"),
    )
    with socket.socket(fileno=3) as server:
        while True:
            conn, _ = server.accept()
            with conn:
                peer = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if peer[1] == uid:
                    svc.handle(conn)


def enroll(mode: str) -> None:
    if mode not in ALLOWED_MODES:
        raise ExecServiceError(f"unsupported mode: {mode}")
    if os.geteuid() != 0 or not all(s.isatty() for s in (sys.stdin, sys.stdout, sys.stderr)):
        raise ExecServiceError("enroll from your private WSL terminal with sudo")
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        app_key = getpass("KIS APP KEY (hidden): ")
        app_secret = getpass("KIS APP SECRET (hidden): ")
        cano = getpass("KIS CANO 8-digit (hidden): ")
        acnt_prod = getpass("KIS ACNT_PRDT_CD 2-digit (hidden): ")
    kis_contract._validate_account(cano, acnt_prod)
    payload_obj: dict = {
        "appkey": app_key,
        "appsecret": app_secret,
        "cano": cano,
        "acnt_prdt_cd": acnt_prod,
        "mode": mode,
    }
    one_time_token = None
    if mode == "dev-micro-live":
        one_time_token = secrets.token_urlsafe(18)
        payload_obj["cio_confirmation_token_hash"] = sha256(one_time_token.encode("utf-8")).hexdigest()
    payload = json.dumps(payload_obj).encode()
    with tempfile.TemporaryDirectory(prefix="enroll-", dir=SEALED_PATH.parent) as d:
        target = Path(d) / "exec.cred"
        done = subprocess.run(
            ["/usr/bin/systemd-creds", "encrypt", "--with-key=host", f"--name={CREDENTIAL}", "-", str(target)],
            input=payload,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
        )
        if done.returncode:
            raise ExecServiceError("systemd credential encryption failed")
        target.chmod(0o600)
        target.replace(SEALED_PATH)
    print(f"KIS exec credential encrypted (mode={mode}); no live API request made.")
    if one_time_token is not None:
        print("ONE-TIME CIO CONFIRMATION TOKEN (save securely; shown ONCE; auto-relocks after 1 cycle):")
        print(one_time_token)


def set_mode(
    mode: str,
    *,
    sealed_path: Path = SEALED_PATH,
    state_dir: Path = Path("/var/lib/kis-investment-exec"),
) -> str | None:
    """Switch exec mode while preserving sealed KIS credentials (no re-entry)."""
    if mode not in ALLOWED_MODES:
        raise ExecServiceError(f"unsupported mode: {mode}")
    if os.geteuid() != 0:
        raise ExecServiceError("run set-mode from your private WSL terminal with sudo")
    target_cred = Path(sealed_path)
    if not target_cred.is_file():
        raise ExecServiceError("no existing sealed exec credential found; run enroll first")
    dec = subprocess.run(
        ["/usr/bin/systemd-creds", "decrypt", f"--name={CREDENTIAL}", str(target_cred), "-"],
        capture_output=True,
        timeout=20,
    )
    if dec.returncode or not dec.stdout:
        raise ExecServiceError("systemd credential decryption failed")
    try:
        data = json.loads(dec.stdout)
    except (ValueError, TypeError):
        raise ExecServiceError("existing exec credential payload is invalid") from None
    if not isinstance(data, dict):
        raise ExecServiceError("existing exec credential payload is invalid")
    for req_key in ("appkey", "appsecret", "cano", "acnt_prdt_cd"):
        if not isinstance(data.get(req_key), str) or not data[req_key]:
            raise ExecServiceError("existing exec credential is incomplete")

    data["mode"] = mode
    one_time_token = None
    if mode == "dev-micro-live":
        one_time_token = secrets.token_urlsafe(18)
        data["cio_confirmation_token_hash"] = sha256(one_time_token.encode("utf-8")).hexdigest()
        sdir = Path(state_dir)
        if sdir.is_dir():
            for name in ("dev-live-lock", "dev-token-used"):
                p = sdir / name
                if p.exists() or p.is_symlink():
                    p.unlink(missing_ok=True)
    else:
        data.pop("cio_confirmation_token_hash", None)

    new_payload = json.dumps(data).encode("utf-8")
    with tempfile.TemporaryDirectory(prefix="setmode-", dir=target_cred.parent) as d:
        tmp_out = Path(d) / "exec.cred"
        enc = subprocess.run(
            ["/usr/bin/systemd-creds", "encrypt", "--with-key=host", f"--name={CREDENTIAL}", "-", str(tmp_out)],
            input=new_payload,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
        )
        if enc.returncode:
            raise ExecServiceError("systemd credential encryption failed")
        tmp_out.chmod(0o600)
        tmp_out.replace(target_cred)

    print(f"KIS exec mode updated to {mode} (credentials preserved); restart service to apply.")
    if one_time_token is not None:
        print("ONE-TIME CIO CONFIRMATION TOKEN (save securely; shown ONCE; auto-relocks after 1 cycle):")
        print(one_time_token)
    return one_time_token


def main() -> int:
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "op",
        choices=("serve", "enroll", "set-mode", "health", "balance", "daily-fills", "dev-order", "dev-cancel", "lock"),
    )
    p.add_argument("--mode", choices=sorted(ALLOWED_MODES), default="account-read-only")
    p.add_argument("--start-date", default="")
    p.add_argument("--end-date", default="")
    p.add_argument("--page-cursor", default="")
    p.add_argument("--side", choices=("buy", "sell"), default="buy")
    p.add_argument("--symbol", default="")
    p.add_argument("--qty", type=int, default=1)
    p.add_argument("--price", type=int, default=0)
    p.add_argument("--instrument-type", default="stock")
    p.add_argument("--org-branch", default="")
    p.add_argument("--org-order-no", default="")
    args = p.parse_args()
    try:
        if args.op == "serve":
            serve()
        elif args.op == "enroll":
            enroll(args.mode)
        elif args.op == "set-mode":
            set_mode(args.mode)
        elif args.op == "health":
            print(json.dumps(request(ADDRESS, {"op": "health"}), ensure_ascii=False))
        elif args.op == "balance":
            req_bal: dict = {"op": "balance"}
            if args.page_cursor:
                req_bal["page_cursor"] = args.page_cursor
            print(json.dumps(request(ADDRESS, req_bal), ensure_ascii=False))
        elif args.op == "daily-fills":
            req_fills: dict = {
                "op": "daily_fills",
                "start_date": args.start_date,
                "end_date": args.end_date,
            }
            if args.page_cursor:
                req_fills["page_cursor"] = args.page_cursor
            print(json.dumps(request(ADDRESS, req_fills), ensure_ascii=False))
        elif args.op == "lock":
            print(json.dumps(request(ADDRESS, {"op": "engage_lock", "reason": "owner_cli_lock"}), ensure_ascii=False))
        elif args.op in {"dev-order", "dev-cancel"}:
            if not all(s.isatty() for s in (sys.stdin, sys.stdout, sys.stderr)):
                raise ExecServiceError("run dev-order/dev-cancel interactively in your private terminal")
            with warnings.catch_warnings():
                warnings.simplefilter("error", GetPassWarning)
                token = getpass("One-time CIO confirmation token (hidden): ")
            if args.op == "dev-order":
                req_payload = {
                    "op": "dev_order_cash",
                    "side": args.side,
                    "symbol": args.symbol,
                    "quantity": args.qty,
                    "price_krw": args.price,
                    "order_type": DEV_ALLOWED_ORDER_TYPE,
                    "instrument_type": args.instrument_type,
                    "cio_confirmation_token": token,
                }
            else:
                req_payload = {
                    "op": "dev_cancel_order",
                    "org_branch": args.org_branch,
                    "org_order_no": args.org_order_no,
                    "quantity": args.qty,
                    "cio_confirmation_token": token,
                }
            print(json.dumps(request(ADDRESS, req_payload), ensure_ascii=False))
    except (ExecServiceError, kis_contract.ContractViolationError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError, KeyError, EOFError, KeyboardInterrupt, GetPassWarning, subprocess.TimeoutExpired):
        print("KIS exec service unavailable or enrollment canceled.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
