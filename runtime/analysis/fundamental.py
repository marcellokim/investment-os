"""MNF Fundamental, Valuation & Disclosure Hard Gate Engine (`MNF-FND-001~031`).

Pure Python 3.12 stdlib. Enforces strict `rcept_dt <= data_cutoff` PIT filtering
(defense-in-depth), CFS > OFS preference, fixed Hard Veto gates (audit opinion,
capital impairment, consecutive operating loss + negative OCF, repeated dilution,
delisted-as-of-cutoff), financial vs. non-financial branching, earnings quality,
3-scenario DCF with `TV > 75%` alert, and 4-part disclosure/news/earnings packets.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from runtime.analysis.params import (
    CALIBRATABLE_THRESHOLDS,
    HARD_VETO_THRESHOLDS,
    is_feature_promoted,
    load_calibrated_registry,
)
from runtime.analysis.pit_reader import load_fundamental_inputs_as_of, open_readonly
from runtime.analysis.schema import AnalysisEnvelope, make_unknown_envelope

SEOUL = ZoneInfo("Asia/Seoul")
DILUTION_EVENT_TYPES = frozenset({"paid_in_capital_increase", "convertible_bond", "bond_with_warrant"})
_EMPHASIS_KEYWORDS = ("강조사항", "계속기업", "불확실성", "going concern", "emphasis")
_FINANCIAL_META_KEYWORDS = ("은행", "보험", "증권", "금융", "신한지주", "카드", "캐피탈", "저축은행", "신탁", "화재", "생명", "리츠")
_HIERARCHY_RANK = {
    "disclosure": 1,
    "earnings": 1,
    "conference_call": 2,
    "official_news": 3,
    "unofficial_rumor": 4,
}


def _now_kst() -> str:
    return datetime.now(SEOUL).isoformat()


def _num(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return val if val == val and val not in (float("inf"), float("-inf")) else None


def _select_cfs_preferred_periods(
    financials: list[dict[str, Any]],
    data_cutoff: str,
) -> tuple[list[dict[str, Any]], int, bool]:
    """Filter strictly `rcept_dt <= data_cutoff` and select latest CFS (fallback OFS) per period."""
    filtered_future = 0
    by_period: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for row in financials:
        if not isinstance(row, dict):
            continue
        rcept_dt = str(row.get("rcept_dt") or "")
        if not rcept_dt or rcept_dt > data_cutoff:
            filtered_future += 1
            continue
        yr = row.get("bsns_year")
        reprt = str(row.get("reprt_code") or "")
        if yr is None or not reprt:
            continue
        by_period.setdefault((int(yr), reprt), []).append(row)

    selected: list[dict[str, Any]] = []
    any_ofs_fallback = False
    for (yr, reprt) in sorted(by_period.keys(), reverse=True):
        cands = by_period[(yr, reprt)]
        cfs = sorted([c for c in cands if c.get("fs_div") == "CFS"], key=lambda r: str(r.get("rcept_dt") or ""), reverse=True)
        ofs = sorted([c for c in cands if c.get("fs_div") == "OFS"], key=lambda r: str(r.get("rcept_dt") or ""), reverse=True)
        if cfs:
            chosen = dict(cfs[0])
            # Borrow missing OCF/AR/inventory only if same-period OFS doesn't violate PIT; keep CFS primary.
            chosen["fs_fallback_to_ofs"] = False
            selected.append(chosen)
        elif ofs:
            chosen = dict(ofs[0])
            chosen["fs_fallback_to_ofs"] = True
            any_ofs_fallback = True
            selected.append(chosen)
    return selected, filtered_future, any_ofs_fallback


def run_dcf_3scenario(
    base_fcf: float | None,
    *,
    net_debt: float = 0.0,
    shares: float | None = None,
    growth_scenarios: tuple[float, float, float] = (0.03, 0.07, 0.12),
    discount_rates: tuple[float, float, float] = (0.11, 0.095, 0.085),
    terminal_growth: float = 0.02,
    years: int = 5,
) -> dict[str, Any]:
    """Compute conservative / base / optimistic DCF sensitivity with `TV > 75%` alert (`MNF-FND-023`)."""
    fcf0 = _num(base_fcf)
    if fcf0 is None or fcf0 <= 0:
        return {"status": "not_applicable", "reason": "non_positive_or_missing_fcf", "tv_over_75pct_alert": False}

    warn_pct = float(CALIBRATABLE_THRESHOLDS["fundamental.dcf_tv_share_warn_pct"]["candidate_value"])
    labels = ("conservative", "base", "optimistic")
    scenarios: dict[str, dict[str, Any]] = {}
    any_tv_alert = False

    for label, g, r in zip(labels, growth_scenarios, discount_rates):
        if r <= terminal_growth:
            scenarios[label] = {"status": "invalid_discount_rate"}
            continue
        pv_cf = 0.0
        fcf = fcf0
        for t in range(1, years + 1):
            fcf *= (1.0 + g)
            pv_cf += fcf / ((1.0 + r) ** t)
        tv = fcf * (1.0 + terminal_growth) / (r - terminal_growth)
        pv_tv = tv / ((1.0 + r) ** years)
        ev = pv_cf + pv_tv
        eq_val = ev - float(net_debt or 0.0)
        tv_share = (pv_tv / ev * 100.0) if ev > 0 else 0.0
        tv_alert = tv_share > warn_pct
        if tv_alert:
            any_tv_alert = True
        scenarios[label] = {
            "status": "ok",
            "growth_rate": g,
            "discount_rate": r,
            "terminal_growth": terminal_growth,
            "enterprise_value": round(ev, 2),
            "equity_value": round(eq_val, 2),
            "per_share_value": round(eq_val / shares, 2) if (shares and shares > 0) else None,
            "terminal_value_share_pct": round(tv_share, 2),
            "tv_over_75pct_alert": tv_alert,
        }

    return {
        "status": "ok",
        "years": years,
        "tv_warn_threshold_pct": warn_pct,
        "tv_over_75pct_alert": any_tv_alert,
        "scenarios": scenarios,
    }


def build_event_4part_packet(
    events: list[dict[str, Any]],
    *,
    consensus: dict[str, Any] | None = None,
    guidance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Structure disclosures/news/earnings into Fact / Expectation / Gap / Risk (`MNF-FND-027~030`)."""
    facts: list[dict[str, Any]] = []
    risks: list[str] = []
    best_rank = 99
    lifespan = "UNKNOWN"

    for ev in events:
        if not isinstance(ev, dict):
            continue
        ev_type = str(ev.get("event_type") or ev.get("kind") or "disclosure")
        rank = _HIERARCHY_RANK.get(ev_type, 2 if ev_type in DILUTION_EVENT_TYPES else 3)
        if rank < best_rank:
            best_rank = rank
        if ev_type in DILUTION_EVENT_TYPES:
            risks.append(f"dilution_event:{ev_type}:{ev.get('rcept_dt')}")
            if lifespan == "UNKNOWN":
                lifespan = "quarterly"
        elif ev_type == "earnings":
            lifespan = "quarterly"
        facts.append({
            "event_type": ev_type,
            "rcept_dt": ev.get("rcept_dt"),
            "title": ev.get("title") or ev_type,
            "rcept_no": ev.get("rcept_no"),
        })

    expectation: dict[str, Any]
    gap: dict[str, Any]
    if isinstance(consensus, dict) and consensus.get("status") == "ok":
        expectation = {"status": "available", "source": consensus.get("source"), "data": consensus}
        gap = {"status": "comparable", "note": "consensus vs actual comparison ready"}
    else:
        expectation = {"status": "MISSING", "note": "consensus feed not connected (Stage-2 option)"}
        gap = {"status": "UNKNOWN", "note": "Beat/Miss unavailable without PIT consensus snapshot"}

    return {
        "fact": facts[:20],
        "expectation": expectation,
        "gap": gap,
        "guidance": guidance if guidance is not None else {"status": "MISSING"},
        "risk": risks,
        "hierarchy_rank": best_rank if best_rank < 99 else None,
        "lifespan": lifespan,
    }


