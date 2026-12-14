"""Reader and adapter for the Toth-Vigo BKS workbook."""

from __future__ import annotations

import ast
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from loopops.routing.vrpb import VRPBInstance


class BKSError(ValueError):
    """Raised when the BKS workbook does not match the expected schema."""


@dataclass(frozen=True, slots=True)
class BKSRecord:
    """One instance row from the BKS workbook.

    A malformed BEST_Results cell is preserved as raw source text and exposed
    through route_parse_error; numeric BKS and Best values remain available.
    """

    instance: str
    bks: float
    best: float
    dev_percent: float
    runtime_seconds: float
    best_results_raw: str | None
    best_routes: tuple[tuple[int, ...], ...] | None
    route_parse_error: str | None


def _finite_number(value: Any, field: str, instance: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BKSError(
            f"{instance}: BKS column {field!r} must contain a numeric value"
        )
    number = float(value)
    if not math.isfinite(number):
        raise BKSError(f"{instance}: BKS column {field!r} must be finite")
    return number


def _parse_routes(raw: Any) -> tuple[tuple[tuple[int, ...], ...] | None, str | None]:
    if not isinstance(raw, str) or not raw.strip():
        return None, "BEST_Results is empty or not text"
    try:
        parsed = ast.literal_eval(raw)
    except (SyntaxError, ValueError) as exc:
        return None, f"BEST_Results is not a valid Python literal: {exc}"
    if not isinstance(parsed, list) or not parsed:
        return None, "BEST_Results must be a non-empty list of routes"

    routes: list[tuple[int, ...]] = []
    for route_index, route in enumerate(parsed, start=1):
        if not isinstance(route, list) or len(route) < 3:
            return None, f"route {route_index} is not a valid route list"
        if any(type(node_id) is not int for node_id in route):
            return None, f"route {route_index} contains a non-integer node ID"
        routes.append(tuple(route))
    return tuple(routes), None


def load_bks_workbook(
    path: Path,
    *,
    sheet_name: str = "TV_in_paper(hpcc)",
) -> dict[str, BKSRecord]:
    """Load per-instance BKS data; exclude the non-instance Average row."""
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise BKSError(
            "Reading the BKS workbook requires openpyxl; install loopops[data]."
        ) from exc

    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"BKS workbook not found: {path}")

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        if sheet_name not in workbook.sheetnames:
            raise BKSError(
                f"BKS worksheet {sheet_name!r} not found; "
                f"available sheets: {workbook.sheetnames}"
            )
        worksheet = workbook[sheet_name]
        rows = worksheet.iter_rows(values_only=True)
        try:
            header_row = next(rows)
        except StopIteration as exc:
            raise BKSError("BKS worksheet is empty") from exc

        headers = [
            str(value).strip() if value is not None else ""
            for value in header_row
        ]
        if len(headers) != len(set(headers)):
            raise BKSError("BKS worksheet contains duplicate column names")
        required = {"Instance", "BKS", "Best", "DEV(%)", "t(s)", "BEST_Results"}
        if set(headers) != required:
            raise BKSError(
                "Unexpected BKS workbook schema; "
                f"missing={sorted(required - set(headers))}, "
                f"extra={sorted(set(headers) - required)}"
            )

        records: dict[str, BKSRecord] = {}
        for excel_row, values in enumerate(rows, start=2):
            if not values or values[0] is None:
                continue
            row = dict(zip(headers, values, strict=True))
            instance = str(row["Instance"]).strip()
            if instance.lower() == "average":
                continue
            if not instance:
                raise BKSError(f"Excel row {excel_row}: empty instance name")
            if instance in records:
                raise BKSError(f"Duplicate BKS record for {instance!r}")

            bks_value = _finite_number(row["BKS"], "BKS", instance)
            best_value = _finite_number(row["Best"], "Best", instance)
            dev_value = _finite_number(row["DEV(%)"], "DEV(%)", instance)
            runtime_value = _finite_number(row["t(s)"], "t(s)", instance)
            if bks_value <= 0 or best_value <= 0 or runtime_value < 0:
                raise BKSError(f"{instance}: invalid BKS, Best, or runtime value")

            raw = row["BEST_Results"]
            raw_text = raw if isinstance(raw, str) else None
            routes, route_error = _parse_routes(raw)
            records[instance] = BKSRecord(
                instance=instance,
                bks=bks_value,
                best=best_value,
                dev_percent=dev_value,
                runtime_seconds=runtime_value,
                best_results_raw=raw_text,
                best_routes=routes,
                route_parse_error=route_error,
            )
        return records
    finally:
        workbook.close()


def map_bks_routes_to_source_ids(
    instance: VRPBInstance,
    routes: tuple[tuple[int, ...], ...],
) -> tuple[tuple[int, ...], ...]:
    """Map workbook's zero-based depot/customer IDs to source CSV node IDs.

    Workbook ID 0 is the depot; workbook customer ID i maps to CSV ID i + 1.
    No source data is modified.
    """
    converted: list[tuple[int, ...]] = []
    available = instance.nodes_by_id
    for route_index, route in enumerate(routes, start=1):
        mapped: list[int] = []
        for workbook_id in route:
            if type(workbook_id) is not int or workbook_id < 0:
                raise BKSError(
                    f"{instance.name}: route {route_index} has invalid workbook node ID"
                )
            source_id = instance.depot.id if workbook_id == 0 else workbook_id + 1
            if source_id not in available:
                raise BKSError(
                    f"{instance.name}: workbook node {workbook_id} "
                    f"maps to missing source node {source_id}"
                )
            mapped.append(source_id)
        converted.append(tuple(mapped))
    return tuple(converted)
