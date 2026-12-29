"""Stateful offline-locked KIS contract executor with SQLite WAL persistence."""

from __future__ import annotations

import fcntl
from typing import Callable
from runtime.core.kis_contract.builders import _positive_price_int

from runtime.core.kis_contract.builders import _validate_account
from datetime import datetime
import hashlib

from contextlib import closing
from fcntl import LOCK_EX, LOCK_NB, flock
import json
from pathlib import Path
import sqlite3
from typing import Any

from runtime.core import krx_market_rules
from runtime.core import ledger as approval_ledger
from runtime.core.common import is_vi_active, timestamp
from runtime.core.kis_contract.builders import (
    ALLOWED_TRANSPORT_MODE,
    ContractViolationError,
    LIVE_NETWORK_BLOCKED,
    OfflineLockError,
    ReconciliationRequiredError,
    SingleInstanceLockError,
    _AMBIGUOUS_POST_MSG_CODES,
    _STATE_SCHEMA,
    _ensure_offline_guard,
    build_cancel_request,
    build_cash_order_request,
)
from runtime.core.kis_contract.reconcile import ReconciliationMixin


class KISContractExecutor(ReconciliationMixin):
    """Reconcile-first, non-retrying offline KIS contract state machine (`order_authorized: False`)."""

    def __init__(
        self,
        transport: Callable[[dict], dict],
        account_no: str,
        account_prod: str,
        *,
        approval_db: Path | None = None,
        approval_secret: bytes | None = None,
        require_approval_for_buy: bool = True,
        max_pages: int = 20,
        state_db: Path | None = None,
        require_boot_reconcile: bool | None = None,
        enforce_krx_session: bool = False,
        enforce_krx_tick: bool = True,
        instrument_type: str = "stock",
    ) -> None:
        _ensure_offline_guard(transport)
        self.transport = transport
        self.account_no, self.account_prod = _validate_account(account_no, account_prod)
        self.approval_db = Path(approval_db) if approval_db is not None else None
        self.approval_secret = approval_secret
        self.require_approval_for_buy = require_approval_for_buy
        self.enforce_krx_session = enforce_krx_session
        self.enforce_krx_tick = enforce_krx_tick
        self.instrument_type = instrument_type
        if type(max_pages) is not int or max_pages < 1 or max_pages > 200:
            raise ValueError("max_pages must be an integer in [1, 200]")
        self.max_pages = max_pages

        self.intents: dict[str, dict] = {}
        self.submit_receipts: dict[str, dict] = {}
        self.uncertain_intents: dict[str, dict] = {}
        self.orders: dict[str, dict] = {}
        self.positions: dict[str, int] = {}
        self.transport_log: list[dict] = []
        self._consumed_clients: set[str] = set()

        self.state_db = Path(state_db).resolve() if state_db is not None else None
        self._lock_fh = None
        self.boot_reconcile_required = bool(require_boot_reconcile)

        if self.state_db is not None:
            self._init_state_db(require_boot_reconcile=require_boot_reconcile)

    def _connect_state(self) -> sqlite3.Connection:
        assert self.state_db is not None
        db = sqlite3.connect(self.state_db)
        db.row_factory = sqlite3.Row
        return db

    def _init_state_db(self, *, require_boot_reconcile: bool | None) -> None:
        assert self.state_db is not None
        self.state_db.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock_path = self.state_db.with_suffix(self.state_db.suffix + ".lock")
        fh = open(lock_path, "a+")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            fh.close()
            raise SingleInstanceLockError(f"executor state_db lock already held: {lock_path}") from exc
        self._lock_fh = fh

        existed = self.state_db.is_file() and self.state_db.stat().st_size > 0
        with closing(self._connect_state()) as db:
            (ver,) = db.execute("PRAGMA user_version").fetchone()
            if ver == 0:
                db.executescript("BEGIN IMMEDIATE;\n" + _STATE_SCHEMA)
                with db:
                    db.execute("PRAGMA user_version = 1")
            elif ver != 1:
                self.close()
                raise ValueError(f"unsupported executor state_db schema version: {ver}")

            for row in db.execute("SELECT client_id, payload_json FROM intents").fetchall():
                self.intents[row["client_id"]] = json.loads(row["payload_json"])
            for row in db.execute("SELECT client_id, payload_json FROM submit_receipts").fetchall():
                self.submit_receipts[row["client_id"]] = json.loads(row["payload_json"])
            for row in db.execute("SELECT client_id, payload_json FROM uncertain_intents").fetchall():
                self.uncertain_intents[row["client_id"]] = json.loads(row["payload_json"])
            for row in db.execute("SELECT odno, payload_json FROM orders").fetchall():
                self.orders[row["odno"]] = json.loads(row["payload_json"])
            for row in db.execute("SELECT symbol, qty FROM positions").fetchall():
                self.positions[row["symbol"]] = int(row["qty"])
            rt = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM runtime_state").fetchall()}
            if "consumed_clients" in rt:
                self._consumed_clients = set(json.loads(rt["consumed_clients"]))

            prior_state_present = existed and bool(
                self.intents or self.submit_receipts or self.uncertain_intents or self.orders or self.positions
            )
            if require_boot_reconcile is True or (require_boot_reconcile is None and prior_state_present):
                self.boot_reconcile_required = True
            elif rt.get("boot_reconcile_required") == "1":
                self.boot_reconcile_required = True
            else:
                self.boot_reconcile_required = False
            self._persist_state_conn(db)

    def _persist_state_conn(self, db: sqlite3.Connection) -> None:
        with db:
            db.execute("DELETE FROM intents")
            db.execute("DELETE FROM submit_receipts")
            db.execute("DELETE FROM uncertain_intents")
            db.execute("DELETE FROM orders")
            db.execute("DELETE FROM positions")
            db.executemany(
                "INSERT INTO intents(client_id, payload_json) VALUES (?, ?)",
                [(k, json.dumps(v, ensure_ascii=False)) for k, v in self.intents.items()],
            )
            db.executemany(
                "INSERT INTO submit_receipts(client_id, payload_json) VALUES (?, ?)",
                [(k, json.dumps(v, ensure_ascii=False)) for k, v in self.submit_receipts.items()],
            )
            db.executemany(
                "INSERT INTO uncertain_intents(client_id, payload_json) VALUES (?, ?)",
                [(k, json.dumps(v, ensure_ascii=False)) for k, v in self.uncertain_intents.items()],
            )
            db.executemany(
                "INSERT INTO orders(odno, payload_json) VALUES (?, ?)",
                [(k, json.dumps(v, ensure_ascii=False)) for k, v in self.orders.items()],
            )
            db.executemany(
                "INSERT INTO positions(symbol, qty) VALUES (?, ?)",
                [(k, int(v)) for k, v in self.positions.items()],
            )
            db.execute(
                "INSERT OR REPLACE INTO runtime_state(key, value) VALUES ('boot_reconcile_required', ?)",
                ("1" if self.boot_reconcile_required else "0",),
            )
            db.execute(
                "INSERT OR REPLACE INTO runtime_state(key, value) VALUES ('consumed_clients', ?)",
                (json.dumps(sorted(self._consumed_clients)),),
            )

    def _persist_state(self) -> None:
        if self.state_db is None:
            return
        with closing(self._connect_state()) as db:
            self._persist_state_conn(db)

    def close(self) -> None:
        """Release the single-instance lock file if held."""
        if self._lock_fh is not None:
            try:
                fcntl.flock(self._lock_fh.fileno(), fcntl.LOCK_UN)
            finally:
                self._lock_fh.close()
                self._lock_fh = None

    def __enter__(self) -> "KISContractExecutor":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def _call_transport(self, req: dict) -> dict:
        _ensure_offline_guard(self.transport)
        self.transport_log.append({
            "method": req["method"],
            "path": req["path"],
            "tr_id": req["headers"]["tr_id"],
            "tr_cont": req["headers"].get("tr_cont", ""),
        })
        resp = self.transport(req)
        if not isinstance(resp, dict):
            raise ContractViolationError("transport response must be a dict")
        return resp

    def _authorize_intent(self, intent: dict, *, at: str, consume: bool) -> dict | None:
        side = intent["side"]
        has_mandate = isinstance(intent.get("mandate_id"), str) and bool(intent.get("mandate_id"))
        if side == "buy" and self.require_approval_for_buy and (self.approval_db is None or self.approval_secret is None):
            return {
                "status": "rejected_by_approval_gate",
                "reason": "approval_ledger_required_for_buy",
                "client_id": intent["client_id"],
                "order_authorized": False,
            }
        if self.approval_db is not None and self.approval_secret is not None:
            if has_mandate:
                auth = approval_ledger.authorize_mandate_intent(
                    self.approval_db,
                    self.approval_secret,
                    intent,
                    at=at,
                )
            else:
                auth = approval_ledger.authorize_execution_intent(
                    self.approval_db,
                    self.approval_secret,
                    intent,
                    at=at,
                    consume=consume,
                )
            if not auth["authorized"]:
                return {
                    "status": "rejected_by_approval_gate",
                    "reason": auth["reason"],
                    "client_id": intent["client_id"],
                    "order_authorized": False,
                }
        return None

    def _check_market_guards(self, intent: dict, *, at: str, market_context: dict | None) -> dict | None:
        client_id = intent["client_id"]
        side = intent["side"]
        inst = str(intent.get("instrument_type", self.instrument_type))
        px = _positive_price_int(intent["price_krw"], "price_krw")

        def _deny(reason: str) -> dict:
            return {
                "status": "rejected_by_market_guard",
                "reason": reason,
                "client_id": client_id,
                "order_authorized": False,
            }

        if self.enforce_krx_session or intent.get("enforce_krx_session") is True:
            phase = krx_market_rules.classify_krx_session_phase(timestamp(at))
            if side == "buy" and phase != "regular":
                return _deny(f"session_phase_blocked:{phase}")

        if isinstance(market_context, dict):
            vi_code = market_context.get("vi_cls_code")
            vi_active = market_context.get("vi_active") is True or (
                isinstance(vi_code, str) and vi_code.strip().upper() not in ("", "0", "00", "N")
            )
            if vi_active and side == "buy":
                return _deny("vi_active")
            if side == "buy" and market_context.get("at_upper_limit") is True:
                return _deny("upper_limit_locked")
            prev_close = market_context.get("prev_close_krw")
            if type(prev_close) is int and prev_close > 0:
                limits = krx_market_rules.krx_price_limits(prev_close, instrument_type=inst)
                if px > limits["upper_limit_krw"] or px < limits["lower_limit_krw"]:
                    return _deny("price_outside_daily_limit")
        return None

    def submit_order(
        self,
        intent: dict,
        *,
        at: str,
        market_context: dict | None = None,
    ) -> dict:
        """Submit at most ONE POST per intent; never auto-retry POST on timeouts or EGW00201/123."""
        if not isinstance(intent, dict):
            raise ContractViolationError("intent must be an object")
        client_id = intent.get("client_id")
        if not isinstance(client_id, str) or not client_id.strip():
            raise ContractViolationError("intent requires a non-empty client_id")

        if self.boot_reconcile_required:
            raise ReconciliationRequiredError("boot_reconcile_required_after_restart")
        if self.uncertain_intents:
            raise ReconciliationRequiredError(
                f"uncertain intents block new submissions until reconciled: {sorted(self.uncertain_intents)}"
            )
        if client_id in self.submit_receipts:
            return {**self.submit_receipts[client_id], "idempotent_replay": True, "order_authorized": False}

        gate_denial = self._authorize_intent(intent, at=at, consume=False)
        if gate_denial is not None:
            return gate_denial

        mkt_denial = self._check_market_guards(intent, at=at, market_context=market_context)
        if mkt_denial is not None:
            return mkt_denial

        req = build_cash_order_request(
            self.account_no,
            self.account_prod,
            side=intent["side"],
            symbol=intent["symbol"],
            quantity=intent["quantity"],
            price_krw=intent["price_krw"],
            order_type=str(intent.get("order_type", "00")),
            enforce_krx_tick=self.enforce_krx_tick,
            instrument_type=str(intent.get("instrument_type", self.instrument_type)),
        )
        req["client_id"] = client_id
        self.intents[client_id] = dict(intent)

        # Single non-retried POST submission.
        try:
            resp = self._call_transport(req)
        except (TimeoutError, OSError) as exc:
            self.uncertain_intents[client_id] = {**intent, "reason": type(exc).__name__}
            receipt = {
                "status": "uncertain_pending_reconcile",
                "reason": type(exc).__name__,
                "client_id": client_id,
                "order_authorized": False,
            }
            self.submit_receipts[client_id] = receipt
            self._persist_state()
            return receipt

        rt_cd = resp.get("rt_cd")
        msg_cd = str(resp.get("msg_cd") or "")
        if rt_cd != "0":
            if msg_cd in _AMBIGUOUS_POST_MSG_CODES:
                self.uncertain_intents[client_id] = {**intent, "reason": msg_cd}
                receipt = {
                    "status": "uncertain_pending_reconcile",
                    "reason": msg_cd,
                    "client_id": client_id,
                    "order_authorized": False,
                }
                self.submit_receipts[client_id] = receipt
                self._persist_state()
                return receipt
            receipt = {
                "status": "broker_rejected",
                "msg_cd": msg_cd or "unknown",
                "msg1": resp.get("msg1", ""),
                "client_id": client_id,
                "order_authorized": False,
            }
            self.submit_receipts[client_id] = receipt
            self._persist_state()
            return receipt

        output = resp.get("output") or {}
        odno = output.get("ODNO")
        orgno = output.get("KRX_FWDG_ORD_ORGNO", "")
        if not isinstance(odno, str) or not odno.strip():
            self.uncertain_intents[client_id] = {**intent, "reason": "missing_odno"}
            receipt = {
                "status": "uncertain_pending_reconcile",
                "reason": "missing_odno",
                "client_id": client_id,
                "order_authorized": False,
            }
            self.submit_receipts[client_id] = receipt
            self._persist_state()
            return receipt

        if self.approval_db is not None and self.approval_secret is not None and client_id not in self._consumed_clients:
            has_mandate = isinstance(intent.get("mandate_id"), str) and bool(intent.get("mandate_id"))
            if not has_mandate:
                consume_res = approval_ledger.authorize_execution_intent(
                    self.approval_db,
                    self.approval_secret,
                    intent,
                    at=at,
                    consume=True,
                )
                if not consume_res["authorized"]:
                    self.uncertain_intents[client_id] = {**intent, "reason": consume_res["reason"]}
                    receipt = {
                        "status": "uncertain_pending_reconcile",
                        "reason": consume_res["reason"],
                        "client_id": client_id,
                        "odno": odno,
                        "order_authorized": False,
                    }
                    self.submit_receipts[client_id] = receipt
                    self._persist_state()
                    return receipt
            self._consumed_clients.add(client_id)

        self.orders.setdefault(odno, {
            "odno": odno,
            "orgno": orgno,
            "client_id": client_id,
            "symbol": intent["symbol"],
            "side": intent["side"],
            "quantity": intent["quantity"],
            "filled": 0,
            "canceled": 0,
            "active": intent["quantity"],
        })
        receipt = {
            "status": "accepted",
            "client_id": client_id,
            "odno": odno,
            "orgno": orgno,
            "ord_tmd": output.get("ORD_TMD", ""),
            "order_authorized": False,
        }
        self.submit_receipts[client_id] = receipt
        self._persist_state()
        return receipt

    def cancel_order(self, org_branch: str, org_order_no: str, quantity: int, *, at: str) -> dict:
        """Send a single non-retried TTTC0013U cancel request."""
        _ = at
        if self.uncertain_intents:
            raise ReconciliationRequiredError("reconcile uncertain intents before issuing cancellations")
        req = build_cancel_request(
            self.account_no,
            self.account_prod,
            org_branch=org_branch,
            org_order_no=org_order_no,
            quantity=quantity,
        )
        try:
            resp = self._call_transport(req)
        except (TimeoutError, OSError) as exc:
            return {"status": "uncertain_pending_reconcile", "reason": type(exc).__name__, "order_authorized": False}
        if resp.get("rt_cd") != "0":
            return {
                "status": "cancel_rejected",
                "msg_cd": str(resp.get("msg_cd") or ""),
                "order_authorized": False,
            }
        output = resp.get("output") or {}
        return {
            "status": "cancel_accepted",
            "odno": output.get("ODNO", ""),
            "org_order_no": org_order_no,
            "quantity": quantity,
            "order_authorized": False,
        }

    def cancel_session_open_orders(self, *, at: str) -> dict:
        """Cancel all remaining open orders before session close (no unintended rollover)."""
        results = []
        for odno, row in sorted(self.orders.items()):
            active = int(row.get("active", 0))
            if active > 0:
                orgno = str(row.get("orgno") or "00000")
                res = self.cancel_order(orgno, odno, active, at=at)
                results.append({"odno": odno, "requested_qty": active, **res})
        return {"canceled_requests": results, "count": len(results), "order_authorized": False}

    def open_order_reserved_qty(self, symbol: str) -> int:
        """Return total unfilled active buy quantity reserved across open orders for `symbol`."""
        return sum(
            int(row.get("active", 0))
            for row in self.orders.values()
            if row.get("symbol") == symbol and row.get("side") == "buy" and int(row.get("active", 0)) > 0
        )

    def can_close_trade(self, symbol: str) -> dict:
        """SCR-44: block marking a trade closed while any order for `symbol` remains active."""
        open_qty = sum(
            int(row.get("active", 0))
            for row in self.orders.values()
            if row.get("symbol") == symbol and int(row.get("active", 0)) > 0
        )
        if open_qty > 0:
            return {
                "allowed": False,
                "reason": "open_unfilled_orders_remaining",
                "symbol": symbol,
                "open_qty": open_qty,
                "order_authorized": False,
            }
        return {"allowed": True, "symbol": symbol, "open_qty": 0, "order_authorized": False}