def _check_dilution_counts(
    events: list[dict[str, Any]],
    data_cutoff: str,
) -> tuple[int, int, int, list[dict[str, Any]]]:
    """Filter dilution events strictly `rcept_dt <= data_cutoff` and count 365d / 730d windows."""
    cutoff_dt = date.fromisoformat(data_cutoff)
    future_dropped = 0
    c365 = 0
    c730 = 0
    valid_events: list[dict[str, Any]] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        rcept_dt = str(ev.get("rcept_dt") or "")
        if not rcept_dt or rcept_dt > data_cutoff:
            future_dropped += 1
            continue
        ev_type = str(ev.get("event_type") or "")
        if ev_type not in DILUTION_EVENT_TYPES:
            continue
        valid_events.append(ev)
        try:
            age = (cutoff_dt - date.fromisoformat(rcept_dt)).days
        except ValueError:
            continue
        if 0 <= age <= 365:
            c365 += 1
        if 0 <= age <= 730:
            c730 += 1
    return c365, c730, future_dropped, valid_events


def analyze_symbol_fundamentals(
    symbol: str,
    payload: dict[str, Any],
    *,
    data_cutoff: str,
    as_of_kst: str | None = None,
    events: list[dict[str, Any]] | None = None,
    consensus: dict[str, Any] | None = None,
    guidance: dict[str, Any] | None = None,
    registry: dict[str, Any] | None = None,
) -> AnalysisEnvelope:
    """Evaluate PIT fundamentals, Hard Gates, earnings quality, multiples, DCF, and 4-part packet."""
    ts = as_of_kst or _now_kst()
    reg = registry if isinstance(registry, dict) else load_calibrated_registry()
    cal_ver = str(reg.get("version") or "v0-uncalibrated")

    meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
    raw_fin = payload.get("financials") or []
    raw_events = list(payload.get("corporate_events") or []) + list(events or [])
    latest_price = payload.get("latest_price") if isinstance(payload.get("latest_price"), dict) else {}
    peer_medians = payload.get("peer_medians") if isinstance(payload.get("peer_medians"), dict) else {}

    periods, fin_future_dropped, fs_fallback = _select_cfs_preferred_periods(raw_fin, data_cutoff)
    dil_365, dil_730, ev_future_dropped, pit_dil_events = _check_dilution_counts(raw_events, data_cutoff)
    pit_filtered_total = fin_future_dropped + ev_future_dropped

    is_financial = bool(meta.get("is_financial")) or any(
        kw in f"{meta.get('sector_name') or ''} {meta.get('name') or ''}" for kw in _FINANCIAL_META_KEYWORDS
    )
    ever_managed = bool(meta.get("ever_managed"))
    is_delisted = bool(meta.get("is_delisted_as_of_cutoff", meta.get("is_delisted")))

    if not periods and not meta:
        return make_unknown_envelope(
            "fundamental",
            as_of_kst=ts,
            data_cutoff=data_cutoff,
            missing_fields=("meta", "financials_pit"),
            rule_ids=("MNF-FND-001", "MNF-FND-002", "MNF-FND-003"),
            evidence={"symbol": symbol, "pit_filtered_future_rows": pit_filtered_total},
            calibrated_version=cal_ver,
        )

    hard_veto_reasons: list[str] = []
    warnings: list[str] = []
    missing_fields: list[str] = []
    rule_ids: list[str] = ["MNF-FND-001", "MNF-FND-002", "MNF-FND-003", "MNF-FND-021", "MNF-FND-022"]

    if is_delisted:
        hard_veto_reasons.append("delisted_as_of_cutoff")
    if ever_managed:
        warnings.append("ever_managed_or_alert_history")

    latest = periods[0] if periods else None
    if latest is None:
        missing_fields.append("financials_pit")
    else:
        # Hard Gate 1: Audit opinion (MNF-FND-001)
        opinion = str(latest.get("audit_opinion") or payload.get("audit_opinion") or "").strip()
        if opinion:
            op_low = opinion.casefold()
            if any(bad.casefold() in op_low for bad in HARD_VETO_THRESHOLDS["non_clean_audit_opinions"]):
                hard_veto_reasons.append(f"non_clean_audit_opinion:{opinion}")
            elif any(kw in op_low for kw in _EMPHASIS_KEYWORDS):
                warnings.append("clean_audit_with_emphasis_or_going_concern")
        else:
            missing_fields.append("audit_opinion")

        # Hard Gate 2: Capital impairment (MNF-FND-002)
        equity = _num(latest.get("total_equity"))
        paid_in = _num(latest.get("paid_in_capital"))
        if equity is not None:
            if HARD_VETO_THRESHOLDS["equity_zero_or_negative"] and equity <= 0:
                hard_veto_reasons.append("full_capital_impairment_equity_non_positive")
            elif paid_in is not None and paid_in > 0:
                ratio = equity / paid_in
                if ratio < float(HARD_VETO_THRESHOLDS["capital_impairment_ratio_min"]):
                    hard_veto_reasons.append(f"partial_capital_impairment:{ratio:.2f}")
        else:
            missing_fields.append("total_equity")

        # Hard Gate 3: Consecutive operating loss + negative OCF (non-financial only, MNF-FND-012/013)
        if not is_financial:
            consec_loss = 0
            for p in periods:
                op = _num(p.get("operating_profit"))
                if op is not None and op < 0:
                    consec_loss += 1
                else:
                    break
            latest_ocf = _num(next((p.get("ocf") for p in periods if _num(p.get("ocf")) is not None), None))
            if latest_ocf is None:
                missing_fields.append("ocf")
                if consec_loss >= int(HARD_VETO_THRESHOLDS["consecutive_op_loss_quarters_with_neg_ocf"]):
                    warnings.append(f"consecutive_op_loss_{consec_loss}_periods_ocf_missing")
            elif consec_loss >= int(HARD_VETO_THRESHOLDS["consecutive_op_loss_quarters_with_neg_ocf"]) and latest_ocf < 0:
                hard_veto_reasons.append(f"consecutive_op_loss_{consec_loss}_with_negative_ocf")
            rule_ids.extend(["MNF-FND-012", "MNF-FND-013"])

    # Hard Gate 4: Repeated dilution (MNF-FND-002)
    if dil_365 >= int(HARD_VETO_THRESHOLDS["dilution_events_365d_max"]):
        hard_veto_reasons.append(f"repeated_dilution_365d:{dil_365}")
    elif dil_730 >= int(HARD_VETO_THRESHOLDS["dilution_events_730d_max"]):
        hard_veto_reasons.append(f"repeated_dilution_730d:{dil_730}")

    # Financial vs. Non-Financial quality checks (MNF-FND-007, 011, 014, 015)
    quality: dict[str, Any] = {"is_financial_branch": is_financial}
    if latest is not None:
        rev = _num(latest.get("revenue"))
        op_prof = _num(latest.get("operating_profit"))
        ni = _num(latest.get("net_income"))
        eq = _num(latest.get("total_equity"))
        liab = _num(latest.get("total_liabilities"))
        ocf = _num(latest.get("ocf"))
        ar = _num(latest.get("accounts_receivable"))
        inv = _num(latest.get("inventory"))

        if is_financial:
            # Skip industrial debt_ratio / ocf_to_op / AR / inventory traps for banks/insurers/brokers
            roe_proxy = (ni / eq * 100.0) if (ni is not None and eq is not None and eq > 0) else None
            quality["roe_proxy_pct"] = round(roe_proxy, 2) if roe_proxy is not None else None
            quality["industrial_ratios_skipped"] = True
            rule_ids.append("MNF-FND-015")
        else:
            debt_ratio = (liab / eq * 100.0) if (liab is not None and eq is not None and eq > 0) else None
            ocf_to_op = (ocf / op_prof) if (ocf is not None and op_prof is not None and op_prof > 0) else None
            ocf_min = float(CALIBRATABLE_THRESHOLDS["fundamental.ocf_to_op_min"]["candidate_value"])
            if ocf_to_op is not None and ocf_to_op < ocf_min:
                warnings.append(f"weak_ocf_to_op:{ocf_to_op:.2f}")
            if debt_ratio is not None and debt_ratio >= 200.0:
                warnings.append(f"high_debt_ratio_pct:{debt_ratio:.1f}")

            # AR / Inventory divergence vs YoY revenue growth (compare same reprt_code prior year)
            prior_same_q = next(
                (p for p in periods[1:] if p.get("reprt_code") == latest.get("reprt_code") and int(p["bsns_year"]) == int(latest["bsns_year"]) - 1),
                None,
            )
            ar_yoy = inv_yoy = rev_yoy = None
            if prior_same_q is not None:
                p_rev = _num(prior_same_q.get("revenue"))
                p_ar = _num(prior_same_q.get("accounts_receivable"))
                p_inv = _num(prior_same_q.get("inventory"))
                if p_rev and p_rev > 0 and rev is not None:
                    rev_yoy = (rev / p_rev - 1.0) * 100.0
                if p_ar and p_ar > 0 and ar is not None:
                    ar_yoy = (ar / p_ar - 1.0) * 100.0
                if p_inv and p_inv > 0 and inv is not None:
                    inv_yoy = (inv / p_inv - 1.0) * 100.0
                if rev_yoy is not None and ar_yoy is not None and (ar_yoy - rev_yoy) >= 15.0:
                    warnings.append(f"ar_growth_exceeds_revenue_pp:{ar_yoy - rev_yoy:.1f}")
                if rev_yoy is not None and inv_yoy is not None and (inv_yoy - rev_yoy) >= 20.0:
                    warnings.append(f"inventory_growth_exceeds_revenue_pp:{inv_yoy - rev_yoy:.1f}")
            quality.update({
                "debt_ratio_pct": round(debt_ratio, 2) if debt_ratio is not None else None,
                "ocf_to_op": round(ocf_to_op, 3) if ocf_to_op is not None else None,
                "rev_yoy_pct": round(rev_yoy, 2) if rev_yoy is not None else None,
                "ar_yoy_pct": round(ar_yoy, 2) if ar_yoy is not None else None,
                "inventory_yoy_pct": round(inv_yoy, 2) if inv_yoy is not None else None,
                "operating_margin_pct": round(op_prof / rev * 100.0, 2) if (op_prof is not None and rev and rev > 0) else None,
                "roe_proxy_pct": round(ni / eq * 100.0, 2) if (ni is not None and eq is not None and eq > 0) else None,
            })
            rule_ids.extend(["MNF-FND-007", "MNF-FND-011", "MNF-FND-014"])

    # Valuation: peer multiples & 3-scenario DCF (MNF-FND-022~023)
    annual = next((p for p in periods if str(p.get("reprt_code")) == "11011"), latest)
    mktcap = _num(latest_price.get("mktcap_krw"))
    shares = _num(latest_price.get("list_shares"))
    multiples = {"per": None, "pbr": None, "psr": None}
    if mktcap and mktcap > 0 and annual is not None:
        ni_a = _num(annual.get("net_income"))
        eq_a = _num(annual.get("total_equity"))
        rev_a = _num(annual.get("revenue"))
        multiples = {
            "per": round(mktcap / ni_a, 2) if (ni_a is not None and ni_a > 0) else None,
            "pbr": round(mktcap / eq_a, 2) if (eq_a is not None and eq_a > 0) else None,
            "psr": round(mktcap / rev_a, 2) if (rev_a is not None and rev_a > 0) else None,
        }
    elif mktcap is None:
        missing_fields.append("mktcap_krw")

    if not peer_medians or (peer_medians.get("per") is None and peer_medians.get("pbr") is None):
        missing_fields.append("peer_medians")

    # Simple FCF proxy (OCF when available; CapEx absent so flagged explicitly)
    dcf = run_dcf_3scenario(
        _num(annual.get("ocf")) if annual is not None else None,
        shares=shares,
    )
    if dcf.get("tv_over_75pct_alert"):
        warnings.append("dcf_terminal_value_over_75pct")
    rule_ids.append("MNF-FND-023")

    # 4-part disclosure/news/earnings packet (MNF-FND-027~030)
    event_packet = build_event_4part_packet(
        [ev for ev in raw_events if isinstance(ev, dict) and str(ev.get("rcept_dt") or "") <= data_cutoff],
        consensus=consensus,
        guidance=guidance,
    )
    if event_packet["expectation"]["status"] == "MISSING":
        missing_fields.append("consensus_expectations")
    rule_ids.extend(["MNF-FND-027", "MNF-FND-028", "MNF-FND-029", "MNF-FND-030"])

    if hard_veto_reasons:
        verdict = "HARD_VETO"
        routing_tier = "BLOCK"
    elif latest is None:
        verdict = "UNKNOWN"
        routing_tier = "REPORT_ONLY"
    elif warnings:
        verdict = "WATCH"
        routing_tier = "REPORT_ONLY"
    else:
        verdict = "PASS"
        routing_tier = "1.0R" if is_feature_promoted("fundamental.ranking", registry=reg) else "REPORT_ONLY"

    evidence = {
        "symbol": symbol,
        "name": meta.get("name"),
        "sector_name": meta.get("sector_name"),
        "market": meta.get("market"),
        "is_financial": is_financial,
        "ever_managed": ever_managed,
        "is_delisted_as_of_cutoff": is_delisted,
        "latest_period": {
            "bsns_year": latest.get("bsns_year"),
            "reprt_code": latest.get("reprt_code"),
            "fs_div": latest.get("fs_div"),
            "fs_fallback_to_ofs": latest.get("fs_fallback_to_ofs", False),
            "rcept_dt": latest.get("rcept_dt"),
            "rcept_no": latest.get("rcept_no"),
        } if latest is not None else None,
        "periods_available": len(periods),
        "fs_fallback_to_ofs_any": fs_fallback,
        "pit_filtered_future_rows": pit_filtered_total,
        "dilution_counts": {"days_365": dil_365, "days_730": dil_730, "events_in_pit": len(pit_dil_events)},
        "company_quality": quality,
        "valuation": {
            "multiples": multiples,
            "peer_medians": peer_medians,
            "dcf_3scenario": dcf,
            "fcf_basis": "ocf_proxy_capex_missing" if (annual is not None and _num(annual.get("ocf")) is not None) else "missing",
        },
        "event_4part_packet": event_packet,
        "warnings": warnings,
        "oos_ranking_promoted": is_feature_promoted("fundamental.ranking", registry=reg),
    }

    return AnalysisEnvelope(
        module="fundamental",
        as_of_kst=ts,
        data_cutoff=data_cutoff,
        verdict=verdict,
        routing_tier=routing_tier,
        hard_veto_reasons=tuple(hard_veto_reasons),
        missing_fields=tuple(dict.fromkeys(missing_fields)),
        rule_ids=tuple(dict.fromkeys(rule_ids)),
        evidence=evidence,
        calibrated_version=cal_ver,
        order_authorized=False,
    )


