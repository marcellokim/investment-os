"""Offline, read-only synthetic replay. This is not a strategy or order path."""
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

DEFAULT_FIXTURE = Path(__file__).with_name("synthetic-swing-v1.json")


def _time(value):
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None:
        raise ValueError("fixture timestamps must include a UTC offset")
    return result


def _price(value):
    if not isinstance(value, str):
        raise ValueError("fixture prices must be decimal strings")
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("invalid fixture price") from exc
    if not result.is_finite() or result <= 0:
        raise ValueError("fixture prices must be finite and positive")
    return result


def evaluate(plan, check_at, bar, *, fill=None, halted=False):
    """Evaluate one frozen close-based synthetic condition, without acting."""
    now = _time(check_at)
    start, end = _time(plan["valid_from"]), _time(plan["valid_until"])
    if halted or plan["market_permission"] == "denied":
        return "new_risk_blocked"
    if now >= end:
        return "expired"
    if now < start:
        return "not_yet_valid"
    if plan["market_permission"] != "allowed":
        return "information_missing"
    if bar is None or any(bar.get(k) != plan[k] for k in ("asset", "venue", "session")):
        return "information_missing"
    if not {"observed_at", "available_at", "price", "final"} <= bar.keys():
        return "information_missing"
    observed, available, close_at = _time(bar["observed_at"]), _time(bar["available_at"]), _time(plan["bar_end"])
    if not start <= observed <= available <= now:
        return "information_missing"
    if bar["final"] is False and observed <= close_at:
        return "awaiting_final_close"
    if bar["final"] is not True or observed != close_at:
        return "information_missing"
    if _price(bar["price"]) <= _price(plan["trigger"]):
        return "not_confirmed"
    if fill is None:
        return "confirmed_no_fill"
    if any(fill.get(k) != plan[k] for k in ("asset", "venue", "session")):
        return "ineligible_fill_observation"
    if not {"at", "available_at", "price"} <= fill.keys():
        return "information_missing"
    fill_at = _time(fill["at"])
    # The frozen fixture specifies one exact slot, not a search for a favorable later price.
    if fill_at != _time(plan["first_fill_at"]) or not available < fill_at <= now:
        return "ineligible_fill_observation"
    fill_available = _time(fill["available_at"])
    if fill_available < fill_at:
        return "information_missing"
    if fill_available > now:
        return "fill_not_published"
    fill_price = _price(fill["price"])
    if "protect" in plan and fill_price <= _price(plan["protect"]):
        return "price_at_or_below_protection"
    if fill_price > _price(plan["cap"]):
        return "price_above_cap"
    return "eligible_fixture_price"


def reconcile_exit(initial, quantity, *, filled, canceled):
    """Check synthetic cumulative quantities. A request alone is not a cancellation."""
    if any(type(n) is not int or n < 0 for n in (initial, quantity, filled, canceled)):
        raise ValueError("fixture quantities must be nonnegative integers")
    if not 0 < quantity <= initial or filled + canceled > quantity:
        raise ValueError("inconsistent fixture quantities")
    return {
        "held": initial - filled, "active": quantity - filled - canceled,
        "filled": filled, "canceled": canceled, "fully_filled": filled == quantity,
    }


def run_fixture(path):
    fixture = json.loads(path.read_text(encoding="utf-8"))
    if fixture["kind"] != "synthetic":
        raise ValueError("only synthetic inputs are supported")
    rows = []
    for event in fixture["observations"]:
        bar = {**fixture["close"], **event.get("bar", {})}
        result = evaluate(fixture["plan"], event["check_at"], bar,
                          fill=event.get("fill"), halted=event.get("halted", False))
        rows.append({"id": event["id"], "result": result, "passed": result == event["expected"]})
    for event in fixture["reconciliation"]:
        result = reconcile_exit(event["initial"], event["quantity"],
                                filled=event["filled"], canceled=event["canceled"])
        rows.append({"id": event["id"], "result": result, "passed": result == event["expected"]})
    if not rows or len({row["id"] for row in rows}) != len(rows):
        raise ValueError("fixture cases must be present and uniquely named")
    return rows


def main():
    rows = run_fixture(DEFAULT_FIXTURE)
    print(json.dumps({"kind": "synthetic-only", "cases": rows}, indent=2))
    return 0 if all(row["passed"] for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
