"""Offline-locked KIS execution contract constants, exceptions, and request builders."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Callable

from datetime import datetime
from typing import Any

from runtime.core import krx_market_rules
from runtime.core.common import SYMBOL, is_vi_active, timestamp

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
