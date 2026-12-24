from __future__ import annotations

from datetime import datetime

import pytest

from loopops.lifecycle.ledger import LifecycleLedger
from loopops.lifecycle.models import PackageState
from loopops.lifecycle.simulation import (
    LifecycleSimulationError,
    LifecycleSimulator,
    SimulationConfig,
    StationName,
)


def _config(**overrides: object) -> SimulationConfig:
    values: dict[str, object] = {
        "package_count": 12,
        "horizon_hours": 72.0,
        "seed": 19,
        "dispatch_interval_hours": 1.0,
        "dispatch_batch_size": 4,
        "use_duration_hours": (2.0, 3.0),
        "inspection_service_hours": (0.2, 0.4),
        "repair_service_hours": (0.5, 1.0),
        "cleaning_service_hours": (0.2, 0.4),
        "inspection_servers": 2,
        "repair_servers": 1,
        "cleaning_servers": 2,
        "lost_probability": 0.0,
        "repair_probability": 0.2,
        "retirement_probability": 0.05,
        "run_id": "test-run",
    }
    values.update(overrides)
    return SimulationConfig(**values)  # type: ignore[arg-type]


def test_simulation_records_valid_package_histories() -> None:
    with LifecycleLedger() as ledger:
        result = LifecycleSimulator(_config(), ledger).run()
        assert result.package_count == 12
        assert result.checkout_count > 0
        assert result.completed_cycles > 0
        assert result.event_count > result.package_count
        assert sum(result.state_counts.values()) == result.package_count

        for index in range(1, 13):
            package_id = f"test-run-PKG-{index:06d}"
            events = ledger.list_events(package_id)
            assert events[0].to_state is PackageState.AVAILABLE
            assert [event.sequence for event in events] == list(
                range(1, len(events) + 1)
            )
            assert all(
                events[position].occurred_at <= events[position + 1].occurred_at
                for position in range(len(events) - 1)
            )


def test_same_seed_and_config_produce_identical_metrics() -> None:
    config = _config(run_id="deterministic")
    with LifecycleLedger() as first_ledger:
        first = LifecycleSimulator(config, first_ledger).run()
    with LifecycleLedger() as second_ledger:
        second = LifecycleSimulator(config, second_ledger).run()

    assert first.checkout_count == second.checkout_count
    assert first.completed_cycles == second.completed_cycles
    assert first.lost_packages == second.lost_packages
    assert first.retired_packages == second.retired_packages
    assert first.event_count == second.event_count
    assert first.mean_cycle_time_hours == second.mean_cycle_time_hours
    assert dict(first.state_counts) == dict(second.state_counts)
    assert dict(first.station_metrics) == dict(second.station_metrics)


def test_single_inspection_server_exposes_queue_wait() -> None:
    config = _config(
        package_count=8,
        horizon_hours=24.0,
        dispatch_interval_hours=24.0,
        dispatch_batch_size=8,
        use_duration_hours=(2.0, 2.0),
        inspection_service_hours=(4.0, 4.0),
        inspection_servers=1,
        repair_probability=0.0,
        retirement_probability=0.0,
        cleaning_service_hours=(0.1, 0.1),
    )
    with LifecycleLedger() as ledger:
        result = LifecycleSimulator(config, ledger).run()

    metrics = result.station_metrics[StationName.INSPECTION]
    assert metrics.jobs_arrived == 8
    assert metrics.jobs_started == 6
    assert metrics.jobs_completed == 5
    assert metrics.running_at_horizon == 1
    assert metrics.queued_at_horizon == 2
    assert metrics.total_queue_wait_hours == pytest.approx(104.0)
    assert metrics.mean_queue_wait_hours == pytest.approx(13.0)
    assert metrics.max_queue_wait_hours == pytest.approx(22.0)
    assert metrics.busy_hours == pytest.approx(22.0)
    assert metrics.utilization_pct == pytest.approx(22 / 24 * 100)


def test_lost_probability_one_marks_every_dispatched_package_lost() -> None:
    config = _config(
        package_count=4,
        horizon_hours=3.0,
        dispatch_batch_size=4,
        dispatch_interval_hours=3.0,
        use_duration_hours=(1.0, 1.0),
        lost_probability=1.0,
    )
    with LifecycleLedger() as ledger:
        result = LifecycleSimulator(config, ledger).run()

    assert result.lost_packages == 4
    assert result.state_counts[PackageState.LOST] == 4
    assert result.completed_cycles == 0


def test_retirement_probability_one_retires_inspected_returns() -> None:
    config = _config(
        package_count=4,
        horizon_hours=4.0,
        dispatch_batch_size=4,
        dispatch_interval_hours=4.0,
        use_duration_hours=(1.0, 1.0),
        inspection_service_hours=(0.0, 0.0),
        retirement_probability=1.0,
        repair_probability=0.0,
    )
    with LifecycleLedger() as ledger:
        result = LifecycleSimulator(config, ledger).run()

    assert result.retired_packages == 4
    assert result.state_counts[PackageState.RETIRED] == 4
    assert result.completed_cycles == 0


def test_horizon_leaves_future_returns_in_use() -> None:
    config = _config(
        package_count=1,
        horizon_hours=5.0,
        dispatch_batch_size=1,
        dispatch_interval_hours=5.0,
        use_duration_hours=(10.0, 10.0),
    )
    with LifecycleLedger() as ledger:
        result = LifecycleSimulator(config, ledger).run()

    assert result.state_counts[PackageState.IN_USE] == 1
    assert result.completed_cycles == 0


def test_simulator_instance_cannot_be_run_twice() -> None:
    with LifecycleLedger() as ledger:
        simulator = LifecycleSimulator(_config(), ledger)
        simulator.run()
        with pytest.raises(LifecycleSimulationError, match="only once"):
            simulator.run()


def test_config_requires_timezone_aware_epoch() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        SimulationConfig(start_at=datetime(2026, 1, 1))


def test_config_rejects_probabilities_above_one_in_total() -> None:
    with pytest.raises(ValueError, match="must not exceed 1"):
        SimulationConfig(repair_probability=0.8, retirement_probability=0.3)
