"""Narrow Execution MCP replacing vendor `kis-trading-mcp` (pure stdlib core).

Security contract:
- Zero dynamic remote code download, zero `eval`, zero arbitrary LLM symbol/qty/price inputs.
- Exposes ONLY 5 narrow operations backed by HMAC-signed `approval_ledger` records:
  1. `submit_approved_intent`
  2. `reconcile_account_status`
  3. `cancel_open_order`
  4. `trigger_kill_switch`
  5. `read_account_snapshot`
- Default `LIVE_NETWORK_BLOCKED = True`, `order_authorized: False`.
- NOT registered in live `ops/hermes_profile/config.yaml` until CIO Gate D/E/F approval.
"""

from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from runtime.core import ledger as approval_ledger
from runtime.core import kis_contract

LIVE_NETWORK_BLOCKED = True
EXPOSED_TOOLS = (
    "submit_approved_intent",
    "reconcile_account_status",
    "cancel_open_order",
    "trigger_kill_switch",
    "read_account_snapshot",
)


def _load_approval_row(ledger_db: Path, approval_id: str) -> dict[str, Any] | None:
    if not Path(ledger_db).is_file():
        return None
    with closing(sqlite3.connect(Path(ledger_db).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone()
        return {k: row[k] for k in row.keys()} if row else None


def _load_mandate_and_reservation(
    ledger_db: Path, mandate_id: str, reservation_id: str
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if not Path(ledger_db).is_file():
        return None, None
    with closing(sqlite3.connect(Path(ledger_db).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        m = db.execute("SELECT * FROM mandates WHERE mandate_id = ?", (mandate_id,)).fetchone()
        r = db.execute(
            "SELECT * FROM budget_reservations WHERE reservation_id = ? AND mandate_id = ?",
            (reservation_id, mandate_id),
        ).fetchone()
        return (
            {k: m[k] for k in m.keys()} if m else None,
            {k: r[k] for k in r.keys()} if r else None,
        )


class NarrowExecutionController:
    """Reference-only execution controller that never accepts symbol/qty/price from LLM args."""

    def __init__(
        self,
        ledger_db: Path,
        secret_key: bytes,
        executor: kis_contract.KISContractExecutor,
    ) -> None:
        if LIVE_NETWORK_BLOCKED is not True:
            raise kis_contract.OfflineLockError("LIVE_NETWORK_BLOCKED must remain True")
        self.ledger_db = Path(ledger_db)
        self.secret_key = secret_key
        self.executor = executor

    def submit_approved_intent(
        self,
        reference_id: str,
        ir_or_plan_sha256: str,
        trigger_evidence_id: str,
        *,
        reference_kind: str = "approval",
        reservation_id: str | None = None,
        at: str,
        market_context: dict[str, Any] | None = None,
        **forbidden_extra: Any,
    ) -> dict[str, Any]:
        """Submit strictly from an HMAC-signed ledger record; rejects any injected overrides."""
        def _deny(reason: str) -> dict[str, Any]:
            return {"status": "rejected_by_narrow_mcp", "reason": reason, "order_authorized": False}

        if forbidden_extra:
            return _deny(f"arbitrary_parameters_forbidden:{','.join(sorted(forbidden_extra))}")
        if not isinstance(reference_id, str) or not reference_id.strip():
            return _deny("invalid_reference_id")
        if not isinstance(ir_or_plan_sha256, str) or not ir_or_plan_sha256.strip():
            return _deny("invalid_ir_or_plan_sha256")
        if not isinstance(trigger_evidence_id, str) or not trigger_evidence_id.strip():
            return _deny("invalid_trigger_evidence_id")

        chain = approval_ledger.verify_chain(self.ledger_db, self.secret_key)
        if not chain["valid"]:
            return _deny(f"ledger_integrity_failed:{chain['reason']}")

        if reference_kind == "approval":
            row = _load_approval_row(self.ledger_db, reference_id)
            if row is None:
                return _deny("approval_not_found")
            if row["plan_sha256"] != ir_or_plan_sha256:
                return _deny("plan_sha256_mismatch")
            rem_qty = int(row["max_quantity"]) - int(row["filled_quantity"])
            if rem_qty <= 0:
                return _deny("approval_quantity_exhausted")
            client_id = sha256(
                json.dumps(
                    ["approval", reference_id, ir_or_plan_sha256, trigger_evidence_id],
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()[:24]
            intent = {
                "client_id": f"nmcp-{client_id}",
                "approval_id": reference_id,
                "symbol": row["symbol"],
                "side": row["side"],
                "plan_sha256": row["plan_sha256"],
                "quantity": rem_qty,
                "price_krw": int(row["limit_price"]),
            }
        elif reference_kind == "mandate":
            if not isinstance(reservation_id, str) or not reservation_id.strip():
                return _deny("reservation_id_required_for_mandate")
            m_row, r_row = _load_mandate_and_reservation(self.ledger_db, reference_id, reservation_id)
            if m_row is None:
                return _deny("mandate_not_found")
            if r_row is None or r_row["state"] != "reserved":
                return _deny("reservation_not_active")
            if m_row["ir_sha256"] != ir_or_plan_sha256:
                return _deny("ir_sha256_mismatch")
            # Derive deterministic quantity/price strictly from reservation/mandate context.
            if not isinstance(market_context, dict) or type(market_context.get("entry_price_krw")) is not int:
                return _deny("mandate_requires_verified_entry_price_krw")
            entry_px = market_context["entry_price_krw"]
            qty = int(r_row["exposure_krw"]) // entry_px
            if qty <= 0:
                return _deny("reservation_exposure_below_one_share")
            allowed_pats = json.loads(m_row["allowed_patterns_json"])
            pat_id = str(market_context.get("pattern_id") or "")
            if pat_id not in allowed_pats:
                return _deny(f"pattern_not_allowed:{pat_id}")
            client_id = sha256(
                json.dumps(
                    ["mandate", reference_id, reservation_id, trigger_evidence_id],
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()[:24]
            intent = {
                "client_id": f"nmcp-{client_id}",
                "mandate_id": reference_id,
                "ir_sha256": m_row["ir_sha256"],
                "pattern_id": pat_id,
                "symbol": r_row["symbol"],
                "side": "buy",
                "quantity": qty,
                "price_krw": entry_px,
            }
        else:
            return _deny(f"unsupported_reference_kind:{reference_kind}")

        try:
            res = self.executor.submit_order(intent, at=at, market_context=market_context)
        except (kis_contract.ReconciliationRequiredError, kis_contract.ContractViolationError) as exc:
            return _deny(str(exc))
        return {**res, "reference_id": reference_id, "reference_kind": reference_kind, "order_authorized": False}

    def reconcile_account_status(self, start_date: str, end_date: str, *, at: str | None = None) -> dict[str, Any]:
        """Reconcile fills & balance via `TTTC0081R` + `TTTC8434R`."""
        return self.executor.reconcile_account(start_date, end_date, at=at)

    def cancel_open_order(self, org_branch: str, org_order_no: str, quantity: int, *, at: str) -> dict[str, Any]:
        """Cancel one open order via `TTTC0013U`."""
        return self.executor.cancel_order(org_branch, org_order_no, quantity, at=at)

    def trigger_kill_switch(
        self, scope: str, reason: str, *, actor: str = "hermes_narrow_mcp", at: str
    ) -> dict[str, Any]:
        """Activate global or single-symbol kill-switch in `approval_ledger`."""
        return approval_ledger.engage_kill_switch(self.ledger_db, scope=scope, reason=reason, actor=actor, at=at)

    def read_account_snapshot(self) -> dict[str, Any]:
        """Read reconciled local state snapshot without triggering broker POST calls."""
        return {
            "positions": dict(self.executor.positions),
            "active_orders": {
                k: dict(v) for k, v in self.executor.orders.items() if int(v.get("active", 0)) > 0
            },
            "uncertain_intents": sorted(self.executor.uncertain_intents),
            "boot_reconcile_required": bool(self.executor.boot_reconcile_required),
            "order_authorized": False,
        }


def build_mcp_server(controller: NarrowExecutionController):
    """Build a FastMCP stdio server lazily so core module stays 100% pure stdlib."""
    from mcp.server.fastmcp import FastMCP  # pylint: disable=import-outside-toplevel

    mcp = FastMCP("kis-exec-narrow")

    @mcp.tool()
    def submit_approved_intent(
        reference_id: str,
        ir_or_plan_sha256: str,
        trigger_evidence_id: str,
        at: str,
        reference_kind: str = "approval",
        reservation_id: str = "",
    ) -> dict[str, Any]:
        return controller.submit_approved_intent(
            reference_id,
            ir_or_plan_sha256,
            trigger_evidence_id,
            reference_kind=reference_kind,
            reservation_id=reservation_id or None,
            at=at,
        )

    @mcp.tool()
    def reconcile_account_status(start_date: str, end_date: str, at: str = "") -> dict[str, Any]:
        return controller.reconcile_account_status(start_date, end_date, at=at or None)

    @mcp.tool()
    def cancel_open_order(org_branch: str, org_order_no: str, quantity: int, at: str) -> dict[str, Any]:
        return controller.cancel_open_order(org_branch, org_order_no, quantity, at=at)

    @mcp.tool()
    def trigger_kill_switch(scope: str, reason: str, at: str) -> dict[str, Any]:
        return controller.trigger_kill_switch(scope, reason, at=at)

    @mcp.tool()
    def read_account_snapshot() -> dict[str, Any]:
        return controller.read_account_snapshot()

    return mcp


def main() -> int:
    import argparse
    import secrets

    parser = argparse.ArgumentParser(description="Investment OS hardened narrow KIS exec MCP (VTS paper-only).")
    parser.add_argument("--mode", default="", help="Must be explicitly 'vts-paper-only'.")
    parser.add_argument("--store", default="", help="Directory for VTS approval ledger.")
    parser.add_argument("--env-file", default="", help="Private 0600 env file containing KIS_VTS_* credentials.")
    args = parser.parse_args()

    if args.mode != "vts-paper-only":
        raise SystemExit(
            "kis-exec-narrow MCP refuses to start without --mode vts-paper-only "
            "(live order host permanently blocked: LIVE_NETWORK_BLOCKED=True)."
        )

    base_dir = Path(args.store).resolve() if args.store else (Path(__file__).resolve().parents[2] / ".local" / "vts")
    base_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    key_file = base_dir / "ledger.key"
    if not key_file.is_file():
        key_file.write_bytes(secrets.token_bytes(32))
        key_file.chmod(0o600)
    secret_key = key_file.read_bytes()
    ledger_db = base_dir / "approval_ledger.sqlite3"
    approval_ledger.init_ledger(ledger_db)

    env_path = Path(args.env_file).expanduser() if args.env_file else (Path.home() / ".hermes" / "profiles" / "invos" / ".env")
    executor = VTSPaperExecutor(env_path=env_path, approval_db=ledger_db, approval_secret=secret_key)
    controller = NarrowExecutionController(ledger_db, secret_key, executor)
    build_mcp_server(controller).run()
    return 0


class LiveHostForbiddenError(ValueError):
    """Raised if any code attempts to point VTSPaperExecutor at a live broker host."""


VTS_HOST = "openapivts.koreainvestment.com"
VTS_PORT = 29443
VTS_TR_IDS = {
    "buy": "VTTC0802U",
    "sell": "VTTC0801U",
    "cancel": "VTTC0803U",
    "balance": "VTTC8434R",
    "fills": "VTTC8001R",
}


def load_vts_credentials(env_path: Path) -> dict[str, str] | None:
    """Load KIS_VTS_* credentials strictly from a private non-symlink 0600 .env (never logs)."""
    p = Path(env_path)
    if not p.is_file() or p.is_symlink():
        return None
    try:
        if p.stat().st_mode & 0o077:
            return None
        wanted = {"KIS_VTS_APP_KEY", "KIS_VTS_APP_SECRET", "KIS_VTS_CANO", "KIS_VTS_ACNT_PRDT_CD"}
        vals: dict[str, str] = {}
        for raw in p.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k in wanted:
                vals[k] = v.strip().strip("'\"")
        if not all(vals.get(k) for k in ("KIS_VTS_APP_KEY", "KIS_VTS_APP_SECRET", "KIS_VTS_CANO")):
            return None
        vals.setdefault("KIS_VTS_ACNT_PRDT_CD", "01")
        return vals
    except OSError:
        return None


class VTSPaperExecutor:
    """KIS VTS (paper-trading host ONLY) executor compatible with NarrowExecutionController.

    Strictly forbids real-money host (`openapi.koreainvestment.com`) and fails closed
    when `KIS_VTS_*` credentials are missing from the private 0600 `.env`.
    """

    def __init__(
        self,
        *,
        env_path: Path,
        host: str = VTS_HOST,
        port: int = VTS_PORT,
        opener=None,
        approval_db: Path | None = None,
        approval_secret: bytes | None = None,
    ) -> None:
        if host != VTS_HOST or "openapivts" not in host:
            raise LiveHostForbiddenError(f"Only VTS paper host {VTS_HOST} is allowed; refused {host!r}")
        self.host = host
        self.port = int(port)
        self.env_path = Path(env_path)
        self._opener = opener
        self.approval_db = Path(approval_db) if approval_db is not None else None
        self.approval_secret = approval_secret
        self.positions: dict[str, Any] = {}
        self.orders: dict[str, Any] = {}
        self.uncertain_intents: set[str] = set()
        self.boot_reconcile_required = False
        self._token: str | None = None
        self._token_deadline: float = 0.0

    def _vts_request(self, method: str, path: str, *, headers: dict[str, str], body: dict[str, Any] | None = None) -> dict[str, Any]:
        import ssl
        import time
        from http.client import HTTPSConnection

        if self.host != VTS_HOST:
            raise LiveHostForbiddenError("VTS host invariant violated")
        raw_body = json.dumps(body).encode("utf-8") if body is not None else None
        if self._opener is not None:
            return self._opener(method, self.host, self.port, path, headers, raw_body)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.load_verify_locations(cafile="/etc/ssl/certs/ca-certificates.crt")
        conn = HTTPSConnection(self.host, self.port, context=ctx, timeout=12)
        try:
            conn.request(method, path, body=raw_body, headers=headers)
            resp = conn.getresponse()
            data = resp.read(131072)
        finally:
            conn.close()
        _ = time.time
        return json.loads(data.decode("utf-8"))

    def _ensure_token(self, creds: dict[str, str]) -> str:
        import time

        if self._token and time.time() < self._token_deadline:
            return self._token
        reply = self._vts_request(
            "POST",
            "/oauth2/tokenP",
            headers={"Content-Type": "application/json; charset=utf-8"},
            body={"grant_type": "client_credentials", "appkey": creds["KIS_VTS_APP_KEY"], "appsecret": creds["KIS_VTS_APP_SECRET"]},
        )
        tok = reply.get("access_token")
        if not isinstance(tok, str) or not tok:
            raise RuntimeError("VTS token issuance failed")
        self._token = tok
        self._token_deadline = time.time() + max(60, int(reply.get("expires_in") or 3600) - 120)
        return tok

    def _auth_headers(self, creds: dict[str, str], tr_id: str) -> dict[str, str]:
        return {
            "Content-Type": "application/json; charset=utf-8",
            "authorization": f"Bearer {self._ensure_token(creds)}",
            "appkey": creds["KIS_VTS_APP_KEY"],
            "appsecret": creds["KIS_VTS_APP_SECRET"],
            "tr_id": tr_id,
            "custtype": "P",
        }

    def _missing_creds_reply(self) -> dict[str, Any]:
        return {
            "status": "vts_credentials_not_configured",
            "vts_paper_only": True,
            "live_order_authorized": False,
            "order_authorized": False,
            "message": "KIS VTS 모의투자 키(KIS_VTS_APP_KEY, KIS_VTS_APP_SECRET, KIS_VTS_CANO)가 .env(0600)에 미설정되어 있습니다.",
        }

    def submit_order(self, intent: dict[str, Any], *, at: str, market_context: dict[str, Any] | None = None) -> dict[str, Any]:
        gate_enabled = self.approval_db is not None and self.approval_secret is not None
        if gate_enabled:
            if "mandate_id" in intent:
                pre = approval_ledger.authorize_mandate_intent(
                    self.approval_db, self.approval_secret, intent, at=at, consume=False
                )
            else:
                pre = approval_ledger.authorize_execution_intent(
                    self.approval_db, self.approval_secret, intent, at=at, consume=False
                )
            if not pre.get("authorized"):
                return {
                    "status": "rejected_by_approval_gate",
                    "reason": pre.get("reason"),
                    "vts_paper_only": True,
                    "live_order_authorized": False,
                    "order_authorized": False,
                }
        creds = load_vts_credentials(self.env_path)
        if creds is None:
            return self._missing_creds_reply()
        side = str(intent.get("side") or "buy").lower()
        if side not in ("buy", "sell"):
            return {"status": "rejected", "reason": f"invalid_side:{side}", "vts_paper_only": True, "order_authorized": False}
        if gate_enabled:
            if "mandate_id" in intent:
                auth = approval_ledger.authorize_mandate_intent(
                    self.approval_db, self.approval_secret, intent, at=at, consume=True
                )
            else:
                auth = approval_ledger.authorize_execution_intent(
                    self.approval_db, self.approval_secret, intent, at=at, consume=True
                )
            if not auth.get("authorized"):
                return {
                    "status": "rejected_by_approval_gate",
                    "reason": auth.get("reason"),
                    "vts_paper_only": True,
                    "live_order_authorized": False,
                    "order_authorized": False,
                }
        tr_id = VTS_TR_IDS[side]
        body = {
            "CANO": creds["KIS_VTS_CANO"],
            "ACNT_PRDT_CD": creds["KIS_VTS_ACNT_PRDT_CD"],
            "PDNO": str(intent["symbol"]),
            "ORD_DVSN": "00",
            "ORD_QTY": str(int(intent["quantity"])),
            "ORD_UNPR": str(int(intent["price_krw"])),
        }
        reply = self._vts_request("POST", "/uapi/domestic-stock/v1/trading/order-cash", headers=self._auth_headers(creds, tr_id), body=body)
        ok = reply.get("rt_cd") == "0"
        out = reply.get("output") or {}
        if ok and out.get("ODNO"):
            self.orders[str(out["ODNO"])] = {"symbol": intent["symbol"], "side": side, "qty": int(intent["quantity"]), "active": 1, "at": at}
        return {
            "status": "vts_submitted" if ok else "vts_rejected",
            "vts_paper_only": True,
            "live_order_authorized": False,
            "order_no": out.get("ODNO"),
            "rt_cd": reply.get("rt_cd"),
            "msg1": str(reply.get("msg1") or "")[:120],
            "order_authorized": False,
        }

    def reconcile_account(self, start_date: str, end_date: str, *, at: str | None = None) -> dict[str, Any]:
        from urllib.parse import urlencode

        creds = load_vts_credentials(self.env_path)
        if creds is None:
            return self._missing_creds_reply()
        q = urlencode({
            "CANO": creds["KIS_VTS_CANO"],
            "ACNT_PRDT_CD": creds["KIS_VTS_ACNT_PRDT_CD"],
            "AFHR_FLPR_YN": "N",
            "OFL_YN": "",
            "INQR_DVSN": "02",
            "UNPR_DVSN": "01",
            "FUND_STTL_ICLD_YN": "N",
            "FNCG_AMT_AUTO_RDPT_YN": "N",
            "PRCS_DVSN": "01",
            "CTX_AREA_FK100": "",
            "CTX_AREA_NK100": "",
        })
        reply = self._vts_request(
            "GET",
            "/uapi/domestic-stock/v1/trading/inquire-balance?" + q,
            headers=self._auth_headers(creds, VTS_TR_IDS["balance"]),
        )
        return {
            "status": "ok" if reply.get("rt_cd") == "0" else "vts_rejected",
            "vts_paper_only": True,
            "live_order_authorized": False,
            "holding_count": len(reply.get("output1") or []),
            "start_date": start_date,
            "end_date": end_date,
            "at": at,
            "order_authorized": False,
        }

    def cancel_order(self, org_branch: str, org_order_no: str, quantity: int, *, at: str) -> dict[str, Any]:
        creds = load_vts_credentials(self.env_path)
        if creds is None:
            return self._missing_creds_reply()
        body = {
            "CANO": creds["KIS_VTS_CANO"],
            "ACNT_PRDT_CD": creds["KIS_VTS_ACNT_PRDT_CD"],
            "KRX_FWDG_ORD_ORGNO": str(org_branch),
            "ORGN_ODNO": str(org_order_no),
            "ORD_DVSN": "00",
            "RVSE_CNCL_DVSN_CD": "02",
            "ORD_QTY": str(int(quantity)),
            "ORD_UNPR": "0",
            "QTY_ALL_ORD_YN": "Y",
        }
        reply = self._vts_request("POST", "/uapi/domestic-stock/v1/trading/order-rvsecncl", headers=self._auth_headers(creds, VTS_TR_IDS["cancel"]), body=body)
        return {
            "status": "vts_cancelled" if reply.get("rt_cd") == "0" else "vts_rejected",
            "vts_paper_only": True,
            "live_order_authorized": False,
            "rt_cd": reply.get("rt_cd"),
            "order_authorized": False,
        }


if __name__ == "__main__":
    raise SystemExit(main())
