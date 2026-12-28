"""Autonomous closed-loop Self-Verification Lab for Investment OS Omega (`order_authorized: False`)."""

from research.verify.ablation import run_l5_ablation
from research.verify.ecosystem_gate import run_l8_ecosystem_integration
from research.verify.flight_sim import run_l3_flight_sim
from research.verify.invariants import run_l1_invariants
from research.verify.kis_wire_sim import run_l4_kis_wire_sim
from research.verify.parity_gate import run_l9_ir_parity_and_algolab
from research.verify.pit_audit import run_l2_pit_audit
from research.verify.quant_gate import run_l7_quant_qlib_lean
from research.verify.scorecard import REDLINE_NAMES, evaluate_scorecard, run_self_verify
from research.verify.security_gate import run_l6_security_gate

LAYER_RUNNERS = {
    "L1": run_l1_invariants,
    "L2": run_l2_pit_audit,
    "L3": run_l3_flight_sim,
    "L4": run_l4_kis_wire_sim,
    "L5": run_l5_ablation,
    "L6": run_l6_security_gate,
    "L7": run_l7_quant_qlib_lean,
    "L8": run_l8_ecosystem_integration,
    "L9": run_l9_ir_parity_and_algolab,
}

__all__ = [
    "LAYER_RUNNERS",
    "REDLINE_NAMES",
    "evaluate_scorecard",
    "run_l1_invariants",
    "run_l2_pit_audit",
    "run_l3_flight_sim",
    "run_l4_kis_wire_sim",
    "run_l5_ablation",
    "run_l6_security_gate",
    "run_l7_quant_qlib_lean",
    "run_l8_ecosystem_integration",
    "run_l9_ir_parity_and_algolab",
    "run_self_verify",
]
