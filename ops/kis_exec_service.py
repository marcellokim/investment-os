"""Isolated root-owned KIS execution service for Gate D (read-only) and Gate F-dev (<=10,000 KRW).

Security model mirrors `ops/kis_market_service.py`:
- Sealed systemd credential (`/etc/kis-investment-exec/exec.cred`) never leaves the process.
- Private AF_UNIX socket (`/run/kis-investment-exec.sock`, mode 0600, operator UID peercred check).
- Immutable dev-micro-live hard caps:
    * DEV_MAX_ORDER_KRW = 10_000
    * DEV_MAX_QTY = 1
    * DEV_ALLOWED_ORDER_TYPE = "00" (limit only)
    * Requires valid KRX tick, hashkey header, and one-time owner confirmation token.
    * Auto-relocks permanently (`dev-live-lock`) after 1 order/cancel cycle completes.
- Full dependency injection (`transport`) allows 100% offline unit verification.
"""

from __future__ import annotations

import argparse
from getpass import GetPassWarning, getpass
import hmac
import json
import os
from pathlib import Path
import resource
import socket
import struct
import subprocess
import sys
import tempfile
import warnings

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

HASHKEY_PATH = "/uapi/hashkey"
ALLOWED_MODES = frozenset({"account-read-only", "dev-micro-live"})
DEV_MAX_ORDER_KRW = 10_000
DEV_MAX_QTY = 1
DEV_ALLOWED_ORDER_TYPE = "00"


class ExecServiceError(ValueError):
    """Bounded safe error message (never leaks credentials or raw broker payloads)."""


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

    def _fetch_hashkey(self, body: dict) -> str:
        resp = self._call({
            "method": "POST",
            "path": HASHKEY_PATH,
            "headers": {"appkey": self.app_key, "appsecret": self.app_secret},
            "body": body,
        })
        hk = resp.get("HASH")
        if not isinstance(hk, str) or not hk.strip():
            raise ExecServiceError("hashkey issuance failed")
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
        if op == "balance":
            req = kis_contract.build_balance_request(
                self.account_no,
                self.account_prod,
                fk100=str(payload.get("fk100", "")),
                nk100=str(payload.get("nk100", "")),
                tr_cont=str(payload.get("tr_cont", "")),
            )
            resp = self._call(req)
            return {"status": "ok", "op": "balance", "response": resp, "order_authorized": False}
        if op == "daily_fills":
            req = kis_contract.build_daily_fills_request(
                self.account_no,
                self.account_prod,
                start_date=str(payload.get("start_date", "")),
                end_date=str(payload.get("end_date", "")),
                fk100=str(payload.get("fk100", "")),
                nk100=str(payload.get("nk100", "")),
                tr_cont=str(payload.get("tr_cont", "")),
            )
            resp = self._call(req)
            return {"status": "ok", "op": "daily_fills", "response": resp, "order_authorized": False}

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
                req["headers"]["hashkey"] = self._fetch_hashkey(req["body"])
                resp = self._call(req)
                self._mark_token_used_and_relock()
                return {
                    "status": "ok",
                    "op": op,
                    "dev_live_locked": True,
                    "response": resp,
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
            req["headers"]["hashkey"] = self._fetch_hashkey(req["body"])
            resp = self._call(req)
            self._mark_token_used_and_relock()
            return {
                "status": "ok",
                "op": op,
                "dev_live_locked": True,
                "response": resp,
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
    svc = ExecService(
        data["appkey"],
        data["appsecret"],
        data["cano"],
        data["acnt_prdt_cd"],
        Path(os.environ["STATE_DIRECTORY"]),
        mode=data.get("mode", "account-read-only"),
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
    payload = json.dumps({
        "appkey": app_key,
        "appsecret": app_secret,
        "cano": cano,
        "acnt_prdt_cd": acnt_prod,
        "mode": mode,
    }).encode()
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


def main() -> int:
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("op", choices=("serve", "enroll", "health"))
    p.add_argument("--mode", choices=sorted(ALLOWED_MODES), default="account-read-only")
    args = p.parse_args()
    try:
        if args.op == "serve":
            serve()
        elif args.op == "enroll":
            enroll(args.mode)
        else:
            print(json.dumps(request(ADDRESS, {"op": "health"}), ensure_ascii=False))
    except (ExecServiceError, kis_contract.ContractViolationError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError, KeyError, EOFError, KeyboardInterrupt, GetPassWarning, subprocess.TimeoutExpired):
        print("KIS exec service unavailable or enrollment canceled.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
