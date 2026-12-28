"""Package only committed Investment OS runtime files and emit their digest."""

import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import subprocess


FILES = (
    "ops/hermes_mnf", "ops/systemd", "ops/mnf_backup.py", "ops/mnf_delivery.py", "ops/mnf_gateway.py",
    "ops/mnf_ingest.py", "ops/mnf_inputs.py", "ops/mnf_notify.py", "ops/mnf_observer.py",
    "ops/kis_market_service.py", "ops/kis_quote_check.py", "ops/kis_market_install.sh",
    "ops/kis_exec_mcp.py", "ops/kis_exec_service.py", "ops/kis_exec_install.sh",
    "ops/kis_market_stream.py", "ops/kis_ws_daemon.py",
    "ops/kis-investment-market.service", "ops/kis-investment-market.socket",
    "ops/kis-investment-exec.service", "ops/kis-investment-exec.socket",
    "research/mnf.py", "research/mnf_operations.py", "research/mnf_decisions.py", "research/mnf_rules.py",
    "research/mnf_screen.py", "research/mnf_structure.py", "research/mnf_prep.py", "research/mnf_review.py",
    "research/krx_market_rules.py", "research/mnf_gate_engine.py", "research/mnf_patterns.py", "research/scenario_ir.py",
    "research/lessons_backlog.py",
    "research/investor-methods/mnf-spec-v1/MNF_rules.json",
    "research/approval_ledger.py", "research/kis_contract.py", "research/strategy_engine.py", "research/telemetry.py",
    "research/swing_replay.py",
    "research/scenarios/__main__.py", "research/scenarios/data.py", "research/scenarios/fills.py",
    "research/scenarios/fixtures.py", "research/scenarios/journal.py", "research/scenarios/krx_dataset.py",
    "research/scenarios/order_ledger.py",
    "research/scenarios/rehearsal.py", "research/scenarios/rules.py",
)
HERMES_REVISION = "a6a705983d77be85fa50121eb5f7768f4f6c321d"


def package(root: Path, commit_ref: str, output: Path) -> dict:
    commit = subprocess.check_output(["git", "rev-parse", "--verify", "--end-of-options", commit_ref + "^{commit}"],
                                     cwd=root, text=True).strip()
    data = subprocess.check_output(["git", "archive", "--format=tar", "--prefix=investment-os/", commit, *FILES], cwd=root)
    archive = gzip.compress(data, mtime=0)
    output.mkdir(parents=True, exist_ok=True)
    name = f"investment-os-{commit}.tar.gz"
    (output / name).write_bytes(archive)
    manifest = {"commit": commit, "archive": name, "sha256": sha256(archive).hexdigest(),
                "hermes_revision": HERMES_REVISION,
                "ubuntu_packages": ["python3", "python3-cryptography", "tzdata", "ca-certificates", "systemd"]}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", default="HEAD")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    package(root, args.commit, args.output)


if __name__ == "__main__":
    main()
