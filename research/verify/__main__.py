"""CLI entry point for the Investment OS Omega Self-Verification Lab (`python3 -m research.verify`)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from research.verify.scorecard import SUPPORTED_LAYERS, render_scorecard_markdown, run_self_verify


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="self-verify", description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--layers",
        nargs="+",
        choices=list(SUPPORTED_LAYERS),
        default=None,
        help="run only selected verification layers (default: L1..L6; add L7/L8 or use --deep)",
    )
    parser.add_argument(
        "--deep",
        action="store_true",
        help="also run L7 (Qlib + LGBMRanker + LEAN Docker) and L8 (full ecosystem & live daemon probes)",
    )
    parser.add_argument("--seed", type=int, default=20261221, help="deterministic RNG seed")
    parser.add_argument("--json", action="store_true", help="emit full scorecard JSON instead of Markdown summary")
    parser.add_argument("--no-write", action="store_true", help="skip writing .local/self-verify/latest.{json,md}")
    parser.add_argument("--output-dir", type=Path, default=None, help="override artifact output directory")
    args = parser.parse_args(argv)

    scorecard = run_self_verify(
        layers=args.layers,
        deep=args.deep,
        seed=args.seed,
        write_report=not args.no_write,
        output_dir=args.output_dir,
    )
    if args.json:
        print(json.dumps(scorecard, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print(render_scorecard_markdown(scorecard), end="")
    return 0 if scorecard["overall_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
