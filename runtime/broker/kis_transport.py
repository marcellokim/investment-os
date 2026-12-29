"""Shared KIS TLS transport, rate limiting, Fernet token cache, and PII scrubbing.

Used by both `kis_market_service` and `kis_exec_service`.
Depends only on Python 3.12 stdlib + `cryptography` (lazily imported in `FernetTokenCache`).
"""

from __future__ import annotations

from base64 import urlsafe_b64encode
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
import ssl
import time

from runtime.core.common import SEOUL

KIS_LIVE_HOST = "openapi.koreainvestment.com"
KIS_LIVE_PORT = 9443
TOKEN_PATH = "/oauth2/tokenP"
TOKEN_COOLDOWN = 65
CA_FILE = "/etc/ssl/certs/ca-certificates.crt"
HEADER_VALUE = re.compile(r"[\x21-\x7e]{1,8192}")
SENSITIVE_PII_KEYS = frozenset({"ctac_tlno", "inqr_ip_addr", "ip_addr", "phone_number"})


class TokenBucket:
    """Rate limiter for KIS REST endpoints."""

    def __init__(
        self,
        rate_per_sec: float = 15.0,
        capacity: float = 15.0,
        monotonic=time.monotonic,
        sleeper=time.sleep,
    ) -> None:
        if rate_per_sec <= 0 or capacity < 1:
            raise ValueError("invalid token bucket parameters")
        self.rate = float(rate_per_sec)
        self.capacity = float(capacity)
        self.tokens = float(capacity)
        self._monotonic = monotonic
        self._sleep = sleeper
        self._last = monotonic()
        self._cooldown_until = 0.0

    def _refill(self, now_ts: float) -> None:
        elapsed = max(0.0, now_ts - self._last)
        self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
        self._last = now_ts

    def acquire(self, cost: float = 1.0) -> float:
        slept = 0.0
        now_ts = self._monotonic()
        if now_ts < self._cooldown_until:
            wait = self._cooldown_until - now_ts
            self._sleep(wait)
            slept += wait
            now_ts = self._monotonic()
        self._refill(now_ts)
        if self.tokens < cost:
            wait = (cost - self.tokens) / self.rate
            self._sleep(wait)
            slept += wait
            now_ts = self._monotonic()
            self._refill(now_ts)
        self.tokens = max(0.0, self.tokens - cost)
        return slept

    def backoff(self, seconds: float = 1.0) -> None:
        self.tokens = 0.0
        self._cooldown_until = max(self._cooldown_until, self._monotonic() + max(0.0, seconds))


