#!/usr/bin/env python3
"""Reconcile all source VRPB CSVs with BKS routes and objective values."""

from __future__ import annotations

import argparse
import math
from pathlib import Path

from loopops.routing.bks import (
    load_bks_workbook,
    map_bks_routes_to_source_ids,
)
from loopops.routing.vrpb import VRPBDataError, parse_vrpb_csv
from loopops.routing.vrpb_validator import validate_routes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("data/processed/dryad_6hdr7srbv/vrpb"),
        help="Root directory containing the extracted VRPB dataset",
    )
    parser.add_argument(
        "--bks",
        type=Path,
        default=None,
        help="BKS workbook path; defaults to a unique workbook under --root",
    )
    args = parser.parse_args()

    if not args.root.is_dir():
        parser.error(f"VRPB root does not exist: {args.root}")

    csv_files = sorted(
        path
        for path in args.root.rglob("*.csv")
        if "__MACOSX" not in path.parts and not path.name.startswith("._")
    )
    parse_errors: list[str] = []
    instances = {}
    for path in csv_files:
        try:
            instance = parse_vrpb_csv(path)
        except (VRPBDataError, OSError) as exc:
            parse_errors.append(f"{path}: {exc}")
            continue
        if instance.name in instances:
            parse_errors.append(f"duplicate CSV instance name: {instance.name}")
            continue
        instances[instance.name] = instance

    if args.bks is None:
        workbooks = [
            path
            for path in args.root.rglob("Benchmark_TV_results.xlsx")
            if "__MACOSX" not in path.parts
        ]
        if len(workbooks) != 1:
            parser.error(
                "expected exactly one Benchmark_TV_results.xlsx under --root; "
                f"found {len(workbooks)}"
            )
        bks_path = workbooks[0]
    else:
        bks_path = args.bks

    records = load_bks_workbook(bks_path)
    csv_names = set(instances)
    bks_names = set(records)
    missing_bks = sorted(csv_names - bks_names)
    missing_csv = sorted(bks_names - csv_names)

    malformed: list[str] = []
    route_failures: list[str] = []
    objective_mismatches: list[str] = []
    dev_mismatches: list[str] = []
    route_feasible_count = 0
    objective_match_count = 0
    route_parseable_count = 0

    for name in sorted(csv_names & bks_names):
        instance = instances[name]
        record = records[name]
        expected_dev = (record.best - record.bks) / record.bks
        if not math.isclose(
            expected_dev,
            record.dev_percent,
            rel_tol=0.0,
            abs_tol=1e-8,
        ):
            dev_mismatches.append(
                f"{name}: workbook={record.dev_percent}, calculated={expected_dev}"
            )

        if record.best_routes is None:
            malformed.append(f"{name}: {record.route_parse_error}")
            continue

        route_parseable_count += 1
        try:
            source_routes = map_bks_routes_to_source_ids(
                instance,
                record.best_routes,
            )
        except ValueError as exc:
            route_failures.append(f"{name}: route ID mapping failed: {exc}")
            continue

        validation = validate_routes(instance, source_routes)
        if not validation.feasible:
            route_failures.append(f"{name}: {'; '.join(validation.errors)}")
            continue

        route_feasible_count += 1
        if math.isclose(
            validation.total_distance,
            record.best,
            rel_tol=0.0,
            abs_tol=1e-8,
        ):
            objective_match_count += 1
        else:
            objective_mismatches.append(
                f"{name}: workbook Best={record.best}, "
                f"route objective={validation.total_distance}"
            )

    print("===== VRPB / BKS AUDIT =====")
    print(f"CSV files discovered: {len(csv_files)}")
    print(f"CSV instances parsed: {len(instances)}")
    print(f"BKS instance records: {len(records)}")
    print(f"CSV instances missing from BKS: {missing_bks}")
    print(f"BKS instances missing CSV: {missing_csv}")
    print(f"Parseable BKS route sets: {route_parseable_count}")
    print(f"Feasible BKS route sets: {route_feasible_count}")
    print(f"Route objectives matching Best: {objective_match_count}")
    print(f"Malformed route cells: {malformed}")

    failure_groups = {
        "CSV parse errors": parse_errors,
        "Missing BKS rows": missing_bks,
        "BKS rows without CSV": missing_csv,
        "Route feasibility failures": route_failures,
        "Objective mismatches": objective_mismatches,
        "DEV mismatches": dev_mismatches,
    }
    for label, failures in failure_groups.items():
        if failures:
            print(f"\n{label}:")
            for failure in failures:
                print(f"  - {failure}")

    if malformed and not (
        len(malformed) == 1 and malformed[0].startswith("eil22_50:")
    ):
        print("\nUnexpected malformed route cells require manual review.")
        return 1

    if any(failure_groups.values()):
        return 1
    if len(instances) != 33 or route_feasible_count != 32:
        print("Unexpected dataset totals; manual review required.")
        return 1
    if objective_match_count != 32:
        print("Not all parseable route objectives match BKS Best.")
        return 1

    print("\nPASS: 33 CSVs reconciled; 32 available BKS route sets validated.")
    if malformed:
        print(
            "KNOWN SOURCE LIMITATION: eil22_50 BEST_Results is malformed; "
            "numeric BKS/Best fields remain usable."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
