"""Offline SDK request audit against KIS's f098dc73 official domestic-stock samples."""

from datetime import date
from importlib.metadata import PackageNotFoundError, version
import json
from types import SimpleNamespace
from unittest.mock import patch


def main():
    try:
        sdk_ver = version("python-kis")
    except PackageNotFoundError:
        print(json.dumps({
            "status": "not_installed_in_current_env",
            "official_commit": "f098dc73cd418042d74f3c09c8dc6b80ee50f6a0",
            "broker_calls": 0,
            "verdict": "keep_stdlib_kis_contract_as_sole_authority",
        }, indent=2))
        return 0

    # The SDK receives synthetic inputs and a fake fetch object with no network transport.
    with patch("socket.socket.connect", side_effect=AssertionError("network disabled")):
        from pykis.api.account.balance import domestic_balance
        from pykis.api.account.daily_order import domestic_daily_orders
        from pykis.api.account.order import domestic_order
        from pykis.api.account.order_modify import domestic_cancel_order

        class FinalPage(dict):
            is_last = True

        def fetch(_path, **request):
            return FinalPage(api=request["api"], fields={**request.get("params", {}), **request.get("body", {})})

        fixture = SimpleNamespace(virtual=False, fetch=fetch)
        account = "00000000-01"
        order = SimpleNamespace(branch="00000", number="0000000000", symbol="000000", account_number=account)
        rows = [
            ("buy", domestic_order(fixture, account, order.symbol, price=100, qty=1), "TTTC0012U", True),
            ("sell", domestic_order(fixture, account, order.symbol, order="sell", price=100, qty=1), "TTTC0011U", True),
            ("cancel", domestic_cancel_order(fixture, order), "TTTC0013U", True),
            ("fills", domestic_daily_orders(fixture, account, date.today()), "TTTC0081R", True),
            ("balance", domestic_balance(fixture, account), "TTTC8434R", False),
        ]

    result = {
        "sdk_version": sdk_ver,
        "official_commit": "f098dc73cd418042d74f3c09c8dc6b80ee50f6a0",
        "broker_calls": 0,
        "requests": [],
    }
    for operation, actual, expected, exchange in rows:
        expected_exchange = "KRX" if exchange else None
        actual_exchange = actual["fields"].get("EXCG_ID_DVSN_CD")
        result["requests"].append({
            "operation": operation,
            "sdk_tr_id": actual["api"],
            "documented_tr_id": expected,
            "sdk_exchange": actual_exchange,
            "documented_exchange": expected_exchange,
            "matches": actual["api"] == expected and actual_exchange == expected_exchange,
        })
    result["verdict"] = (
        "compatible_for_read_adapter_only"
        if all(row["matches"] for row in result["requests"])
        else "keep_stdlib_kis_contract_as_sole_authority"
    )
    print(json.dumps(result, indent=2))
    return 0 if all(row["matches"] for row in result["requests"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
