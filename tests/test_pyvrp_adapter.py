from pathlib import Path

import pytest

pytest.importorskip("pyvrp")

from loopops.routing.pyvrp_adapter import solve_vrpb
from loopops.routing.vrpb import NodeType, VRPBInstance, VRPBNode


def _toy_instance() -> VRPBInstance:
    return VRPBInstance(
        name="toy-vrpb",
        source_path=Path("toy-vrpb.csv"),
        depot=VRPBNode(1, NodeType.DEPOT, 0.0, 0.0, 0),
        customers=(
            VRPBNode(2, NodeType.LINEHAUL, 1.0, 0.0, 1),
            VRPBNode(3, NodeType.LINEHAUL, 2.0, 0.0, 1),
            VRPBNode(4, NodeType.BACKHAUL, 3.0, 0.0, 1),
            VRPBNode(5, NodeType.BACKHAUL, 4.0, 0.0, 1),
        ),
        capacity=3,
        vehicle_limit=1,
        linehaul_count=2,
        backhaul_count=2,
    )


def test_pyvrp_adapter_returns_source_ids_and_feasible_vrpb_routes() -> None:
    result = solve_vrpb(_toy_instance(), max_runtime=1.0, seed=7)

    assert result.feasible
    assert result.validation.feasible
    assert result.pyvrp_feasible
    assert len(result.routes) == 1
    assert result.pyvrp_distance == result.validation.total_distance

    route = result.routes[0]
    assert route[0] == 1
    assert route[-1] == 1
    assert set(route[1:-1]) == {2, 3, 4, 5}

    node_types = {
        2: NodeType.LINEHAUL,
        3: NodeType.LINEHAUL,
        4: NodeType.BACKHAUL,
        5: NodeType.BACKHAUL,
    }
    backhaul_started = False
    for node_id in route[1:-1]:
        if node_types[node_id] is NodeType.BACKHAUL:
            backhaul_started = True
        else:
            assert not backhaul_started


def test_pyvrp_adapter_rejects_non_positive_runtime() -> None:
    with pytest.raises(ValueError, match="max_runtime"):
        solve_vrpb(_toy_instance(), max_runtime=0)


def test_pyvrp_adapter_rejects_negative_seed() -> None:
    with pytest.raises(ValueError, match="seed"):
        solve_vrpb(_toy_instance(), seed=-1)
