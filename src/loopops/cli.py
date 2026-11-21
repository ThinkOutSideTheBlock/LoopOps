from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from loopops.data.dryad import (
    DryadAcquisitionError,
    acquire_dryad_dataset,
    inspect_csv_files,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="loopops",
        description="Reproducible reusable-packaging operations testbed",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    acquire = subparsers.add_parser(
        "acquire-dryad",
        help=(
            "download and safely extract the public Dryad "
            "routing dataset"
        ),
    )
    acquire.add_argument("--output", type=Path, default=Path("data/raw"))
    acquire.add_argument("--overwrite", action="store_true")

    inspect = subparsers.add_parser(
        "inspect-csvs", help="report CSV paths, headers, row counts, and samples"
    )
    inspect.add_argument("--root", type=Path, required=True)
    inspect.add_argument("--sample-rows", type=int, default=2)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "acquire-dryad":
            result = acquire_dryad_dataset(
                args.output, overwrite=args.overwrite)
            print(f"Archive:   {result.archive_path}")
            print(f"Extracted: {result.extracted_path}")
            print(f"Manifest:  {result.manifest_path}")
            return 0

        if args.command == "inspect-csvs":
            report = inspect_csv_files(args.root, sample_rows=args.sample_rows)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0

    except (DryadAcquisitionError, OSError, ValueError) as exc:
        print(f"loopops: error: {exc}", file=sys.stderr)
        return 2

    return 2
