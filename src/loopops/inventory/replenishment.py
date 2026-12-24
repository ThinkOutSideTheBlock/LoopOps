"""Reorder-point and order-up-to calculations for inventory control."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ReplenishmentPolicy:
    mean_hourly_demand: float
    demand_std_hourly: float
    lead_time_hours: float
    review_period_hours: float
    service_factor: float = 1.645
    order_multiple: int = 1
    minimum_order_quantity: int = 1

    def __post_init__(self) -> None:
        for name, value in (
            ("mean_hourly_demand", self.mean_hourly_demand),
            ("demand_std_hourly", self.demand_std_hourly),
            ("lead_time_hours", self.lead_time_hours),
            ("review_period_hours", self.review_period_hours),
            ("service_factor", self.service_factor),
        ):
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
        if self.lead_time_hours <= 0 or self.review_period_hours <= 0:
            raise ValueError("lead_time_hours and review_period_hours must be positive")
        if (
            isinstance(self.order_multiple, bool)
            or not isinstance(self.order_multiple, int)
            or self.order_multiple < 1
        ):
            raise ValueError("order_multiple must be a positive integer")
        if (
            isinstance(self.minimum_order_quantity, bool)
            or not isinstance(self.minimum_order_quantity, int)
            or self.minimum_order_quantity < 1
        ):
            raise ValueError("minimum_order_quantity must be a positive integer")


@dataclass(frozen=True, slots=True)
class ReplenishmentRecommendation:
    on_hand: int
    on_order: int
    backorders: int
    inventory_position: int
    safety_stock: int
    reorder_point: int
    order_up_to_level: int
    suggested_order_quantity: int
    triggered: bool


def recommend_replenishment(
    policy: ReplenishmentPolicy,
    *,
    on_hand: int,
    on_order: int = 0,
    backorders: int = 0,
) -> ReplenishmentRecommendation:
    """Calculate an order suggestion using a normal-demand approximation.

    Demand standard deviation is interpreted as the hourly standard deviation
    of independent increments; uncertainty therefore scales with sqrt(time).
    """
    for name, value in (
        ("on_hand", on_hand),
        ("on_order", on_order),
        ("backorders", backorders),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{name} must be a non-negative integer")

    inventory_position = on_hand + on_order - backorders
    safety_stock = math.ceil(
        policy.service_factor
        * policy.demand_std_hourly
        * math.sqrt(policy.lead_time_hours)
    )
    reorder_point = math.ceil(
        policy.mean_hourly_demand * policy.lead_time_hours + safety_stock
    )
    protection_period = policy.lead_time_hours + policy.review_period_hours
    order_up_to = math.ceil(
        policy.mean_hourly_demand * protection_period
        + policy.service_factor
        * policy.demand_std_hourly
        * math.sqrt(protection_period)
    )
    triggered = inventory_position <= reorder_point
    suggested = 0
    if triggered:
        required = max(policy.minimum_order_quantity, order_up_to - inventory_position)
        suggested = math.ceil(required / policy.order_multiple) * policy.order_multiple

    return ReplenishmentRecommendation(
        on_hand=on_hand,
        on_order=on_order,
        backorders=backorders,
        inventory_position=inventory_position,
        safety_stock=safety_stock,
        reorder_point=reorder_point,
        order_up_to_level=order_up_to,
        suggested_order_quantity=suggested,
        triggered=triggered,
    )
