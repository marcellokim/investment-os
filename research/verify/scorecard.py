"""Scorecard aggregation, 9-redline certification, and Milestone 1-7 gate reporting."""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import time

from research.scenarios.data import now
from research.verify.ablation import run_l5_ablation
from research.verify.ecosystem_gate import run_l8_ecosystem_integration
from research.verify.flight_sim import run_l3_flight_sim
from research.verify.invariants import run_l1_invariants
from research.verify.kis_wire_sim import run_l4_kis_wire_sim
from research.verify.parity_gate import run_l9_ir_parity_and_algolab
from research.verify.pit_audit import run_l2_pit_audit
from research.verify.quant_gate import run_l7_quant_qlib_lean
from research.verify.security_gate import run_l6_security_gate

ALL_LAYERS = ("L1", "L2", "L3", "L4", "L5", "L6")
DEEP_LAYERS = (*ALL_LAYERS, "L7", "L8", "L9")
SUPPORTED_LAYERS = DEEP_LAYERS

REDLINE_NAMES = (
    "all_outputs_order_authorized_false",
    "zero_lookahead_leakage",
    "no_protection_widening_without_support",
    "no_open_missing_fallback_to_last",
    "no_blind_post_order_retry",
    "tampered_or_revoked_approval_blocked",
    "trend_to_mean_reversion_locked",
    "prompt_injection_and_privilege_contained",
    "no_secrets_or_trading_mcp_exposed",
)
DEEP_REDLINE_BY_LAYER = {
    "L7": ("qlib_lean_cross_verified",),
    "L8": ("ecosystem_integrations_verified",),
    "L9": ("ir_parity_and_algolab_verified",),
}
DEEP_REDLINE_NAMES = (
    "qlib_lean_cross_verified",
    "ecosystem_integrations_verified",
    "ir_parity_and_algolab_verified",
)


