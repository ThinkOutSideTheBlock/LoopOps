#!/usr/bin/env python3
"""Run a reproducible PyVRP 0.14 benchmark over the 33 Dryad VRPB instances.

Reads only processed benchmark CSVs and numeric BKS values. Writes the result
summary to /tmp by default; it does not modify project source or raw data.
"""

from __future__ import annotations

import argparse
import csv
import math
import sys
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from loopops.routing.pyvrp_adapter import solve_vrpb
from loopops.routing.vrpb import parse_vrpb_csv

DEFAULT_VRPB_ROOT = Path("data/processed/dryad_6hdr7srbv/vrpb")
DEFAULT_OUTPUT = Path("/tmp/loopops-vrpb-pyvrp-benchmark-v020.csv")
WORKBOOK_NAME = "Benchmark_TV_results.xlsx"
SHEET_NAME = "TV_in_paper(hpcc)"


def _find_inputs(vrpb_root: Path) -> tuple[Path, Path]:
    if not vrpb_root.is_dir():
        raise SystemExit(f"VRPB data directory not found: {vrpb_root}")

    csv_dirs = [
        path
        for path in vrpb_root.rglob("TV_33_instances")
        if path.is_dir() and "__MACOSX" not in path.parts
    ]
    csv_dirs = [
        path
        for path in csv_dirs
        if len([item for item in path.glob("*.csv") if not item.name.startswith("._")])
        == 33
    ]
    if len(csv_dirs) != 1:
        raise SystemExit(
            "Expected exactly one TV_33_instances directory containing "
            f"33 CSVs; found {len(csv_dirs)}."
        )

    workbooks = [
        path
        for path in vrpb_root.rglob(WORKBOOK_NAME)
        if path.is_file() and "__MACOSX" not in path.parts
    ]
    if len(workbooks) != 1:
        raise SystemExit(
            f"Expected exactly one {WORKBOOK_NAME}; found {len(workbooks)}."
        )
    return csv_dirs[0], workbooks[0]


def _load_numeric_bks(workbook_path: Path) -> dict[str, dict[str, float]]:
    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    try:
        if SHEET_NAME not in workbook.sheetnames:
            raise SystemExit(
                f"Workbook sheet {SHEET_NAME!r} not found; "
                f"available: {workbook.sheetnames}"
            )
        sheet = workbook[SHEET_NAME]
        rows = sheet.iter_rows(values_only=True)
        headers: list[str] | None = None
        records: dict[str, dict[str, float]] = {}

        for row in rows:
            values = list(row)
            normalized = [
                str(value).strip() if value is not None else "" for value in values
            ]
            if headers is None:
                if {"Instance", "BKS", "Best"}.issubset(set(normalized)):
                    headers = normalized
                continue

            row_data = dict(zip(headers, values, strict=False))
            instance_value = row_data.get("Instance")
            if instance_value is None:
                continue
            instance_name = str(instance_value).strip()
            if not instance_name or instance_name.lower() == "average":
                continue

            numeric: dict[str, float] = {}
            for field in ("BKS", "Best"):
                value: Any = row_data.get(field)
                if value is None or isinstance(value, bool):
                    continue
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(number):
                    numeric[field] = number
            if "BKS" in numeric:
                records[instance_name] = numeric

        if headers is None:
            raise SystemExit("Could not locate Instance/BKS/Best header row.")
        return records
    finally:
        workbook.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vrpb-root", type=Path, default=DEFAULT_VRPB_ROOT)
    parser.add_argument("--runtime", type=float, default=2.0)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    if args.runtime <= 0:
        parser.error("--runtime must be greater than zero")
    if args.seed < 0:
        parser.error("--seed must be non-negative")

    csv_dir, workbook_path = _find_inputs(args.vrpb_root)
    bks_records = _load_numeric_bks(workbook_path)
    csv_files = sorted(
        path for path in csv_dir.glob("*.csv") if not path.name.startswith("._")
    )
    if len(csv_files) != 33:
        raise SystemExit(f"Expected 33 CSV files, found {len(csv_files)}.")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    columns = [
        "instance",
        "status",
        "routes",
        "solver_distance",
        "validator_distance",
        "bks",
        "best",
        "gap_vs_bks_pct",
        "runtime_seconds",
        "error",
    ]
    rows: list[dict[str, object]] = []

    print(f"PyVRP VRPB benchmark: {len(csv_files)} instances")
    print(f"Runtime limit: {args.runtime:.2f}s per instance; seed: {args.seed}")
    print(f"BKS workbook: {workbook_path}")
    print("-" * 76)

    for number, csv_path in enumerate(csv_files, start=1):
        name = csv_path.stem
        record = bks_records.get(name, {})
        bks_value = record.get("BKS")
        best_value = record.get("Best")
        row: dict[str, object] = {
            "instance": name,
            "status": "ERROR",
            "routes": "",
            "solver_distance": "",
            "validator_distance": "",
            "bks": bks_value if bks_value is not None else "",
            "best": best_value if best_value is not None else "",
            "gap_vs_bks_pct": "",
            "runtime_seconds": "",
            "error": "",
        }
        try:
            instance = parse_vrpb_csv(csv_path)
            result = solve_vrpb(
                instance,
                max_runtime=args.runtime,
                seed=args.seed,
            )
            row.update(
                {
                    "status": "FEASIBLE" if result.feasible else "INFEASIBLE",
                    "routes": len(result.routes),
                    "solver_distance": result.pyvrp_distance,
                    "validator_distance": result.validation.total_distance,
                    "runtime_seconds": round(result.runtime_seconds, 3),
                }
            )
            if bks_value is not None:
                if bks_value <= 0:
                    raise ValueError("numeric BKS must be greater than zero")
                row["gap_vs_bks_pct"] = round(
                    (result.validation.total_distance / bks_value - 1) * 100,
                    4,
                )
            if result.validation.feasible and (
                result.pyvrp_distance != result.validation.total_distance
            ):
                row["status"] = "DISTANCE_MISMATCH"
            line = (
                f"[{number:02d}/33] {name:<12} {row['status']:<18} "
                f"distance={result.validation.total_distance:<6} "
                f"BKS={bks_value if bks_value is not None else 'N/A'}"
            )
        except Exception as exc:  # Keep the batch moving; record each failure.
            row["status"] = "ERROR"
            row["error"] = f"{type(exc).__name__}: {exc}"
            line = f"[{number:02d}/33] {name:<12} ERROR: {row['error']}"
        rows.append(row)
        print(line, flush=True)

    with args.output.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)

    feasible = [row for row in rows if row["status"] == "FEASIBLE"]
    matches = [
        row
        for row in feasible
        if row["bks"] != "" and float(row["solver_distance"]) == float(row["bks"])
    ]
    better = [
        row
        for row in feasible
        if row["bks"] != "" and float(row["solver_distance"]) < float(row["bks"])
    ]
    print("-" * 76)
    print(f"Feasible: {len(feasible)}/33")
    print(f"Equal to numeric BKS: {len(matches)}")
    print(f"Below numeric BKS (requires source audit): {len(better)}")
    print(f"Report: {args.output}")
    return 0 if len(feasible) == 33 else 1


if __name__ == "__main__":
    sys.exit(main())
