"""Independent route feasibility and objective validation for VRPB instances."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from loopops.routing.vrpb import NodeType, VRPBInstance, VRPBNode


def rounded_euclidean_distance(first: VRPBNode, second: VRPBNode) -> int:
    """Return Euclidean distance rounded half-up for each individual arc."""
    distance = math.hypot(first.x - second.x, first.y - second.y)
    return math.floor(distance + 0.5)


@dataclass(frozen=True, slots=True)
class RouteValidation:
    """Result of independently checking a set of routes."""

    feasible: bool
    errors: tuple[str, ...]
    route_distances: tuple[int, ...]
    total_distance: int


def validate_routes(
    instance: VRPBInstance,
    routes: Sequence[Sequence[int]],
) -> RouteValidation:
    """Validate complete customer coverage, precedence, capacity, and distance.

    Routes must use original CSV node IDs and include the depot at both ends.
    The vehicle starts with all linehaul deliveries assigned to that route.
    Backhauls may begin only after all linehaul deliveries on that route.
    """
    errors: list[str] = []
    route_distances: list[int] = []
    visited: list[int] = []
    nodes_by_id = instance.nodes_by_id

    if not routes:
        errors.append("no routes supplied")
    if len(routes) > instance.vehicle_limit:
        errors.append(
            f"route count {len(routes)} exceeds vehicle limit {instance.vehicle_limit}"
        )

    for route_index, route in enumerate(routes, start=1):
        prefix = f"route {route_index}"
        if not isinstance(route, Sequence) or isinstance(route, (str, bytes)):
            errors.append(f"{prefix}: route must be a sequence of node IDs")
            continue
        if len(route) < 3:
            errors.append(
                f"{prefix}: route must contain a customer and two depot visits"
            )
            continue
        if any(type(node_id) is not int for node_id in route):
            errors.append(f"{prefix}: every node ID must be an integer")
            continue
        if route[0] != instance.depot.id or route[-1] != instance.depot.id:
            errors.append(
                f"{prefix}: route must start and end at depot {instance.depot.id}"
            )
            continue
        if instance.depot.id in route[1:-1]:
            errors.append(f"{prefix}: depot cannot appear inside a route")
            continue

        unknown = [node_id for node_id in route if node_id not in nodes_by_id]
        if unknown:
            errors.append(f"{prefix}: unknown node IDs {unknown}")
            continue

        customers = [nodes_by_id[node_id] for node_id in route[1:-1]]
        visited.extend(node.id for node in customers)

        initial_delivery_load = sum(
            node.demand for node in customers if node.type is NodeType.LINEHAUL
        )
        if initial_delivery_load > instance.capacity:
            errors.append(
                f"{prefix}: initial delivery load {initial_delivery_load} "
                f"exceeds capacity {instance.capacity}"
            )

        current_load = initial_delivery_load
        backhaul_phase = False
        for node in customers:
            if node.type is NodeType.LINEHAUL:
                if backhaul_phase:
                    errors.append(
                        f"{prefix}: linehaul node {node.id} occurs after a backhaul"
                    )
                current_load -= node.demand
            elif node.type is NodeType.BACKHAUL:
                backhaul_phase = True
                current_load += node.demand

            if current_load < 0:
                errors.append(f"{prefix}: negative vehicle load after node {node.id}")
            if current_load > instance.capacity:
                errors.append(
                    f"{prefix}: load {current_load} after node {node.id} "
                    f"exceeds capacity {instance.capacity}"
                )

        distance = 0
        for first_id, second_id in zip(route, route[1:], strict=False):
            distance += rounded_euclidean_distance(
                nodes_by_id[first_id], nodes_by_id[second_id]
            )
        route_distances.append(distance)

    expected_customers = {node.id for node in instance.customers}
    visited_counts: dict[int, int] = {}
    for node_id in visited:
        visited_counts[node_id] = visited_counts.get(node_id, 0) + 1

    duplicates = sorted(
        node_id for node_id, count in visited_counts.items() if count > 1
    )
    missing = sorted(expected_customers - set(visited_counts))
    unexpected = sorted(set(visited_counts) - expected_customers)

    if duplicates:
        errors.append(f"duplicate customer visits: {duplicates}")
    if missing:
        errors.append(f"missing customer visits: {missing}")
    if unexpected:
        errors.append(f"unexpected customer visits: {unexpected}")

    return RouteValidation(
        feasible=not errors,
        errors=tuple(errors),
        route_distances=tuple(route_distances),
        total_distance=sum(route_distances),
    )
