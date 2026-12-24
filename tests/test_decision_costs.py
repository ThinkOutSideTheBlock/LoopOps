from __future__ import annotations

import pytest

from loopops.decision.costs import LifecycleCostRates, evaluate_lifecycle_cost
from loopops.lifecycle.ledger import LifecycleLedger
from loopops.lifecycle.simulation import LifecycleSimulator, SimulationConfig


def test_lifecycle_cost_breakdown_is_transparent_and_additive() -> None:
    config = SimulationConfig(
        package_count=8,
        horizon_hours=24.0,
        seed=13,
        dispatch_interval_hours=24.0,
        dispatch_batch_size=8,
        use_duration_hours=(1.0, 1.0),
        inspection_service_hours=(0.1, 0.1),
        repair_service_hours=(0.1, 0.1),
        cleaning_service_hours=(0.1, 0.1),
        lost_probability=0.0,
        repair_probability=0.25,
        retirement_probability=0.0,
        run_id="cost-test",
    )
    with LifecycleLedger() as ledger:
        result = LifecycleSimulator(config, ledger).run()

    rates = LifecycleCostRates(
        checkout_cost=1.0,
        inspection_cost=2.0,
        repair_cost=3.0,
        cleaning_cost=4.0,
        lost_asset_replacement_cost=20.0,
        retired_asset_replacement_cost=30.0,
        queue_wait_cost_per_hour=0.5,
        inspection_server_hour_cost=0.1,
        repair_server_hour_cost=0.2,
        cleaning_server_hour_cost=0.05,
        routing_cost_per_distance_unit=0.25,
        cost_unit="EUR",
    )
    breakdown = evaluate_lifecycle_cost(result, rates, route_distance=40.0)
    components = (
        breakdown.checkout
        + breakdown.inspection
        + breakdown.repair
        + breakdown.cleaning
        + breakdown.lost_assets
        + breakdown.retired_assets
        + breakdown.queue_wait
        + breakdown.inspection_capacity
        + breakdown.repair_capacity
        + breakdown.cleaning_capacity
        + breakdown.routing
    )
    assert breakdown.total == pytest.approx(components)
    assert breakdown.total > 0
    assert breakdown.cost_per_completed_cycle is not None
    assert breakdown.cost_unit == "EUR"


def test_cost_rates_reject_negative_and_non_finite_values() -> None:
    with pytest.raises(ValueError, match="finite and non-negative"):
        LifecycleCostRates(cleaning_cost=-1.0)
    with pytest.raises(ValueError, match="finite and non-negative"):
        LifecycleCostRates(repair_cost=float("inf"))
    with pytest.raises(ValueError, match="cost_unit"):
        LifecycleCostRates(cost_unit=" EUR ")
    with pytest.raises(ValueError, match="route_distance"):
        with LifecycleLedger() as ledger:
            result = LifecycleSimulator(SimulationConfig(package_count=1), ledger).run()
        evaluate_lifecycle_cost(result, LifecycleCostRates(), route_distance=-1.0)
