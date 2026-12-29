"""L7 Deep Quant Gate: pyqlib (.bin + Ridge + LightGBM LGBMRanker) & rootless Docker LEAN."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import time


def run_l7_quant_qlib_lean(
    repo_root: Path | None = None,
    *,
    run_lean_docker: bool = True,
    timeout: int = 240,
) -> dict:
    """Execute Qlib .bin, Ridge/LGBMRanker PIT checks, and optional LEAN Docker verification."""
    started = time.perf_counter()
    root = (repo_root or Path(__file__).resolve().parents[2]).resolve()
    venv_py = root / ".local" / "scenario-venv" / "bin" / "python"
    libs_dir = root / ".local" / "scenario-libs" / "usr" / "lib" / "x86_64-linux-gnu"
    worker = Path(__file__).resolve().parent / "_qlib_lean_worker.py"

    def _fail(reason: str) -> dict:
        return {
            "layer": "L7_quant_qlib_lean",
            "status": "FAIL",
            "checks_run": 0,
            "checks_passed": 0,
            "checks": [],
            "lean_comparison": None,
            "failures": [reason],
            "redlines": {
                "all_outputs_order_authorized_false": True,
                "zero_lookahead_leakage": False,
                "qlib_lean_cross_verified": False,
            },
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
            "order_authorized": False,
        }

    if not venv_py.is_file():
        return _fail(f"scenario_venv_missing:{venv_py}")
    if not worker.is_file():
        return _fail(f"worker_missing:{worker}")

    env = dict(os.environ)
    if libs_dir.is_dir():
        existing_ld = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = f"{libs_dir}:{existing_ld}" if existing_ld else str(libs_dir)

    cmd = [str(venv_py), "-B", str(worker), "--repo", str(root)]
    if not run_lean_docker:
        cmd.append("--no-docker")

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _fail(f"worker_timeout_after_{timeout}s")

    stdout_lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if not stdout_lines:
        return _fail(f"empty_worker_output:rc={proc.returncode}:stderr={proc.stderr[-300:]}")
    try:
        result = json.loads(stdout_lines[-1])
    except json.JSONDecodeError as exc:
        return _fail(f"invalid_worker_json:{exc}:raw={stdout_lines[-1][:200]}")

    result["order_authorized"] = False
    result["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
    if proc.returncode != 0 and result.get("status") == "PASS":
        result["status"] = "FAIL"
        result.setdefault("failures", []).append(f"worker_exit_code_{proc.returncode}")
        result.setdefault("redlines", {})["qlib_lean_cross_verified"] = False
    return result
