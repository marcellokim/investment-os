"""Net-overhead, discipline, and blocked-trade counterfactual CIO telemetry (02 §1.2)."""

from __future__ import annotations

from contextlib import closing
from decimal import Decimal, InvalidOperation
from pathlib import Path
import sqlite3

from runtime.core import mnf_operations as mnf
from runtime.core.mnf_review import error_severity
from runtime.core.common import read

DEFAULT_THRESHOLDS = {
    "max_avg_minutes_per_session": "30",
    "max_survival_violations": 0,
    "max_alerts_per_session": "6",
    "max_plan_deviations": 0,
}


def _dec_or_none(raw: object) -> Decimal | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = Decimal(str(raw))
    except InvalidOperation:
        return None
    return val if val.is_finite() else None


def compute_operational_kpis(
    store: Path,
    *,
    days: list[str] | tuple[str, ...] | None = None,
    chat_id: str | None = None,
    thresholds: dict | None = None,
) -> dict:
    """Aggregate read-only CIO overhead, discipline, delivery noise, and counterfactual metrics."""
    store = Path(store)
    active_thresholds = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    days_dir = store / "mnf" / "days"

    day_names: list[str]
    if days is not None:
        day_names = sorted(set(days))
    elif days_dir.is_dir():
        day_names = sorted(p.name for p in days_dir.iterdir() if p.is_dir() and (p / "plan.json").is_file())
    else:
        day_names = []

    sessions_total = 0
    reviewed_sessions = 0
    total_minutes = 0
    measured_minute_days = 0
    missed_checks = 0
    intraday_interventions = 0
    plan_deviations = 0
    total_actions = 0
    followed_actions = 0
    survival_violations = 0

    blocked_count = 0
    net_blocked_r = Decimal(0)
    saved_loss_r = Decimal(0)
    missed_winner_r = Decimal(0)

    for day in day_names:
        day_path = days_dir / day
        plan_file = day_path / "plan.json"
        if not plan_file.is_file():
            continue
        book = read(plan_file)
        sessions_total += 1

        post_rows = sorted(
            (read(p) for p in (day_path / "post_close").glob("*.json")),
            key=lambda row: row["value"]["evidence"]["available_at"],
        ) if (day_path / "post_close").is_dir() else []
        matching_post = [row for row in post_rows if row.get("plan_id") == book.get("plan_id")]
        if matching_post:
            reviewed_sessions += 1
            latest = matching_post[-1]["value"]
            metrics = latest.get("metrics") or {}
            if type(metrics.get("minutes")) is int:
                total_minutes += metrics["minutes"]
                measured_minute_days += 1
            for field, acc_name in (
                ("missed_checks", "missed_checks"),
                ("intraday_interventions", "intraday_interventions"),
                ("plan_deviations", "plan_deviations"),
            ):
                val = metrics.get(field)
                if type(val) is int:
                    if acc_name == "missed_checks":
                        missed_checks += val
                    elif acc_name == "intraday_interventions":
                        intraday_interventions += val
                    else:
                        plan_deviations += val

            for action in latest.get("actions") or ():
                total_actions += 1
                if action.get("adherence") in {"followed", "adaptation"}:
                    followed_actions += 1
                for code in action.get("error_codes") or ():
                    if error_severity(code) == 4:
                        survival_violations += 1

        out_dir = day_path / "outcome"
        if out_dir.is_dir():
            for p in sorted(out_dir.glob("*.json")):
                row = read(p)
                if row.get("plan_id") != book.get("plan_id"):
                    continue
                for cand in row.get("value", {}).get("blocked_candidates") or ():
                    r_val = _dec_or_none(cand.get("hypothetical_r") if isinstance(cand, dict) else None)
                    if r_val is None:
                        continue
                    blocked_count += 1
                    net_blocked_r += r_val
                    if r_val < 0:
                        saved_loss_r += -r_val
                    elif r_val > 0:
                        missed_winner_r += r_val

    delivery_summary = {"sent": 0, "pending": 0, "uncertain": 0, "expired": 0, "rejected": 0}
    delivery_db = store / "delivery.sqlite3"
    if delivery_db.is_file():
        with closing(sqlite3.connect(delivery_db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if chat_id is None:
                rows = db.execute("SELECT status, count(*) FROM delivery GROUP BY status").fetchall()
            else:
                rows = db.execute(
                    "SELECT status, count(*) FROM delivery WHERE chat_id = ? GROUP BY status",
                    (chat_id,),
                ).fetchall()
            for status_key, cnt in rows:
                delivery_summary[str(status_key)] = int(cnt)

    avg_minutes = (
        f"{(Decimal(total_minutes) / Decimal(measured_minute_days)):.2f}"
        if measured_minute_days > 0
        else None
    )
    adherence_pct = (
        f"{(Decimal(followed_actions) / Decimal(total_actions) * Decimal(100)):.1f}"
        if total_actions > 0
        else None
    )
    alerts_total = delivery_summary.get("sent", 0) + delivery_summary.get("pending", 0)
    alerts_per_session = (
        f"{(Decimal(alerts_total) / Decimal(sessions_total)):.2f}"
        if sessions_total > 0
        else "0.00"
    )

    overhead_alarms: list[str] = []
    if avg_minutes is not None and Decimal(avg_minutes) > Decimal(str(active_thresholds["max_avg_minutes_per_session"])):
        overhead_alarms.append("review_minutes_exceeded")
    if survival_violations > int(active_thresholds["max_survival_violations"]):
        overhead_alarms.append("survival_violations_present")
    if Decimal(alerts_per_session) > Decimal(str(active_thresholds["max_alerts_per_session"])):
        overhead_alarms.append("alert_noise_ratio_exceeded")
    if plan_deviations > int(active_thresholds["max_plan_deviations"]):
        overhead_alarms.append("plan_deviations_exceeded")

    _ = mnf.METRICS  # anchor alignment with operational schema
    return {
        "sessions_total": sessions_total,
        "reviewed_sessions": reviewed_sessions,
        "total_review_minutes": total_minutes,
        "avg_minutes_per_session": avg_minutes,
        "missed_checks": missed_checks,
        "intraday_interventions": intraday_interventions,
        "plan_deviations": plan_deviations,
        "process_adherence_pct": adherence_pct,
        "survival_violation_count": survival_violations,
        "delivery_summary": delivery_summary,
        "alerts_per_session": alerts_per_session,
        "blocked_trade_counterfactual": {
            "count": blocked_count,
            "net_blocked_r": f"{net_blocked_r:.2f}",
            "saved_loss_r": f"{saved_loss_r:.2f}",
            "missed_winner_r": f"{missed_winner_r:.2f}",
        },
        "overhead_alarms": overhead_alarms,
        "thresholds": active_thresholds,
        "order_authorized": False,
    }
