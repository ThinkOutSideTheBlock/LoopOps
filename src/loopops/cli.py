from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

from loopops.data.dryad import (
    DryadAcquisitionError,
    extract_dryad_archives,
    inspect_csv_files,
)
from loopops.data.dryad_downloader import (
    DEFAULT_OUTPUT,
    AcquisitionError,
    acquire,
)
from loopops.lifecycle.cli import add_lifecycle_subcommands, run_lifecycle_command


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="loopops",
        description="Reusable packaging operations and decision engineering lab",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    acquire_parser = subparsers.add_parser(
        "acquire-dryad",
        help="download and verify the individual files in the Dryad dataset",
    )
    acquire_parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Raw-file output directory (default: {DEFAULT_OUTPUT})",
    )
    acquire_parser.add_argument(
        "--overwrite",
        action="store_true",
        help="replace existing files instead of verifying and resuming them",
    )

    extract_parser = subparsers.add_parser(
        "extract-dryad",
        help=(
            "verify the acquisition manifest and safely extract "
            "the three Dryad archives"
        ),
    )
    extract_parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Directory containing downloaded Dryad files (default: {DEFAULT_OUTPUT})",
    )
    extract_parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/processed/dryad_6hdr7srbv"),
        help="new extraction directory; existing destinations are never overwritten",
    )

    inspect_parser = subparsers.add_parser(
        "inspect-csvs",
        help="report CSV paths, headers, row counts, and samples",
    )
    inspect_parser.add_argument("--root", type=Path, required=True)
    inspect_parser.add_argument("--sample-rows", type=int, default=2)

    add_lifecycle_subcommands(subparsers)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command in {"simulate-lifecycle", "compare-scenarios"}:
            return run_lifecycle_command(args)

        if args.command == "acquire-dryad":
            client_id = (
                os.environ.get("DRYAD_CLIENT_ID") or input("Dryad Client ID: ").strip()
            )
            client_secret = os.environ.get("DRYAD_CLIENT_SECRET")
            if client_secret is None:
                client_secret = getpass.getpass("Dryad Client Secret (hidden): ")

            manifest_path = acquire(
                args.output,
                client_id,
                client_secret,
                overwrite=args.overwrite,
            )
            print(f"Downloaded files: {args.output}")
            print(f"Manifest:         {manifest_path}")
            print("Credentials and access token were not written to disk.")
            return 0

        if args.command == "extract-dryad":
            result = extract_dryad_archives(args.input, args.output)
            print(f"Extracted directory: {result.output_path}")
            print(f"Extracted files:     {result.extracted_file_count}")
            print(f"Manifest:            {result.manifest_path}")
            return 0

        if args.command == "inspect-csvs":
            report = inspect_csv_files(args.root, sample_rows=args.sample_rows)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0

    except (AcquisitionError, DryadAcquisitionError, OSError, ValueError) as exc:
        print(f"loopops: error: {exc}", file=sys.stderr)
        return 2

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
