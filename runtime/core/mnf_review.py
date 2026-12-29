"""Dual-blind weekly review & calibration analyzer for MNF Stage-1.

Supports outcome-blind 2x2 review (B08), ticker/cost-blind portfolio risk inspection (Z06),
Severity-4 survival violation surfacing, failure clustering -> conditional prohibitions &
structural constraints, and Freeze Window tracking. Research/review only; never authorizes orders.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from decimal import Context, Decimal, InvalidOperation, localcontext
from pathlib import Path

from runtime.core import mnf_operations as mnf
from runtime.core.common import now, read, session, timestamp

SURVIVAL_CODES = frozenset({"R1", "R2", "R3", "L1", "L2", "L3", "H2"})
VIOLATION_CODES = frozenset({"E1", "E2", "E3", "E4", "E5", "H1", "H3", "T1", "T2", "T3"})
IMPROVEMENT_CODES = frozenset({"M1", "M2", "S1", "S2", "P1", "P2"})
OBSERVATION_CODES = frozenset({"O1", "O2", "O3", "O4"})

ERROR_LABELS = {
    "M": "시장·업종",
    "S": "종목 선정",
    "P": "진입 위치",
    "E": "진입 규율",
    "R": "비중·위험",
    "L": "손절·재진입",
    "H": "보유 관리",
    "T": "익절·보호",
    "O": "운용 과정",
}


def error_severity(code: str) -> int:
    """Return MNF 4-level error severity (4=survival, 3=violation, 2=improvement, 1=observation)."""
    if code in SURVIVAL_CODES:
        return 4
    if code in VIOLATION_CODES:
        return 3
    if code in IMPROVEMENT_CODES:
        return 2
    if code in OBSERVATION_CODES:
        return 1
    raise ValueError(f"unknown MNF error code: {code}")


def _to_dec(value) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        dec = Decimal(str(value))
    except InvalidOperation:
        return None
    return dec if dec.is_finite() else None


def _compute_drawdown_metrics(r_series: list[Decimal]) -> dict:
    if not r_series:
        return {
            "trade_count": 0,
            "cumulative_r": "0.00",
            "max_drawdown_r": "0.00",
            "peak_recovery_trades": None,
            "unrecovered": False,
        }
    with localcontext(Context(prec=38)):
        cum = Decimal(0)
        peak = Decimal(0)
        max_dd = Decimal(0)
        trades_in_dd = 0
        completed_recoveries: list[int] = []
        for r_val in r_series:
            cum += r_val
            if cum >= peak:
                if trades_in_dd > 0:
                    completed_recoveries.append(trades_in_dd)
                    trades_in_dd = 0
                peak = cum
            else:
                trades_in_dd += 1
                dd = peak - cum
                if dd > max_dd:
                    max_dd = dd
        unrecovered = cum < peak
        max_recovery = max(completed_recoveries) if completed_recoveries else (0 if not unrecovered else None)
        return {
            "trade_count": len(r_series),
            "cumulative_r": f"{cum:.2f}",
            "max_drawdown_r": f"{max_dd:.2f}",
            "peak_recovery_trades": max_recovery,
            "current_underwater_trades": trades_in_dd,
            "unrecovered": unrecovered,
        }


def analyze_week(
    root: Path,
    monday: str,
    *,
    at: str | None = None,
    reveal_outcomes: bool = False,
    freeze_window_min_trades: int = 10,
) -> dict:
    """Analyze a Mon-Fri week with dual-blind guarantees, severity surfacing, and clustering."""
    start = date.fromisoformat(session(monday))
    if start.weekday() != 0:
        raise ValueError("week starts on Monday")
    if type(reveal_outcomes) is not bool:
        raise ValueError("reveal_outcomes must be a boolean")
    if type(freeze_window_min_trades) is not int or freeze_window_min_trades < 1:
        raise ValueError("freeze_window_min_trades must be a positive integer")

    at_ts = timestamp(at or mnf.now())
    if at_ts > timestamp(now()):
        raise ValueError("cannot view a future weekly analysis")

    root = Path(root)
    sunday = start + timedelta(days=6)
    days_dir = root / "mnf" / "days"
    week_review_file = root / "mnf" / "weeks" / monday / "review.json"
    if week_review_file.is_file():
        stored_week = read(week_review_file)
        candidate_days = list(stored_week["review"]["trading_days"])
    elif days_dir.is_dir():
        candidate_days = sorted(
            p.name
            for p in days_dir.iterdir()
            if p.is_dir()
            and (p / "plan.json").is_file()
            and monday <= p.name <= sunday.isoformat()
        )
    else:
        candidate_days = []

    sessions = []
    missing_sessions = []
    survival_violations = []
    severity_counts = Counter({1: 0, 2: 0, 3: 0, 4: 0})
    error_counts = Counter()
    cluster_counts = Counter()
    adherence_counts = Counter()
    non_entry_counts = Counter()

    all_r_series: list[Decimal] = []
    technique_buckets: dict[tuple[str, str], list[Decimal]] = {}
    outcome_pair_rows: list[tuple[str, Decimal]] = []
    fill_time_audit = Counter({"broker_actual": 0, "bar_estimated": 0, "unknown": 0})
    missing_initial_r_trades = 0

    latest_plan = None
    latest_day = None
    latest_close = None
    latest_intra = None
    total_actions = 0

    for day in candidate_days:
        try:
            day_path, book, _ = mnf._read_day(root, day, at_ts.isoformat())
        except (FileNotFoundError, ValueError):
            missing_sessions.append(day)
            continue
        plan = book["plan"]
        latest_plan = plan
        latest_day = day
        market_grade = plan["market"].get("grade") or plan["market"].get("permission", "unknown")

        closing_review = mnf._closing_review(day_path, book, at_ts) if at_ts >= timestamp(plan["session"]["close"]) else None
        intra_rows = mnf._visible(day_path, "intraday", at_ts, book)
        if intra_rows:
            latest_intra = intra_rows[-1]
        if closing_review is None:
            missing_sessions.append(day)
            if reveal_outcomes:
                raise ValueError("record process reviews before revealing weekly outcomes")
            continue
        latest_close = closing_review
        sessions.append({"day": day, "plan_id": book["plan_id"], "market_grade": market_grade})

        if plan.get("entry") is None:
            non_entry_counts[plan.get("no_entry_reason") or "no_entry_plan"] += 1

        for action in closing_review["value"]["actions"]:
            total_actions += 1
            adherence = action["adherence"]
            adherence_counts[adherence] += 1
            codes = action.get("error_codes") or []
            if not codes and adherence == "followed":
                pass
            for code in codes:
                sev = error_severity(code)
                severity_counts[sev] += 1
                error_counts[code] += 1
                cluster_counts[(market_grade, code)] += 1
            if any(error_severity(code) == 4 for code in codes):
                survival_violations.append({
                    "day": day,
                    "market_grade": market_grade,
                    "symbol": action["symbol"],
                    "reported_action": action["reported_action"],
                    "error_codes": [c for c in codes if error_severity(c) == 4],
                    "reason": action["reason"],
                })

        if reveal_outcomes:
            outcomes = mnf._visible(day_path, "outcome", at_ts, book)
            if outcomes:
                out_val = outcomes[-1]["value"]
                entry_obj = plan.get("entry") or {}
                tech_obj = entry_obj.get("technique") or {}
                tech_family = tech_obj.get("family", "unspecified")
                trades = out_val.get("trades")
                if isinstance(trades, list) and trades:
                    for tr in trades:
                        if not isinstance(tr, dict):
                            continue
                        fts = tr.get("fill_time_source")
                        if fts in ("broker_actual", "bar_estimated"):
                            fill_time_audit[fts] += 1
                        else:
                            fill_time_audit["unknown"] += 1
                        r_dec = _to_dec(tr.get("r_multiple"))
                        if r_dec is None:
                            if tr.get("initial_r_krw") is None:
                                missing_initial_r_trades += 1
                            continue
                        all_r_series.append(r_dec)
                        tr_adh = tr.get("adherence", "unknown")
                        outcome_pair_rows.append((tr_adh, r_dec))
                        tr_tech = tr.get("technique_family") or tech_family
                        tr_grade = tr.get("market_grade") or market_grade
                        technique_buckets.setdefault((tr_tech, tr_grade), []).append(r_dec)
                elif (r_dec := _to_dec(out_val.get("r_multiple"))) is not None:
                    all_r_series.append(r_dec)
                    day_adh = (
                        closing_review["value"]["actions"][0]["adherence"]
                        if closing_review["value"]["actions"]
                        else "unknown"
                    )
                    outcome_pair_rows.append((day_adh, r_dec))
                    technique_buckets.setdefault((tech_family, market_grade), []).append(r_dec)

    followed_total = adherence_counts["followed"] + adherence_counts["adaptation"]
    deviation_total = adherence_counts["deviation"]
    unknown_total = adherence_counts["unknown"]
    process_adherence_pct = (
        f"{Decimal(followed_total) / Decimal(total_actions) * 100:.1f}" if total_actions > 0 else None
    )

    if reveal_outcomes:
        matrix = {
            "followed_positive": 0,
            "followed_nonpositive": 0,
            "deviation_positive": 0,
            "deviation_nonpositive": 0,
        }
        for adh, r_dec in outcome_pair_rows:
            is_pos = r_dec > 0
            if adh in {"followed", "adaptation"}:
                matrix["followed_positive" if is_pos else "followed_nonpositive"] += 1
            elif adh == "deviation":
                matrix["deviation_positive" if is_pos else "deviation_nonpositive"] += 1
        two_by_two = {
            "blind": False,
            "followed_or_adapted": followed_total,
            "deviation": deviation_total,
            "unknown": unknown_total,
            "matrix": matrix,
        }
        expectancy_by_technique_grade = {}
        for (tech, grade), vals in sorted(technique_buckets.items()):
            wins = sum(1 for v in vals if v > 0)
            avg_r = sum(vals) / Decimal(len(vals))
            expectancy_by_technique_grade[f"{tech}|{grade}"] = {
                "technique_family": tech,
                "market_grade": grade,
                "trades": len(vals),
                "win_rate_pct": f"{Decimal(wins) / Decimal(len(vals)) * 100:.1f}",
                "avg_r": f"{avg_r:.2f}",
            }
        drawdown_metrics = _compute_drawdown_metrics(all_r_series)
    else:
        two_by_two = {
            "blind": True,
            "followed_or_adapted": followed_total,
            "deviation": deviation_total,
            "unknown": unknown_total,
            "matrix": None,
        }
        expectancy_by_technique_grade = None
        drawdown_metrics = {"blind": True}

    # Z06: strictly ticker-blind and cost/purchase-price-blind portfolio risk table
    latest_checks = {}
    if latest_close is not None:
        latest_checks.update(latest_close["value"].get("checks") or {})
    elif latest_intra is not None:
        latest_checks.update(latest_intra["value"].get("checks") or {})

    portfolio_risk_blind_z06 = []
    if latest_plan is not None and latest_day is not None:
        latest_day_d = date.fromisoformat(latest_day)
        for idx, holding in enumerate(latest_plan.get("holdings", ()), 1):
            sym = holding["symbol"]
            stop_prices = [
                Decimal(str(cond["price"]))
                for cond in holding.get("conditions", ())
                if cond.get("op") in {"lt", "le"} and cond.get("action") == "exit"
            ]
            nearest_stop = max(stop_prices) if stop_prices else None
            obs = latest_checks.get(sym)
            ref_px = _to_dec(obs.get("price")) if isinstance(obs, dict) and obs.get("state") == "traded" else None
            dist_pct = None
            if nearest_stop is not None and ref_px is not None and ref_px > 0:
                dist_pct = f"{(ref_px - nearest_stop) / ref_px * 100:.2f}"
            entry_date = holding.get("entry_date")
            holding_days = (latest_day_d - date.fromisoformat(entry_date)).days if isinstance(entry_date, str) else None
            dl = holding.get("reaction_deadline")
            time_stop_due = False
            if isinstance(dl, str):
                time_stop_due = mnf._deadline_reached(dl, timestamp(f"{latest_day}T15:30:00+09:00"))
            portfolio_risk_blind_z06.append({
                "slot": f"POS-{idx:02d}",
                "group": holding.get("group") or "unclassified",
                "state": holding.get("state") or "unspecified",
                "initial_r_krw": holding.get("initial_r_krw"),
                "distance_to_protect_pct": dist_pct,
                "holding_days": holding_days,
                "time_stop_due": time_stop_due,
            })

    # Cluster failures -> top 2 conditional prohibitions & structural constraints
    ranked_clusters = sorted(
        (
            (error_severity(code), count, grade, code)
            for (grade, code), count in cluster_counts.items()
            if count >= 2 or error_severity(code) == 4
        ),
        key=lambda item: (-item[0], -item[1], item[2], item[3]),
    )[:2]
    proposed_prohibitions = []
    proposed_constraints = []
    for sev, count, grade, code in ranked_clusters:
        group_name = ERROR_LABELS.get(code[:1], "운용")
        if sev == 4:
            proposed_prohibitions.append(
                f"시장 {grade} 국면에서 생존 위반({code} {group_name}, {count}회) 재발 시 당일 신규 진입 즉시 중단 및 다음 계획 비중 상한 50% 축소"
            )
            proposed_constraints.append({
                "trigger_code": code,
                "market_grade": grade,
                "severity": sev,
                "risk_multiplier": "0.5",
                "reentry_cooldown_minutes": 30,
            })
        else:
            proposed_prohibitions.append(
                f"시장 {grade} 국면에서 {group_name}({code}) 반복({count}회) 시 사전 체크리스트 재확인 전 신규 진입 금지"
            )
            proposed_constraints.append({
                "trigger_code": code,
                "market_grade": grade,
                "severity": sev,
                "checklist_reconfirm_required": True,
            })

    return {
        "monday": monday,
        "as_of": at_ts.isoformat(),
        "review_mode": "outcomes_revealed" if reveal_outcomes else "outcome_blind",
        "sessions": sessions,
        "missing_sessions": missing_sessions,
        "survival_violations": survival_violations,
        "process_score_capped_by_survival": bool(survival_violations),
        "process_adherence_pct": process_adherence_pct,
        "severity_counts": {str(k): severity_counts[k] for k in (4, 3, 2, 1)},
        "error_counts": dict(error_counts),
        "two_by_two": two_by_two,
        "portfolio_risk_blind_z06": portfolio_risk_blind_z06,
        "non_entry_breakdown": dict(non_entry_counts),
        "expectancy_by_technique_grade": expectancy_by_technique_grade,
        "drawdown_metrics": drawdown_metrics,
        "fill_time_audit": dict(fill_time_audit),
        "missing_initial_r_trades": missing_initial_r_trades,
        "proposed_conditional_prohibitions": proposed_prohibitions,
        "proposed_structural_constraints": proposed_constraints,
        "freeze_window": {
            "active": total_actions < freeze_window_min_trades,
            "sample_count": total_actions,
            "min_required": freeze_window_min_trades,
        },
        "order_authorized": False,
    }
