"""Package only committed Investment OS runtime files and emit their digest."""

import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import subprocess


FILES = (
    "ops/hermes_mnf", "ops/systemd", "ops/mnf_backup.py", "ops/mnf_delivery.py", "ops/mnf_gateway.py",
    "ops/mnf_notify.py", "ops/mnf_observer.py", "ops/kis_market_service.py", "ops/kis_quote_check.py",
    "ops/kis_market_install.sh", "ops/kis-investment-market.service", "ops/kis-investment-market.socket",
    "research/mnf.py", "research/mnf_operations.py", "research/mnf_decisions.py", "research/mnf_rules.py",
    "research/scenarios/data.py", "research/scenarios/journal.py", "research/scenarios/order_ledger.py",
    "research/scenarios/rules.py",
)
HERMES_REVISION = "a428f5344f777ccafe389c79d5b09384abef1437"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", default="HEAD")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    commit = subprocess.check_output(["git", "rev-parse", "--verify", "--end-of-options", args.commit + "^{commit}"],
                                     cwd=root, text=True).strip()
    data = subprocess.check_output(["git", "archive", "--format=tar", "--prefix=investment-os/", commit, *FILES], cwd=root)
    archive = gzip.compress(data, mtime=0)
    args.output.mkdir(parents=True, exist_ok=True)
    name = f"investment-os-{commit}.tar.gz"
    (args.output / name).write_bytes(archive)
    manifest = {"commit": commit, "archive": name, "sha256": sha256(archive).hexdigest(),
                "hermes_revision": HERMES_REVISION,
                "ubuntu_packages": ["python3", "python3-cryptography", "tzdata", "ca-certificates", "systemd"]}
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
