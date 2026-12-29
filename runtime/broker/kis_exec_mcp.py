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
from typing import Any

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
    raise SystemExit("kis-exec-narrow MCP is offline-locked pending CIO Gate D/E/F activation.")


if __name__ == "__main__":
    raise SystemExit(main())
