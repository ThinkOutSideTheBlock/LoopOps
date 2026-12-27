from __future__ import annotations

import csv
import json

import pytest

from loopops.decision.costs import LifecycleCostRates
from loopops.decision.scenarios import (
    ScenarioError,
    ScenarioSpec,
    default_capacity_scenarios,
    run_scenario_experiment,
    write_experiment_reports,
)
from loopops.lifecycle.simulation import SimulationConfig


def test_capacity_experiment_is_seeded_and_writes_two_reports(tmp_path) -> None:
    config = SimulationConfig(
        package_count=10,
        horizon_hours=36.0,
        seed=23,
        dispatch_interval_hours=2.0,
        dispatch_batch_size=3,
        use_duration_hours=(2.0, 3.0),
        inspection_service_hours=(0.2, 0.5),
        repair_service_hours=(0.4, 0.7),
        cleaning_service_hours=(0.2, 0.4),
        run_id="scenario-base",
    )
    scenarios = default_capacity_scenarios(config)[:3]
    first = run_scenario_experiment(config, scenarios, replications=3)
    second = run_scenario_experiment(config, scenarios, replications=3)

    assert len(first.replications) == 9
    assert len(first.summaries) == 3
    assert first.replications == second.replications
    assert first.summaries == second.summaries
    assert first.summaries[0].throughput_delta_vs_baseline_pct == 0.0
    baseline_rows = [row for row in first.replications if row.scenario_id == "baseline"]
    assert first.summaries[0].mean_cost_per_completed_cycle == pytest.approx(
        sum(row.total_cost for row in baseline_rows)
        / sum(row.completed_cycles for row in baseline_rows)
    )

    summary_path, replication_path, manifest_path = write_experiment_reports(
        first, tmp_path / "capacity"
    )
    with summary_path.open(newline="") as stream:
        summary_rows = list(csv.DictReader(stream))
    with replication_path.open(newline="") as stream:
        replication_rows = list(csv.DictReader(stream))
    assert len(summary_rows) == 3
    assert len(replication_rows) == 9
    manifest = json.loads(manifest_path.read_text())
    assert manifest["base_seed"] == 23
    assert manifest["base_config"]["package_count"] == 10
    assert len(manifest["scenarios"]) == 3
    assert len(manifest["replication_seeds"]) == 9


def test_scenario_rejects_unknown_config_override() -> None:
    with pytest.raises(ScenarioError, match="unsupported simulation overrides"):
        ScenarioSpec("bad", "Invalid", {"unknown_field": 1})


def test_experiment_requires_baseline_first_and_unique_ids() -> None:
    config = SimulationConfig(package_count=1, horizon_hours=2.0)
    with pytest.raises(ScenarioError, match="baseline"):
        run_scenario_experiment(
            config,
            [ScenarioSpec("other", "Other", {})],
            replications=2,
        )
    with pytest.raises(ScenarioError, match="unique"):
        run_scenario_experiment(
            config,
            [
                ScenarioSpec("baseline", "Base", {}),
                ScenarioSpec("baseline", "Duplicate", {}),
            ],
            replications=2,
        )


def test_scenario_rejects_zero_replications() -> None:
    config = SimulationConfig(package_count=1, horizon_hours=2.0)
    with pytest.raises(ScenarioError, match="at least two"):
        run_scenario_experiment(
            config,
            [ScenarioSpec("baseline", "Base", {})],
            replications=0,
        )


def test_experiment_requires_at_least_two_replications_for_interval() -> None:
    config = SimulationConfig(package_count=1, horizon_hours=2.0)
    with pytest.raises(ScenarioError, match="at least two"):
        run_scenario_experiment(
            config,
            [ScenarioSpec("baseline", "Baseline", {})],
            replications=1,
        )

def test_scenario_experiment_includes_explicit_routing_cost_and_distance(
    tmp_path,
) -> None:
    config = SimulationConfig(package_count=3, horizon_hours=6.0, seed=7)
    rates = LifecycleCostRates(
        routing_cost_per_distance_unit=0.5,
        cost_unit="EUR",
    )
    result = run_scenario_experiment(
        config,
        [ScenarioSpec("baseline", "Baseline", {})],
        replications=2,
        cost_rates=rates,
        route_distance=8.0,
    )
    assert result.route_distance == 8.0
    assert all(row.total_cost >= 4.0 for row in result.replications)
    _, _, manifest_path = write_experiment_reports(result, tmp_path / "route-cost")
    manifest = json.loads(manifest_path.read_text())
    assert manifest["route_distance"] == 8.0
    assert manifest["cost_rates"]["routing_cost_per_distance_unit"] == 0.5


def test_student_t_critical_values_are_used_for_small_samples() -> None:
    from loopops.decision.scenarios import _student_t_critical_95

    assert _student_t_critical_95(1) == pytest.approx(12.706204736)
    assert _student_t_critical_95(2) == pytest.approx(4.302652730)
    assert _student_t_critical_95(29) == pytest.approx(2.045229642)
    assert _student_t_critical_95(60) == pytest.approx(2.042272456)
    with pytest.raises(ValueError, match="positive"):
        _student_t_critical_95(0)


def test_scenario_experiment_rejects_invalid_route_distance() -> None:
    config = SimulationConfig(package_count=1, horizon_hours=2.0)
    with pytest.raises(ScenarioError, match="route_distance"):
        run_scenario_experiment(
            config,
            [ScenarioSpec("baseline", "Baseline", {})],
            replications=2,
            route_distance=float("nan"),
        )
