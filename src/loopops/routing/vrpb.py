"""Strict parser and immutable data model for the Toth-Vigo VRPB CSV files."""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

CSV_COLUMNS = frozenset(
    {"node_id", "type", "x", "y", "demand", "Q", "k", "L", "B"}
)


class VRPBDataError(ValueError):
    """Raised when a source VRPB instance violates its documented data contract."""


class NodeType(IntEnum):
    """Node categories used by the source CSV files."""

    DEPOT = -1
    LINEHAUL = 0
    BACKHAUL = 1


@dataclass(frozen=True, slots=True)
class VRPBNode:
    """A depot, delivery customer, or pickup customer from the source CSV."""

    id: int
    type: NodeType
    x: float
    y: float
    demand: int


@dataclass(frozen=True, slots=True)
class VRPBInstance:
    """Parsed VRPB instance; source node IDs are preserved unchanged."""

    name: str
    source_path: Path
    depot: VRPBNode
    customers: tuple[VRPBNode, ...]
    capacity: int
    vehicle_limit: int
    linehaul_count: int
    backhaul_count: int

    @property
    def nodes(self) -> tuple[VRPBNode, ...]:
        return (self.depot, *self.customers)

    @property
    def nodes_by_id(self) -> dict[int, VRPBNode]:
        return {node.id: node for node in self.nodes}


def _required_int(value: str | None, field: str, line: int) -> int:
    if value is None:
        raise VRPBDataError(f"line {line}: missing integer field {field!r}")
    text = value.strip()
    if not text:
        raise VRPBDataError(f"line {line}: empty integer field {field!r}")
    try:
        result = int(text)
    except ValueError as exc:
        raise VRPBDataError(
            f"line {line}: field {field!r} is not an integer: {value!r}"
        ) from exc
    return result


def _required_float(value: str | None, field: str, line: int) -> float:
    if value is None:
        raise VRPBDataError(f"line {line}: missing numeric field {field!r}")
    text = value.strip()
    if not text:
        raise VRPBDataError(f"line {line}: empty numeric field {field!r}")
    try:
        result = float(text)
    except ValueError as exc:
        raise VRPBDataError(
            f"line {line}: field {field!r} is not numeric: {value!r}"
        ) from exc
    if not math.isfinite(result):
        raise VRPBDataError(f"line {line}: field {field!r} must be finite")
    return result


