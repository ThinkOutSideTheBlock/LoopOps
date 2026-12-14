"""PyVRP 0.14 adapter for the project's linehaul/backhaul VRPB model."""

from __future__ import annotations

import math
from dataclasses import dataclass
from time import perf_counter

from pyvrp import Model
from pyvrp.stop import MaxRuntime

from loopops.routing.vrpb import NodeType, VRPBInstance
from loopops.routing.vrpb_validator import RouteValidation, validate_routes

# This is the documented default used by PyVRP Model.solve() for missing edges
# in the 0.14 API. Forbidden VRPB transitions are left undefined in the model;
# the independent project validator remains the final feasibility gate.
_PYVRP_MISSING_EDGE_DISTANCE = 1 << 44


class PyVRPAdapterError(RuntimeError):
    """Raised when PyVRP cannot produce a complete, mappable VRPB solution."""


@dataclass(frozen=True, slots=True)
class PyVRPSolveResult:
    """Solver output mapped back to source CSV node IDs and independently checked."""

    instance_name: str
    routes: tuple[tuple[int, ...], ...]
    validation: RouteValidation
    pyvrp_feasible: bool
    pyvrp_distance: int
    runtime_seconds: float
    seed: int

    @property
    def feasible(self) -> bool:
        """Whether both PyVRP and the independent VRPB validator accept the result."""
        return self.pyvrp_feasible and self.validation.feasible


def build_pyvrp_model(instance: VRPBInstance) -> Model:
    """Build a PyVRP model with deliveries, pickups, and VRPB transition penalties.

    Linehaul customers are represented as depot deliveries. Backhaul customers
    are represented as pickups. The two forbidden transition classes are left
    without explicit edges, so PyVRP assigns its large ``missing_value`` cost:

    * depot -> backhaul (a route cannot start in its pickup phase);
    * backhaul -> linehaul (a route cannot return to its delivery phase).

    The validator is still applied after solving: missing edges are very costly,
    rather than a formal hard-constraint API in the community PyVRP interface.
    """
    if instance.vehicle_limit < 1:
        raise PyVRPAdapterError("VRPB instance must allow at least one vehicle")
    if not instance.customers:
        raise PyVRPAdapterError("VRPB instance must contain at least one customer")

    model = Model()
    nodes = (instance.depot, *instance.customers)
    locations = {
        node.id: model.add_location(
            node.x,
            node.y,
            name=f"node-{node.id}",
        )
        for node in nodes
    }

    model.add_depot(
        locations[instance.depot.id],
        name=f"depot-{instance.depot.id}",
    )

    for node in instance.customers:
        delivery = node.demand if node.type is NodeType.LINEHAUL else 0
        pickup = node.demand if node.type is NodeType.BACKHAUL else 0
        model.add_client(
            locations[node.id],
            delivery=delivery,
            pickup=pickup,
            name=f"node-{node.id}",
        )

    model.add_vehicle_type(
        num_available=instance.vehicle_limit,
        capacity=instance.capacity,
        name="vrpb-fleet",
    )

    # Add every legal directed arc with the same per-arc half-up Euclidean
    # distance used by the independent VRPB validator and benchmark source.
    for source in nodes:
        for target in nodes:
            if source.id == target.id:
                distance = 0
            elif (
                source.type is NodeType.DEPOT and target.type is NodeType.BACKHAUL
            ) or (
                source.type is NodeType.BACKHAUL and target.type is NodeType.LINEHAUL
            ):
                continue
            else:
                dx = source.x - target.x
                dy = source.y - target.y
                # Avoid relying on NumPy or another optional numeric package.
                distance = math.floor(math.hypot(dx, dy) + 0.5)

            model.add_edge(
                locations[source.id],
                locations[target.id],
                distance=distance,
                duration=distance,
            )

    return model


def solve_vrpb(
    instance: VRPBInstance,
    *,
    max_runtime: float = 10.0,
    seed: int = 0,
) -> PyVRPSolveResult:
    """Solve one VRPB instance and validate source-ID routes independently."""
    if max_runtime <= 0:
        raise ValueError("max_runtime must be greater than zero")
    if seed < 0:
        raise ValueError("seed must be non-negative")

    model = build_pyvrp_model(instance)
    started = perf_counter()
    result = model.solve(
        stop=MaxRuntime(max_runtime),
        seed=seed,
        collect_stats=False,
        display=False,
        missing_value=_PYVRP_MISSING_EDGE_DISTANCE,
    )
    runtime_seconds = perf_counter() - started

    solution = result.best
    if not solution.is_complete():
        raise PyVRPAdapterError(
            "PyVRP did not return a complete solution: "
            f"{solution.num_missing_clients()} required customers are missing"
        )

    # In PyVRP 0.14, Activity.idx is the index in the client collection. Since
    # clients are added in instance.customers order, this maps back without
    # relying on generated names or assuming source IDs are contiguous.
    source_ids_by_client_index = tuple(node.id for node in instance.customers)
    mapped_routes: list[tuple[int, ...]] = []

    for route_number, route in enumerate(solution.routes(), start=1):
        customer_ids: list[int] = []
        for activity in route:
            if activity.is_depot():
                continue
            if not activity.is_client():
                raise PyVRPAdapterError(
                    "Unexpected non-client activity in VRPB route "
                    f"{route_number}: {activity.type}"
                )
            if not 0 <= activity.idx < len(source_ids_by_client_index):
                raise PyVRPAdapterError(
                    f"PyVRP returned out-of-range client index {activity.idx}"
                )
            customer_ids.append(source_ids_by_client_index[activity.idx])

        if customer_ids:
            depot_id = instance.depot.id
            mapped_routes.append((depot_id, *customer_ids, depot_id))

    routes = tuple(mapped_routes)
    validation = validate_routes(instance, routes)
    pyvrp_feasible = bool(solution.is_feasible())
    pyvrp_distance = int(solution.distance())

    if validation.feasible and pyvrp_distance != validation.total_distance:
        raise PyVRPAdapterError(
            "PyVRP distance does not match the project's per-arc distance "
            f"validator: solver={pyvrp_distance}, "
            f"validator={validation.total_distance}"
        )

    return PyVRPSolveResult(
        instance_name=instance.name,
        routes=routes,
        validation=validation,
        pyvrp_feasible=pyvrp_feasible,
        pyvrp_distance=pyvrp_distance,
        runtime_seconds=runtime_seconds,
        seed=seed,
    )
