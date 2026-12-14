from __future__ import annotations

from pathlib import Path

from loopops.routing.vrpb import NodeType, VRPBNode, parse_vrpb_csv
from loopops.routing.vrpb_validator import (
    rounded_euclidean_distance,
    validate_routes,
)


def _instance_path(tmp_path: Path, capacity: int = 8) -> Path:
    path = tmp_path / "sample.csv"
    path.write_text(
        "node_id,type,x,y,demand,Q,k,L,B\n"
        f"1,-1,0,0,0,{capacity},2,2,1\n"
        "2,0,1,0,4,,,,\n"
        "3,0,2,0,3,,,,\n"
        "4,1,3,0,5,,,,\n",
        encoding="utf-8",
    )
    return path


def test_valid_vrpb_route_and_rounded_objective(tmp_path: Path) -> None:
    instance = parse_vrpb_csv(_instance_path(tmp_path))
    result = validate_routes(instance, [[1, 2, 3, 4, 1]])

    assert result.feasible is True
    assert result.errors == ()
    assert result.total_distance == 6


def test_validator_rejects_linehaul_after_backhaul(tmp_path: Path) -> None:
    instance = parse_vrpb_csv(_instance_path(tmp_path))
    result = validate_routes(instance, [[1, 2, 4, 3, 1]])

    assert not result.feasible
    assert any("linehaul node 3 occurs after a backhaul" in e for e in result.errors)


def test_validator_rejects_over_capacity_delivery_load(tmp_path: Path) -> None:
    instance = parse_vrpb_csv(_instance_path(tmp_path, capacity=6))
    result = validate_routes(instance, [[1, 2, 3, 4, 1]])

    assert not result.feasible
    assert any("initial delivery load 7 exceeds capacity 6" in e for e in result.errors)


def test_validator_rejects_missing_and_duplicate_customer_visits(
    tmp_path: Path,
) -> None:
    instance = parse_vrpb_csv(_instance_path(tmp_path))
    result = validate_routes(instance, [[1, 2, 2, 4, 1]])

    assert not result.feasible
    assert any("duplicate customer visits" in e for e in result.errors)
    assert any("missing customer visits" in e for e in result.errors)


def test_rounded_euclidean_distance_uses_half_up_per_arc() -> None:
    first = VRPBNode(1, NodeType.DEPOT, 0.0, 0.0, 0)
    second = VRPBNode(2, NodeType.LINEHAUL, 2.5, 0.0, 1)

    assert rounded_euclidean_distance(first, second) == 3