def parse_vrpb_csv(path: Path) -> VRPBInstance:
    """Parse one source VRPB CSV and validate its row-level data contract.

    The Toth-Vigo source files use node ID 1 for the depot and sequential IDs
    2..n for customers. Metadata Q/k/L/B is stored only on the depot row.
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"VRPB CSV file not found: {path}")

    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        headers = reader.fieldnames
        if headers is None:
            raise VRPBDataError(f"{path}: CSV has no header row")
        normalized_headers = [header.strip() for header in headers]
        if any(not header for header in normalized_headers):
            raise VRPBDataError(f"{path}: CSV contains an empty column name")
        if len(normalized_headers) != len(set(normalized_headers)):
            raise VRPBDataError(
                f"{path}: duplicate CSV column names after whitespace normalization"
            )
        actual_columns = set(normalized_headers)
        if actual_columns != CSV_COLUMNS:
            missing = sorted(CSV_COLUMNS - actual_columns)
            extra = sorted(actual_columns - CSV_COLUMNS)
            raise VRPBDataError(
                f"{path}: unexpected CSV schema; missing={missing}, extra={extra}"
            )

        rows = list(reader)

    if not rows:
        raise VRPBDataError(f"{path}: CSV contains no node rows")

    nodes: list[VRPBNode] = []
    raw_by_id: dict[int, dict[str, str | None]] = {}
    for line_number, row in enumerate(rows, start=2):
        if row is None:
            continue

        if None in row:
            raise VRPBDataError(
                f"line {line_number}: unexpected extra CSV fields"
            )

        if all(not (value or "").strip() for value in row.values()):
            continue

        missing_columns = [
            str(key).strip() for key, value in row.items() if value is None
        ]
        if missing_columns:
            raise VRPBDataError(
                f"line {line_number}: missing CSV fields {missing_columns}"
            )

        normalized = {str(key).strip(): value for key, value in row.items()}
        node_id = _required_int(normalized.get("node_id"), "node_id", line_number)
        type_code = _required_int(normalized.get("type"), "type", line_number)
        try:
            node_type = NodeType(type_code)
        except ValueError as exc:
            raise VRPBDataError(
                f"line {line_number}: unknown node type {type_code}"
            ) from exc

        demand = _required_int(normalized.get("demand"), "demand", line_number)
        if demand < 0:
            raise VRPBDataError(f"line {line_number}: demand cannot be negative")
        x = _required_float(normalized.get("x"), "x", line_number)
        y = _required_float(normalized.get("y"), "y", line_number)

        if node_id in raw_by_id:
            raise VRPBDataError(f"line {line_number}: duplicate node ID {node_id}")
        raw_by_id[node_id] = normalized
        nodes.append(
            VRPBNode(
                id=node_id,
                type=node_type,
                x=x,
                y=y,
                demand=demand,
            )
        )

    depots = [node for node in nodes if node.type is NodeType.DEPOT]
    if len(depots) != 1:
        raise VRPBDataError(
            f"{path}: expected exactly one depot, found {len(depots)}"
        )
    depot = depots[0]
    if depot.id != 1:
        raise VRPBDataError(
            f"{path}: expected source depot ID 1, found {depot.id}"
        )
    if depot.demand != 0:
        raise VRPBDataError(f"{path}: depot demand must be zero")

    expected_ids = set(range(1, len(nodes) + 1))
    actual_ids = {node.id for node in nodes}
    if actual_ids != expected_ids:
        raise VRPBDataError(
            f"{path}: node IDs must be sequential from 1; "
            f"missing={sorted(expected_ids - actual_ids)}, "
            f"unexpected={sorted(actual_ids - expected_ids)}"
        )

    metadata: dict[str, int] = {}
    depot_row = raw_by_id[depot.id]
    for field in ("Q", "k", "L", "B"):
        metadata[field] = _required_int(depot_row.get(field), field, 2)

    for node in nodes:
        if node.id == depot.id:
            continue
        row = raw_by_id[node.id]
        populated = [
            field for field in ("Q", "k", "L", "B")
            if (row.get(field) or "").strip()
        ]
        if populated:
            raise VRPBDataError(
                f"{path}: metadata fields must be blank outside the depot row; "
                f"node {node.id} contains {populated}"
            )

    capacity = metadata["Q"]
    vehicle_limit = metadata["k"]
    linehaul_count = metadata["L"]
    backhaul_count = metadata["B"]
    if capacity <= 0 or vehicle_limit <= 0:
        raise VRPBDataError(f"{path}: Q and k must be positive")
    if linehaul_count < 0 or backhaul_count < 0:
        raise VRPBDataError(f"{path}: L and B cannot be negative")

    customers = tuple(node for node in nodes if node.type is not NodeType.DEPOT)
    actual_linehaul = sum(node.type is NodeType.LINEHAUL for node in customers)
    actual_backhaul = sum(node.type is NodeType.BACKHAUL for node in customers)
    if actual_linehaul != linehaul_count:
        raise VRPBDataError(
            f"{path}: L={linehaul_count}, but found {actual_linehaul} linehaul nodes"
        )
    if actual_backhaul != backhaul_count:
        raise VRPBDataError(
            f"{path}: B={backhaul_count}, but found {actual_backhaul} backhaul nodes"
        )
    if len(nodes) != 1 + linehaul_count + backhaul_count:
        raise VRPBDataError(f"{path}: total node count does not equal 1 + L + B")

    return VRPBInstance(
        name=path.stem,
        source_path=path,
        depot=depot,
        customers=customers,
        capacity=capacity,
        vehicle_limit=vehicle_limit,
        linehaul_count=linehaul_count,
        backhaul_count=backhaul_count,
    )