def analyze_symbol_fundamentals_from_pit(
    symbol: str,
    data_cutoff: str,
    *,
    db_path: Path | None = None,
    events: list[dict[str, Any]] | None = None,
    as_of_kst: str | None = None,
    registry: dict[str, Any] | None = None,
    conn=None,
    precomputed_peer_medians: dict[str, dict[str, float | None]] | None = None,
    max_day_on_cutoff: str | None = None,
) -> AnalysisEnvelope:
    """Read strictly PIT data from SQLite read-only connection and evaluate fundamentals."""
    ts = as_of_kst or _now_kst()
    reg = registry if isinstance(registry, dict) else load_calibrated_registry()
    cal_ver = str(reg.get("version") or "v0-uncalibrated")
    owns_conn = conn is None
    eff_conn = conn if conn is not None else open_readonly(db_path)
    if eff_conn is None:
        return make_unknown_envelope(
            "fundamental",
            as_of_kst=ts,
            data_cutoff=data_cutoff,
            missing_fields=("pit_db_missing",),
            rule_ids=("MNF-FND-001",),
            evidence={"symbol": symbol},
            calibrated_version=cal_ver,
        )
    try:
        payload = load_fundamental_inputs_as_of(
            eff_conn,
            symbol,
            data_cutoff,
            precomputed_peer_medians=precomputed_peer_medians,
            max_day_on_cutoff=max_day_on_cutoff,
        )
    finally:
        if owns_conn:
            eff_conn.close()
    return analyze_symbol_fundamentals(
        symbol,
        payload,
        data_cutoff=data_cutoff,
        as_of_kst=ts,
        events=events,
        registry=reg,
    )