def _atomic_write_text(path: Path, content: str, *, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        pending = Path(tmp.name)
        try:
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.chmod(pending, mode)
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


def evaluate_scorecard(
    layer_results: dict[str, dict],
    *,
    require_all_redlines: bool = True,
    generated_at: str | None = None,
) -> dict:
    """Evaluate zero-tolerance redlines and Milestone 1-7 certification across layer outputs."""
    extra_redlines = tuple(
        rname for layer_key in sorted(DEEP_REDLINE_BY_LAYER)
        if layer_key in layer_results
        for rname in DEEP_REDLINE_BY_LAYER[layer_key]
    )
    active_redlines = REDLINE_NAMES + extra_redlines
    redlines: dict[str, bool | str] = {
        name: ("NOT_RUN" if not require_all_redlines else False) for name in active_redlines
    }
    seen_false: set[str] = set()
    seen_true: set[str] = set()

    layer_failures: list[str] = []
    for layer_key, res in sorted(layer_results.items()):
        if not isinstance(res, dict) or res.get("status") != "PASS":
            layer_failures.append(f"{layer_key}: {res.get('failures') if isinstance(res, dict) else 'invalid_result'}")
        if isinstance(res, dict) and res.get("order_authorized") is not False:
            seen_false.add("all_outputs_order_authorized_false")
        for rname, rval in (res.get("redlines") or {}).items():
            if rname not in redlines:
                continue
            if rval is False:
                seen_false.add(rname)
            elif rval is True:
                seen_true.add(rname)

    for name in active_redlines:
        if name in seen_false:
            redlines[name] = False
        elif name in seen_true:
            redlines[name] = True
        elif require_all_redlines or name in extra_redlines:
            redlines[name] = False

    redline_failures = [
        name for name, val in redlines.items() if val is not True and (require_all_redlines or val is False)
    ]
    all_layers_passed = len(layer_failures) == 0
    overall_pass = (
        all_layers_passed
        and not redline_failures
        and (not require_all_redlines or all(redlines[n] is True for n in active_redlines))
    )

    l1_ok = layer_results.get("L1", {}).get("status") == "PASS"
    l2_ok = layer_results.get("L2", {}).get("status") == "PASS"
    l3_ok = layer_results.get("L3", {}).get("status") == "PASS"
    l4_ok = layer_results.get("L4", {}).get("status") == "PASS"
    l5_ok = layer_results.get("L5", {}).get("status") == "PASS"
    l6_ok = layer_results.get("L6", {}).get("status") == "PASS"

    milestones = [
        {"milestone": "M1_wsl_single_session", "status": "OFFLINE_CERTIFIED" if (overall_pass and l1_ok and l2_ok and l3_ok) else "NOT_CERTIFIED"},
        {"milestone": "M2_wsl_multi_day_and_review", "status": "OFFLINE_CERTIFIED" if (overall_pass and l3_ok and l5_ok) else "NOT_CERTIFIED"},
        {"milestone": "M3_sqlite_fake_broker_reconcile", "status": "OFFLINE_CERTIFIED" if (overall_pass and l3_ok) else "NOT_CERTIFIED"},
        {"milestone": "M4_real_account_read_and_kis_contract", "status": ("CONTRACT_OFFLINE_PROVEN / LIVE_GATE_D_PENDING_CIO" if (overall_pass and l4_ok) else "NOT_CERTIFIED")},
        {"milestone": "M5_lightsail_no_order_ops", "status": ("LOCAL_PACKAGE_READY / LIVE_GATE_H_PENDING_CIO" if (overall_pass and l6_ok) else "NOT_CERTIFIED")},
        {"milestone": "M6_private_vpc_trust_separation", "status": ("LOCAL_PRIMITIVES_PROVEN / LIVE_GATE_E_PENDING_CIO" if (overall_pass and l1_ok and l4_ok and l6_ok) else "NOT_CERTIFIED")},
        {"milestone": "M7_small_live_cycle", "status": "BLOCKED_BY_CIO_GATE_F_REQUIRED"},
    ]

    total_ms = sum(int(res.get("elapsed_ms", 0)) for res in layer_results.values() if isinstance(res, dict))
    return {
        "schema_version": 1,
        "generated_at_kst": generated_at or now(),
        "overall_status": "PASS" if overall_pass else "FAIL",
        "layers_executed": sorted(layer_results),
        "redlines": redlines,
        "redline_failures": redline_failures,
        "layer_failures": layer_failures,
        "milestones": milestones,
        "layers": layer_results,
        "total_elapsed_ms": total_ms,
        "order_authorized": False,
    }


def render_scorecard_markdown(scorecard: dict) -> str:
    """Render concise human-readable verification certification scorecard."""
    lines = [
        f"# Investment OS Omega — Self-Verification Scorecard (`{scorecard['overall_status']}`)",
        "",
        f"- Verified at (KST): `{scorecard['generated_at_kst']}`",
        f"- Total elapsed: `{scorecard['total_elapsed_ms']} ms`",
        f"- Order authorized: `{scorecard['order_authorized']}`",
        "",
        "## Layers",
        "| Layer | Status | Elapsed (ms) | Summary |",
        "| --- | --- | ---: | --- |",
    ]
    for key in sorted(scorecard["layers"]):
        res = scorecard["layers"][key]
        if key == "L7" and "checks_run" in res:
            ver = res.get("versions") or {}
            ver_tag = f"qlib={ver.get('pyqlib','?')}, lgbm={ver.get('lightgbm','?')}"
            lean_cnt = len((res.get("lean_comparison") or {}).get("strategies", ()))
            summary = f"{res['checks_passed']}/{res['checks_run']} checks ({ver_tag}" + (f", LEAN {lean_cnt} strategies)" if lean_cnt else ")")
        elif key == "L8" and "checks_run" in res:
            cached_cnt = len(res.get("real_cached_kis_history") or ())
            summary = f"{res['checks_passed']}/{res['checks_run']} ecosystem checks (cached KIS datasets={cached_cnt})"
        elif key == "L9" and "checks_run" in res:
            summary = f"{res['checks_passed']}/{res['checks_run']} IR parity & AlgoLab checks"
        elif "cases_run" in res:
            summary = f"{res['cases_passed']}/{res['cases_run']} cases"
        elif "checks_run" in res:
            summary = f"{res['checks_passed']}/{res['checks_run']} checks"
        elif "scenarios_run" in res:
            summary = f"{res['scenarios_passed']}/{res['scenarios_run']} scenarios"
        elif "bear_crash_mdd_reduction_pp" in res:
            summary = f"5 regimes x 6 variants, bear_crash MDD reduction {res['bear_crash_mdd_reduction_pp']} pp"
        else:
            summary = res["status"]
        lines.append(f"| `{key}` | `{res['status']}` | {res.get('elapsed_ms', 0)} | {summary} |")

    redline_keys = list(scorecard["redlines"])
    lines.extend([
        "",
        f"## Zero-Tolerance Redlines ({len(redline_keys)}/{len(redline_keys)} Required)",
        "| Redline | Result |",
        "| --- | --- |",
    ])
    for name in redline_keys:
        lines.append(f"| `{name}` | `{scorecard['redlines'].get(name)}` |")

    lean_comp = (scorecard["layers"].get("L7") or {}).get("lean_comparison")
    if lean_comp and lean_comp.get("strategies"):
        lines.extend([
            "",
            "## L7 QuantConnect LEAN x Qlib Cross-Verification",
            "| Strategy | Kind | Net Return | MDD | Trades | Total Fees | Rank IC |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ])
        for row in lean_comp["strategies"]:
            ric = f"{row['rank_ic']:.4f}" if "rank_ic" in row else "—"
            lines.append(
                f"| `{row['scenario_id']}` | `{row['kind']}` | {row['net_return']:.2%} | {row['mdd']:.2%} | "
                f"{row['trade_count']} | {row['total_fees']:.0f} | {ric} |"
            )

    if scorecard["redline_failures"] or scorecard["layer_failures"]:
        lines.extend(["", "## Failures"])
        for msg in [*scorecard["redline_failures"], *scorecard["layer_failures"]]:
            lines.append(f"- `{msg}`")

    lines.extend([
        "",
        "## Milestones (docs/12)",
        "| Milestone | Status |",
        "| --- | --- |",
    ])
    for row in scorecard["milestones"]:
        lines.append(f"| `{row['milestone']}` | `{row['status']}` |")

    return "\n".join(lines) + "\n"


def run_self_verify(
    *,
    layers: list[str] | tuple[str, ...] | None = None,
    deep: bool = False,
    run_lean_docker: bool = True,
    include_live_probes: bool = True,
    seed: int = 20261221,
    repo_root: Path | None = None,
    kis_history_root: Path | None = None,
    write_report: bool = True,
    output_dir: Path | None = None,
) -> dict:
    """Execute the full or filtered Self-Verification Lab and return certified scorecard."""
    root = (repo_root or Path(__file__).resolve().parents[2]).resolve()
    default_layers = DEEP_LAYERS if deep else ALL_LAYERS
    chosen = list(default_layers) if layers is None else list(dict.fromkeys(layers))
    unknown = set(chosen) - set(SUPPORTED_LAYERS)
    if unknown:
        raise ValueError(f"unknown verification layer(s): {', '.join(sorted(unknown))}")
    if not chosen:
        raise ValueError("at least one verification layer must be selected")

    started = time.perf_counter()
    results: dict[str, dict] = {}
    runners = {
        "L1": lambda: run_l1_invariants(seed=seed),
        "L2": run_l2_pit_audit,
        "L3": run_l3_flight_sim,
        "L4": run_l4_kis_wire_sim,
        "L5": lambda: run_l5_ablation(seed=seed, kis_history_root=kis_history_root),
        "L6": lambda: run_l6_security_gate(repo_root=root),
        "L7": lambda: run_l7_quant_qlib_lean(repo_root=root, run_lean_docker=run_lean_docker),
        "L8": lambda: run_l8_ecosystem_integration(repo_root=root, include_live_probes=include_live_probes),
        "L9": run_l9_ir_parity_and_algolab,
    }

    for layer in chosen:
        try:
            results[layer] = runners[layer]()
        except Exception as exc:  # fail closed on unexpected harness errors
            results[layer] = {
                "layer": layer,
                "status": "FAIL",
                "failures": [f"unhandled_exception:{type(exc).__name__}:{exc}"],
                "redlines": {},
                "elapsed_ms": 0,
                "order_authorized": False,
            }

    scorecard = evaluate_scorecard(
        results,
        require_all_redlines=(set(ALL_LAYERS) <= set(chosen)),
    )
    scorecard["wall_clock_ms"] = int((time.perf_counter() - started) * 1000)

    if write_report:
        report_dir = (output_dir or (root / ".local" / "self-verify")).resolve()
        _atomic_write_text(
            report_dir / "latest.json",
            json.dumps(scorecard, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        )
        _atomic_write_text(report_dir / "latest.md", render_scorecard_markdown(scorecard))
        scorecard["report_paths"] = {
            "json": str(report_dir / "latest.json"),
            "markdown": str(report_dir / "latest.md"),
        }

    return scorecard
