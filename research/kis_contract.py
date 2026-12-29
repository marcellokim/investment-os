"""Pure-stdlib official KIS domestic execution contract and reconcile-first executor.

Implements the official XLSX 20261201 REST contracts verified in `docs/10_KIS_CAPABILITY_MATRIX.md`
strictly under offline injected transports (`LIVE_NETWORK_BLOCKED = True`, `order_authorized: False`).
Never touches real broker endpoints or auto-retries order POST submissions.

Seals AlgoLab KIS blindspots:
- #1: KRX unified tick-size validation (`krx_market_rules.is_valid_krx_tick`) and limit-order-only guard.
- #2: VI (`vi_active`/`vi_cls_code`) and +/-30% daily price-limit new-entry blocking.
- #4: Optional SQLite persistent state machine + non-blocking `fcntl.flock` single-instance lock +
      restart `boot_reconcile_required` gate blocking new orders until `reconcile_account()` completes.
- #7: Optional KRX session-phase guard (blocks auction/after-hours/closed buys) +
      `cancel_session_open_orders()` helper preventing unintended session rollover.
- SCR-44: Separate open-order quantity tracking & `can_close_trade()` block while `active > 0`.
"""

from __future__ import annotations

from contextlib import closing
from decimal import Decimal, InvalidOperation
import fcntl
import json
from pathlib import Path
import sqlite3
from typing import Callable

from research import approval_ledger, krx_market_rules
from research.scenarios.data import SYMBOL, timestamp
from research.swing_replay import reconcile_exit

LIVE_NETWORK_BLOCKED = True
ALLOWED_TRANSPORT_MODE = "offline_injected_only"

TR_CASH_BUY = "TTTC0012U"
TR_CASH_SELL = "TTTC0011U"
TR_ORDER_RVSECNCL = "TTTC0013U"
TR_DAILY_CCLD = "TTTC0081R"
TR_BALANCE = "TTTC8434R"

ENDPOINT_ORDER_CASH = "/uapi/domestic-stock/v1/trading/order-cash"
ENDPOINT_ORDER_CANCEL = "/uapi/domestic-stock/v1/trading/order-rvsecncl"
ENDPOINT_DAILY_CCLD = "/uapi/domestic-stock/v1/trading/inquire-daily-ccld"
ENDPOINT_BALANCE = "/uapi/domestic-stock/v1/trading/inquire-balance"

_AMBIGUOUS_POST_MSG_CODES = frozenset({"EGW00201", "EGW00123"})

_STATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS intents (
    client_id TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS submit_receipts (
    client_id TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS uncertain_intents (
    client_id TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    odno TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS positions (
    symbol TEXT PRIMARY KEY,
    qty INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS runtime_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class OfflineLockError(RuntimeError):
    """Raised if live network usage or non-offline transport is attempted."""


class ContractViolationError(ValueError):
    """Raised when a request or broker response violates the KIS contract."""


class PaginationStalledError(RuntimeError):
    """Raised when F/M cursor pagination stops advancing or exceeds max_pages."""


class ReconciliationRequiredError(RuntimeError):
    """Raised when uncertain intents, restart lock, or untracked orders block new submissions."""


class ReconciliationRegressionError(RuntimeError):
    """Raised when cumulative filled or canceled broker quantities decrease."""


class SingleInstanceLockError(RuntimeError):
    """Raised when another KISContractExecutor already holds the state_db flock."""


def _validate_account(account_no: str, account_prod: str) -> tuple[str, str]:
    if not isinstance(account_no, str) or not account_no.isdigit() or len(account_no) != 8:
        raise ContractViolationError("account_no must be an 8-digit string")
    if not isinstance(account_prod, str) or not account_prod.isdigit() or len(account_prod) != 2:
        raise ContractViolationError("account_prod must be a 2-digit string")
    return account_no, account_prod


def _positive_int(value: object, field: str) -> int:
    if type(value) is not int or value <= 0 or value > 10**9:
        raise ContractViolationError(f"{field} must be a positive integer")
    return value


def _nonneg_int(value: object, field: str) -> int:
    if type(value) is not int or value < 0 or value > 10**9:
        raise ContractViolationError(f"{field} must be a nonnegative integer")
    return value


def _positive_price_int(value: object, field: str) -> int:
    if type(value) is int:
        if value <= 0:
            raise ContractViolationError(f"{field} must be positive")
        return value
    if isinstance(value, (str, Decimal)):
        try:
            dec = Decimal(str(value))
        except InvalidOperation as exc:
            raise ContractViolationError(f"invalid decimal for {field}") from exc
        if not dec.is_finite() or dec <= 0 or dec != dec.to_integral_value():
            raise ContractViolationError(f"{field} must be a positive whole KRW amount")
        return int(dec)
    raise ContractViolationError(f"{field} must be a positive whole KRW amount")


def _ensure_offline_guard(transport: Callable[..., dict]) -> None:
    if LIVE_NETWORK_BLOCKED is not True:
        raise OfflineLockError("LIVE_NETWORK_BLOCKED must remain True")
    if not callable(transport):
        raise OfflineLockError("transport must be an injected callable")
    if getattr(transport, "is_live", False):
        raise OfflineLockError("live transports are prohibited")
    if getattr(transport, "mode", ALLOWED_TRANSPORT_MODE) != ALLOWED_TRANSPORT_MODE:
        raise OfflineLockError("only offline_injected_only transports are permitted")


def build_cash_order_request(
    account_no: str,
    account_prod: str,
    *,
    side: str,
    symbol: str,
    quantity: int,
    price_krw: int | str | Decimal,
    order_type: str = "00",
    exchange: str = "KRX",
    enforce_krx_tick: bool = True,
    enforce_limit_only: bool = True,
    instrument_type: str = "stock",
) -> dict:
    """Build an official KIS `order-cash` request (`TTTC0012U` buy / `TTTC0011U` sell)."""
    cano, acnt = _validate_account(account_no, account_prod)
    if side not in {"buy", "sell"}:
        raise ContractViolationError("side must be 'buy' or 'sell'")
    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
        raise ContractViolationError("symbol must be a 6-character KRX code")
    if exchange != "KRX":
        raise ContractViolationError("explicit EXCG_ID_DVSN_CD='KRX' required")
    if enforce_limit_only and order_type != "00":
        raise ContractViolationError("only limit orders (ORD_DVSN='00') are permitted")
    qty = _positive_int(quantity, "quantity")
    px = _positive_price_int(price_krw, "price_krw")
    if enforce_krx_tick and not krx_market_rules.is_valid_krx_tick(px, instrument_type=instrument_type):
        raise ContractViolationError(f"invalid_krx_tick:{px}")
    tr_id = TR_CASH_BUY if side == "buy" else TR_CASH_SELL
    return {
        "method": "POST",
        "path": ENDPOINT_ORDER_CASH,
        "headers": {"tr_id": tr_id, "tr_cont": ""},
        "body": {
            "CANO": cano,
            "ACNT_PRDT_CD": acnt,
            "PDNO": symbol,
            "ORD_DVSN": order_type,
            "ORD_QTY": str(qty),
            "ORD_UNPR": str(px),
            "EXCG_ID_DVSN_CD": exchange,
        },
        "order_authorized": False,
    }


def build_cancel_request(
    account_no: str,
    account_prod: str,
    *,
    org_branch: str,
    org_order_no: str,
    quantity: int,
    exchange: str = "KRX",
) -> dict:
    """Build an official KIS `order-rvsecncl` full-or-qty cancel request (`TTTC0013U`)."""
    cano, acnt = _validate_account(account_no, account_prod)
    if not isinstance(org_branch, str) or not org_branch.strip():
        raise ContractViolationError("org_branch is required")
    if not isinstance(org_order_no, str) or not org_order_no.strip():
        raise ContractViolationError("org_order_no is required")
    if exchange != "KRX":
        raise ContractViolationError("explicit EXCG_ID_DVSN_CD='KRX' required")
    qty = _positive_int(quantity, "quantity")
    return {
        "method": "POST",
        "path": ENDPOINT_ORDER_CANCEL,
        "headers": {"tr_id": TR_ORDER_RVSECNCL, "tr_cont": ""},
        "body": {
            "CANO": cano,
            "ACNT_PRDT_CD": acnt,
            "KRX_FWDG_ORD_ORGNO": org_branch,
            "ORGN_ODNO": org_order_no,
            "ORD_DVSN": "00",
            "RVSE_CNCL_DVSN_CD": "02",
            "ORD_QTY": str(qty),
            "ORD_UNPR": "0",
            "QTY_ALL_ORD_YN": "N",
            "EXCG_ID_DVSN_CD": exchange,
        },
        "order_authorized": False,
    }


def build_daily_fills_request(
    account_no: str,
    account_prod: str,
    *,
    start_date: str,
    end_date: str,
    fk100: str = "",
    nk100: str = "",
    tr_cont: str = "",
    exchange: str = "KRX",
) -> dict:
    """Build an official KIS `inquire-daily-ccld` request (`TTTC0081R`)."""
    cano, acnt = _validate_account(account_no, account_prod)
    if not (isinstance(start_date, str) and len(start_date) == 8 and start_date.isdigit()):
        raise ContractViolationError("start_date must be YYYYMMDD")
    if not (isinstance(end_date, str) and len(end_date) == 8 and end_date.isdigit()):
        raise ContractViolationError("end_date must be YYYYMMDD")
    if exchange != "KRX":
        raise ContractViolationError("explicit EXCG_ID_DVSN_CD='KRX' required")
    return {
        "method": "GET",
        "path": ENDPOINT_DAILY_CCLD,
        "headers": {"tr_id": TR_DAILY_CCLD, "tr_cont": tr_cont},
        "params": {
            "CANO": cano,
            "ACNT_PRDT_CD": acnt,
            "INQR_STRT_DT": start_date,
            "INQR_END_DT": end_date,
            "SLL_BUY_DVSN_CD": "00",
            "INQR_DVSN": "00",
            "PDNO": "",
            "CCLD_DVSN": "00",
            "ORD_GNO_BRNO": "",
            "ODNO": "",
            "INQR_DVSN_3": "00",
            "INQR_DVSN_1": "",
            "CTX_AREA_FK100": fk100,
            "CTX_AREA_NK100": nk100,
            "EXCG_ID_DVSN_CD": exchange,
        },
        "order_authorized": False,
    }


def build_balance_request(
    account_no: str,
    account_prod: str,
    *,
    fk100: str = "",
    nk100: str = "",
    tr_cont: str = "",
) -> dict:
    """Build an official KIS `inquire-balance` request (`TTTC8434R`)."""
    cano, acnt = _validate_account(account_no, account_prod)
    return {
        "method": "GET",
        "path": ENDPOINT_BALANCE,
        "headers": {"tr_id": TR_BALANCE, "tr_cont": tr_cont},
        "params": {
            "CANO": cano,
            "ACNT_PRDT_CD": acnt,
            "AFHR_FLPR_YN": "N",
            "OFL_YN": "",
            "INQR_DVSN": "02",
            "UNPR_DVSN": "01",
            "FUND_STTL_ICLD_YN": "N",
            "FNCG_AMT_AUTO_RDPT_YN": "N",
            "PRCS_DVSN": "01",
            "CTX_AREA_FK100": fk100,
            "CTX_AREA_NK100": nk100,
        },
        "order_authorized": False,
    }


class KISContractExecutor:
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

    def _paginate(self, builder: Callable[..., dict], list_key: str) -> list[dict]:
        rows: list[dict] = []
        seen_cursors: set[tuple[str, str]] = set()
        fk100, nk100, tr_cont = "", "", ""
        for _page in range(self.max_pages):
            req = builder(fk100=fk100, nk100=nk100, tr_cont=tr_cont)
            resp = self._call_transport(req)
            if resp.get("rt_cd") != "0":
                raise ContractViolationError(f"query failed with rt_cd={resp.get('rt_cd')}: {resp.get('msg_cd')}")
            page_rows = resp.get(list_key)
            if not isinstance(page_rows, list):
                raise ContractViolationError(f"expected list in response.{list_key}")
            rows.extend(page_rows)
            resp_cont = str(resp.get("tr_cont") or "").strip()
            if resp_cont not in {"F", "M"}:
                return rows
            next_fk = str(resp.get("ctx_area_fk100", resp.get("CTX_AREA_FK100", "")))
            next_nk = str(resp.get("ctx_area_nk100", resp.get("CTX_AREA_NK100", "")))
            cursor = (next_fk, next_nk)
            if not (next_fk or next_nk) or cursor in seen_cursors:
                raise PaginationStalledError(f"pagination cursor stalled with tr_cont={resp_cont}: {cursor}")
            seen_cursors.add(cursor)
            fk100, nk100, tr_cont = next_fk, next_nk, "N"
        raise PaginationStalledError(f"pagination exceeded max_pages={self.max_pages}")

    def fetch_all_daily_fills(self, start_date: str, end_date: str) -> list[dict]:
        """Fetch all daily orders/fills (`TTTC0081R`) following F/M vs D/E pagination safely."""
        return self._paginate(
            lambda **kw: build_daily_fills_request(
                self.account_no, self.account_prod, start_date=start_date, end_date=end_date, **kw
            ),
            "output1",
        )

    def fetch_all_balance(self) -> list[dict]:
        """Fetch all holdings (`TTTC8434R`) following F/M vs D/E pagination safely."""
        return self._paginate(
            lambda **kw: build_balance_request(self.account_no, self.account_prod, **kw),
            "output1",
        )

    def reconcile_account(self, start_date: str, end_date: str, *, at: str | None = None) -> dict:
        """Reconcile broker fills + balance, enforce non-regression, clear boot lock & uncertain intents."""
        fills_rows = self.fetch_all_daily_fills(start_date, end_date)
        balance_rows = self.fetch_all_balance()

        untracked_orders: list[str] = []
        matched_uncertain: list[str] = []

        for row in fills_rows:
            odno = str(row.get("odno") or row.get("ODNO") or "").strip()
            if not odno:
                raise ContractViolationError("daily fill row missing ODNO")
            symbol = str(row.get("pdno") or row.get("PDNO") or "").strip()
            qty = int(row.get("ord_qty", row.get("ORD_QTY", 0)))
            filled = int(row.get("tot_ccld_qty", row.get("TOT_CCLD_QTY", 0)))
            canceled = int(row.get("cncl_cfrm_qty", row.get("CNCL_CFRM_QTY", 0)))
            rmn_raw = row.get("rmn_qty", row.get("RMN_QTY"))
            if rmn_raw is not None and str(rmn_raw).strip() != "":
                rmn = _nonneg_int(int(rmn_raw), "rmn_qty")
                # Live KIS TTTC0081R may keep cncl_cfrm_qty="0" on canceled parents while setting rmn_qty="0".
                canceled = max(canceled, max(0, qty - filled - rmn))
            orgn_odno = str(row.get("orgn_odno") or row.get("ORGN_ODNO") or "").strip()
            dvsn_name = str(row.get("sll_buy_dvsn_cd_name") or "").strip()
            is_cancel_order = bool(
                orgn_odno and ("취소" in dvsn_name or str(row.get("cncl_yn") or "").strip().upper() == "Y")
            )
            if is_cancel_order:
                canceled = max(canceled, max(0, qty - filled))
            side_code = str(row.get("sll_buy_dvsn_cd") or row.get("SLL_BUY_DVSN_CD") or "")
            side = "sell" if side_code == "01" else ("buy" if side_code == "02" else str(row.get("side", "")))
            client_id = row.get("client_id")
            if client_id is None and odno in self.orders:
                client_id = self.orders[odno].get("client_id")

            # Enforce cumulative monotonicity against prior broker snapshot.
            prior = self.orders.get(odno)
            if prior is not None:
                if filled < prior["filled"] or canceled < prior["canceled"]:
                    raise ReconciliationRegressionError(
                        f"broker order {odno} regressed: {(prior['filled'], prior['canceled'])} -> {(filled, canceled)}"
                    )

            state = reconcile_exit(qty, qty, filled=filled, canceled=canceled)
            if client_id is None and odno not in self.orders and not is_cancel_order:
                untracked_orders.append(odno)

            order_entry = {
                "odno": odno,
                "orgno": str(row.get("ord_gno_brno") or row.get("ORD_GNO_BRNO") or ""),
                "client_id": client_id,
                "symbol": symbol,
                "side": side,
                "quantity": qty,
                "filled": state["filled"],
                "canceled": canceled,
                "active": state["active"],
            }
            if is_cancel_order:
                order_entry["is_cancel_order"] = True
                order_entry["orgn_odno"] = orgn_odno
            self.orders[odno] = order_entry
            if client_id in self.uncertain_intents:
                intent = self.uncertain_intents.pop(client_id)
                matched_uncertain.append(client_id)
                self.submit_receipts[client_id] = {
                    "status": "reconciled_accepted",
                    "client_id": client_id,
                    "odno": odno,
                    "filled": state["filled"],
                    "canceled": canceled,
                    "order_authorized": False,
                }
                if (
                    self.approval_db is not None
                    and self.approval_secret is not None
                    and client_id not in self._consumed_clients
                    and not (isinstance(intent.get("mandate_id"), str) and intent.get("mandate_id"))
                ):
                    ts = at or f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:8]}T12:00:00+09:00"
                    auth = approval_ledger.authorize_execution_intent(
                        self.approval_db,
                        self.approval_secret,
                        intent,
                        at=ts,
                        consume=True,
                    )
                    if auth["authorized"]:
                        self._consumed_clients.add(client_id)

        dropped_uncertain: list[str] = []
        for cid in list(self.uncertain_intents):
            self.uncertain_intents.pop(cid)
            dropped_uncertain.append(cid)
            self.submit_receipts[cid] = {
                "status": "reconciled_not_found_at_broker",
                "client_id": cid,
                "order_authorized": False,
            }

        positions: dict[str, int] = {}
        for item in balance_rows:
            sym = str(item.get("pdno") or item.get("PDNO") or "").strip()
            hqty = _nonneg_int(int(item.get("hldg_qty", item.get("HLDG_QTY", 0))), "hldg_qty")
            if sym:
                positions[sym] = hqty
        self.positions = positions
        self.boot_reconcile_required = False
        self._persist_state()

        return {
            "orders": {k: dict(v) for k, v in self.orders.items()},
            "positions": dict(self.positions),
            "resolved_uncertain": matched_uncertain,
            "absent_uncertain": dropped_uncertain,
            "untracked_orders": sorted(untracked_orders),
            "reconciled": not bool(self.uncertain_intents),
            "order_authorized": False,
        }