def build_tls_context(cafile: str = CA_FILE) -> ssl.SSLContext:
    """Build a strict TLS client context pinned to system CA certificates."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=cafile)
    return context


class FernetTokenCache:
    """Encrypted on-disk KIS OAuth token cache with persistent issuance cooldown."""

    def __init__(
        self,
        namespace: str,
        app_key: str,
        app_secret: str,
        state_dir: Path,
        *,
        cooldown: float = TOKEN_COOLDOWN,
        clock=time.time,
    ) -> None:
        from cryptography.fernet import Fernet, InvalidToken

        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.stamp = self.state_dir / "last-token-attempt"
        self.cache = self.state_dir / "token.enc"
        self.cooldown = float(cooldown)
        self.clock = clock
        derived = sha256(f"{namespace}\0{app_key}\0{app_secret}".encode()).digest()
        self._cipher = Fernet(urlsafe_b64encode(derived))
        self.token: str | None = None
        self.deadline: float = 0.0
        self.issued_at: float = 0.0
        try:
            cached = json.loads(self._cipher.decrypt(self.cache.read_bytes()))
            self.token = cached["token"]
            self.deadline = float(cached["deadline"])
            self.issued_at = float(cached.get("issued_at", 0.0))
        except (OSError, InvalidToken, TypeError, ValueError, KeyError):
            self.token, self.deadline, self.issued_at = None, 0.0, 0.0

    def is_valid(self, *, through: float = 0.0) -> bool:
        now_ts = self.clock()
        return self.token is not None and now_ts < self.deadline and through <= self.deadline

    def check_and_mark_attempt(self, *, error_cls: type[Exception] = ValueError) -> float:
        now_ts = self.clock()
        try:
            last = float(self.stamp.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            last = float("-inf")
        if now_ts - last < self.cooldown:
            raise error_cls("KIS token issuance cooldown; retry later")
        tmp = self.stamp.with_suffix(".tmp")
        tmp.write_text(str(now_ts), encoding="utf-8")
        tmp.replace(self.stamp)
        return now_ts

    def store(
        self,
        token: str,
        ttl: object,
        expires_at: str | None,
        *,
        now_ts: float,
        error_cls: type[Exception] = ValueError,
    ) -> str:
        if isinstance(ttl, str) and ttl.isascii() and ttl.isdigit() and len(ttl) <= 6:
            ttl = int(ttl)
        if type(ttl) is not int or not 66 <= ttl <= 7 * 86400:
            raise error_cls("KIS token: invalid expiry")
        expiry = now_ts + ttl
        if expires_at:
            try:
                reported = datetime.strptime(expires_at, "%Y-%m-%d %H:%M:%S").replace(tzinfo=SEOUL)
                expiry = min(expiry, reported.timestamp())
            except (TypeError, ValueError):
                raise error_cls("KIS token: invalid expiry timestamp") from None
        deadline = expiry - min(60, ttl // 10)
        if deadline <= now_ts:
            raise error_cls("KIS token: already expired")
        issued_at = self.issued_at if token == self.token else now_ts
        tmp = self.cache.with_suffix(".tmp")
        tmp.write_bytes(
            self._cipher.encrypt(
                json.dumps({"token": token, "deadline": deadline, "issued_at": issued_at}).encode("utf-8")
            )
        )
        tmp.replace(self.cache)
        self.token, self.deadline, self.issued_at = token, deadline, issued_at
        return token


def redact_secrets_and_pii(
    obj: object,
    *,
    account_no: str = "",
    app_key: str = "",
    app_secret: str = "",
    pii_keys: frozenset[str] = SENSITIVE_PII_KEYS,
) -> object:
    """Recursively scrub account numbers, app credentials, and PII fields."""
    if isinstance(obj, str):
        out = obj
        if account_no:
            out = out.replace(account_no, "[REDACTED_CANO]")
        if app_key:
            out = out.replace(app_key, "[REDACTED]")
        if app_secret:
            out = out.replace(app_secret, "[REDACTED]")
        return out
    if isinstance(obj, list):
        return [
            redact_secrets_and_pii(item, account_no=account_no, app_key=app_key, app_secret=app_secret, pii_keys=pii_keys)
            for item in obj
        ]
    if isinstance(obj, dict):
        result: dict = {}
        for k, v in obj.items():
            if isinstance(k, str) and k.lower() in pii_keys and isinstance(v, str) and v.strip():
                result[k] = "[REDACTED_PII]"
            else:
                result[k] = redact_secrets_and_pii(
                    v, account_no=account_no, app_key=app_key, app_secret=app_secret, pii_keys=pii_keys
                )
        return result
    return obj


def scrub_broker_payload(
    op: str,
    resp: object,
    *,
    cursors: dict[str, tuple[str, str, str]],
    account_no: str = "",
    app_key: str = "",
    app_secret: str = "",
    max_cursors: int = 32,
) -> dict:
    """Scrub secrets/PII and replace raw `ctx_area_{fk,nk}100` with opaque `page_cursor`."""
    if not isinstance(resp, dict):
        return {"raw": redact_secrets_and_pii(resp, account_no=account_no, app_key=app_key, app_secret=app_secret)}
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
    redacted = redact_secrets_and_pii(cleaned, account_no=account_no, app_key=app_key, app_secret=app_secret)
    assert isinstance(redacted, dict)
    if op in {"balance", "daily_fills"}:
        tr_cont = str(cleaned.get("tr_cont", "")).strip().upper()
        has_cursor = bool(tr_cont in {"F", "M"} or fk100.strip() or nk100.strip())
        if has_cursor:
            if len(cursors) >= max_cursors:
                oldest = next(iter(cursors))
                del cursors[oldest]
            cursor_id = f"cur-{secrets.token_hex(8)}"
            cursors[cursor_id] = (op, fk100, nk100)
            redacted["page_cursor"] = cursor_id
        else:
            redacted["page_cursor"] = None
    return redacted
