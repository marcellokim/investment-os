"""Pure-stdlib host bridge to run Qlib/LightGBM 4.7.0 cross-sectional ranker in `.local/scenario-venv`.

Never imports `lab/` or third-party packages inside `runtime/`. Fails closed when
the venv, model, or bundled `libgomp.so.1` symlink is absent.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_VERSION = "lgbm_reg_v25"
DEFAULT_VENV_PYTHON = REPO_ROOT / ".local" / "scenario-venv" / "bin" / "python"
DEFAULT_VENV_LIB = REPO_ROOT / ".local" / "scenario-venv" / "lib"
DEFAULT_DAILY_ML_DIR = REPO_ROOT / ".local" / "daily" / "ml_scores"
DEFAULT_MODEL_PATH = REPO_ROOT / ".local" / "models" / "lgbm_reg_v25.txt"


def ensure_daily_ml_scores(
    cutoff_day: str,
    *,
    daily_dir: Path | None = None,
    model_path: Path | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    """Return cached daily ML score JSON path, scoring on-demand via `.local/scenario-venv` if needed."""
    out_dir = Path(daily_dir) if daily_dir is not None else DEFAULT_DAILY_ML_DIR
    cached = out_dir / f"{cutoff_day}.json"
    if cached.is_file():
        try:
            meta = json.loads(cached.read_text(encoding="utf-8"))
            if meta.get("model_version") == MODEL_VERSION:
                return {"status": "cached", "model_version": MODEL_VERSION, "day": cutoff_day, "path": str(cached), "order_authorized": False}
        except (OSError, ValueError):
            pass
    mdl = Path(model_path) if model_path is not None else DEFAULT_MODEL_PATH
    if not DEFAULT_VENV_PYTHON.is_file() or not mdl.is_file():
        return {"status": "unavailable", "reason": "venv_or_model_missing", "order_authorized": False}
    env = dict(os.environ)
    if DEFAULT_VENV_LIB.is_dir():
        cur_ld = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = f"{DEFAULT_VENV_LIB}:{cur_ld}" if cur_ld else str(DEFAULT_VENV_LIB)
    env["PYTHONPATH"] = str(REPO_ROOT)
    try:
        cp = subprocess.run(
            [str(DEFAULT_VENV_PYTHON), "-m", "lab.scenarios.qlib_ml_ranker", "--score-day", cutoff_day, "--model", str(mdl), "--daily-dir", str(out_dir)],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "unavailable", "reason": str(exc)[:120], "order_authorized": False}
    if cp.returncode != 0:
        return {"status": "unavailable", "reason": f"exit_{cp.returncode}", "order_authorized": False}
    try:
        last_line = [ln for ln in cp.stdout.splitlines() if ln.strip()][-1]
        data = json.loads(last_line)
        return data if isinstance(data, dict) else {"status": "unavailable", "order_authorized": False}
    except (IndexError, ValueError):
        return {"status": "unavailable", "reason": "invalid_json", "order_authorized": False}
