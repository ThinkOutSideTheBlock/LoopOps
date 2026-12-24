"""Transparent operating-cost model for lifecycle simulations."""

from __future__ import annotations

import math
from dataclasses import dataclass, fields

from loopops.lifecycle.simulation import SimulationResult, StationName


@dataclass(frozen=True, slots=True)
class LifecycleCostRates:
    checkout_cost: float = 0.0
    inspection_cost: float = 0.0
    repair_cost: float = 0.0
    cleaning_cost: float = 0.0
    lost_asset_replacement_cost: float = 0.0
    retired_asset_replacement_cost: float = 0.0
    queue_wait_cost_per_hour: float = 0.0
    inspection_server_hour_cost: float = 0.0
    repair_server_hour_cost: float = 0.0
    cleaning_server_hour_cost: float = 0.0
    routing_cost_per_distance_unit: float = 0.0
    cost_unit: str = "unspecified"

    def __post_init__(self) -> None:
        if (
            not isinstance(self.cost_unit, str)
            or not self.cost_unit.strip()
            or self.cost_unit.strip() != self.cost_unit
        ):
            raise ValueError("cost_unit must be a non-empty trimmed string")
        for name, value in self.as_mapping().items():
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")

    def as_mapping(self) -> dict[str, float]:
        return {
            item.name: getattr(self, item.name)
            for item in fields(self)
            if item.name != "cost_unit"
        }


@dataclass(frozen=True, slots=True)
class LifecycleCostBreakdown:
    checkout: float
    inspection: float
    repair: float
    cleaning: float
    lost_assets: float
    retired_assets: float
    queue_wait: float
    inspection_capacity: float
    repair_capacity: float
    cleaning_capacity: float
    routing: float
    total: float
    cost_per_completed_cycle: float | None
    cost_unit: str


def evaluate_lifecycle_cost(
    result: SimulationResult,
    rates: LifecycleCostRates,
    *,
    route_distance: float = 0.0,
) -> LifecycleCostBreakdown:
    """Evaluate cost components from observed run metrics and explicit rates."""
    if not math.isfinite(route_distance) or route_distance < 0:
        raise ValueError("route_distance must be finite and non-negative")

    inspection = result.station_metrics[StationName.INSPECTION]
    repair = result.station_metrics[StationName.REPAIR]
    cleaning = result.station_metrics[StationName.CLEANING]

    checkout_cost = result.checkout_count * rates.checkout_cost
    inspection_cost = inspection.jobs_arrived * rates.inspection_cost
    repair_cost = repair.jobs_arrived * rates.repair_cost
    cleaning_cost = cleaning.jobs_arrived * rates.cleaning_cost
    lost_cost = result.lost_packages * rates.lost_asset_replacement_cost
    retired_cost = result.retired_packages * rates.retired_asset_replacement_cost
    queue_wait_cost = (
        inspection.total_queue_wait_hours
        + repair.total_queue_wait_hours
        + cleaning.total_queue_wait_hours
    ) * rates.queue_wait_cost_per_hour
    inspection_capacity = (
        inspection.capacity * result.horizon_hours * rates.inspection_server_hour_cost
    )
    repair_capacity = (
        repair.capacity * result.horizon_hours * rates.repair_server_hour_cost
    )
    cleaning_capacity = (
        cleaning.capacity * result.horizon_hours * rates.cleaning_server_hour_cost
    )
    routing_cost = route_distance * rates.routing_cost_per_distance_unit
    total = sum(
        (
            checkout_cost,
            inspection_cost,
            repair_cost,
            cleaning_cost,
            lost_cost,
            retired_cost,
            queue_wait_cost,
            inspection_capacity,
            repair_capacity,
            cleaning_capacity,
            routing_cost,
        )
    )
    per_cycle = total / result.completed_cycles if result.completed_cycles else None
    return LifecycleCostBreakdown(
        checkout=checkout_cost,
        inspection=inspection_cost,
        repair=repair_cost,
        cleaning=cleaning_cost,
        lost_assets=lost_cost,
        retired_assets=retired_cost,
        queue_wait=queue_wait_cost,
        inspection_capacity=inspection_capacity,
        repair_capacity=repair_capacity,
        cleaning_capacity=cleaning_capacity,
        routing=routing_cost,
        total=total,
        cost_per_completed_cycle=per_cycle,
        cost_unit=rates.cost_unit,
    )
