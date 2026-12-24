from __future__ import annotations

import pytest

from loopops.inventory.replenishment import (
    ReplenishmentPolicy,
    recommend_replenishment,
)


def test_replenishment_calculates_safety_stock_and_order_quantity() -> None:
    policy = ReplenishmentPolicy(
        mean_hourly_demand=2.0,
        demand_std_hourly=1.0,
        lead_time_hours=4.0,
        review_period_hours=2.0,
        service_factor=1.65,
        order_multiple=4,
        minimum_order_quantity=4,
    )
    result = recommend_replenishment(policy, on_hand=8, on_order=1, backorders=0)

    assert result.safety_stock == 4
    assert result.reorder_point == 12
    assert result.order_up_to_level == 17
    assert result.inventory_position == 9
    assert result.triggered is True
    assert result.suggested_order_quantity == 8


def test_replenishment_does_not_order_above_reorder_point() -> None:
    policy = ReplenishmentPolicy(1.0, 0.0, 5.0, 2.0, service_factor=1.0)
    result = recommend_replenishment(policy, on_hand=20, on_order=2)
    assert result.triggered is False
    assert result.suggested_order_quantity == 0


def test_backorders_reduce_inventory_position() -> None:
    policy = ReplenishmentPolicy(1.0, 0.0, 3.0, 2.0, service_factor=1.0)
    result = recommend_replenishment(policy, on_hand=5, on_order=2, backorders=4)
    assert result.inventory_position == 3
    assert result.triggered is True


def test_invalid_policy_and_inventory_inputs_are_rejected() -> None:
    with pytest.raises(ValueError, match="finite and non-negative"):
        ReplenishmentPolicy(-1.0, 0.0, 1.0, 1.0)
    with pytest.raises(ValueError, match="non-negative integer"):
        recommend_replenishment(ReplenishmentPolicy(1.0, 0.0, 1.0, 1.0), on_hand=-1)
