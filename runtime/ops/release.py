"""Package only committed Investment OS runtime files and emit their digest."""

import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import subprocess


FILES = ("runtime", "operate/invest")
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
    root = Path(__file__).resolve().parents[2]
    package(root, args.commit, args.output)


if __name__ == "__main__":
    main()
