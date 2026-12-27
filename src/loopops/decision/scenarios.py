"""Multi-replication scenario experiments for lifecycle capacity policies."""

from __future__ import annotations

import csv
import json
import math
import os
import statistics
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields, replace
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast

from loopops.decision.costs import LifecycleCostRates, evaluate_lifecycle_cost
from loopops.lifecycle.ledger import LifecycleLedger
from loopops.lifecycle.models import PackageState
from loopops.lifecycle.simulation import (
    LifecycleSimulator,
    SimulationConfig,
    StationName,
)


class ScenarioError(ValueError):
    """Raised when a scenario definition or experiment is invalid."""


@dataclass(frozen=True, slots=True)
class ScenarioSpec:
    scenario_id: str
    description: str
    overrides: Mapping[str, object]

    def __post_init__(self) -> None:
        if (
            not isinstance(self.scenario_id, str)
            or not self.scenario_id
            or self.scenario_id.strip() != self.scenario_id
        ):
            raise ScenarioError("scenario_id must be a non-empty trimmed string")
        if (
            not isinstance(self.description, str)
            or not self.description.strip()
            or self.description.strip() != self.description
        ):
            raise ScenarioError("description must be a non-empty trimmed string")
        if not isinstance(self.overrides, Mapping):
            raise ScenarioError("overrides must be a mapping")
        allowed = {
            item.name
            for item in fields(SimulationConfig)
            if item.name not in {"seed", "run_id", "start_at", "actor"}
        }
        unknown = set(self.overrides) - allowed
        if unknown:
            raise ScenarioError(f"unsupported simulation overrides: {sorted(unknown)}")
        object.__setattr__(self, "overrides", MappingProxyType(dict(self.overrides)))


@dataclass(frozen=True, slots=True)
class ReplicationResult:
    scenario_id: str
    replication: int
    seed: int
    completed_cycles: int
    throughput_per_100_hours: float
    mean_cycle_time_hours: float
    lost_packages: int
    retired_packages: int
    available_packages: int
    total_cost: float
    cost_per_completed_cycle: float | None
    inspection_utilization_pct: float
    repair_utilization_pct: float
    cleaning_utilization_pct: float
    mean_station_queue_wait_hours: float


@dataclass(frozen=True, slots=True)
class ScenarioSummary:
    scenario_id: str
    description: str
    replications: int
    mean_completed_cycles: float
    completed_cycles_sd: float
    mean_throughput_per_100_hours: float
    throughput_ci95_low: float
    throughput_ci95_high: float
    mean_cycle_time_hours: float
    mean_total_cost: float
    mean_cost_per_completed_cycle: float | None
    mean_lost_packages: float
    mean_retired_packages: float
    mean_available_packages: float
    inspection_utilization_pct: float
    repair_utilization_pct: float
    cleaning_utilization_pct: float
    mean_station_queue_wait_hours: float
    throughput_delta_vs_baseline_pct: float | None
    cost_per_cycle_delta_vs_baseline_pct: float | None


@dataclass(frozen=True, slots=True)
class ExperimentResult:
    base_seed: int
    base_config: SimulationConfig
    scenarios: tuple[ScenarioSpec, ...]
    cost_rates: LifecycleCostRates
    replications: tuple[ReplicationResult, ...]
    summaries: tuple[ScenarioSummary, ...]
    route_distance: float = 0.0


def default_capacity_scenarios(config: SimulationConfig) -> tuple[ScenarioSpec, ...]:
    """Return baseline and one-server capacity alternatives."""
    return (
        ScenarioSpec("baseline", "Current station capacities", {}),
        ScenarioSpec(
            "inspection_plus_one",
            "Add one inspection server",
            {"inspection_servers": config.inspection_servers + 1},
        ),
        ScenarioSpec(
            "repair_plus_one",
            "Add one repair server",
            {"repair_servers": config.repair_servers + 1},
        ),
        ScenarioSpec(
            "cleaning_plus_one",
            "Add one cleaning server",
            {"cleaning_servers": config.cleaning_servers + 1},
        ),
        ScenarioSpec(
            "all_stations_plus_one",
            "Add one server at each processing station",
            {
                "inspection_servers": config.inspection_servers + 1,
                "repair_servers": config.repair_servers + 1,
                "cleaning_servers": config.cleaning_servers + 1,
            },
        ),
    )


def run_scenario_experiment(
    base_config: SimulationConfig,
    scenarios: Sequence[ScenarioSpec],
    *,
    replications: int = 10,
    base_seed: int | None = None,
    cost_rates: LifecycleCostRates | None = None,
    route_distance: float = 0.0,
) -> ExperimentResult:
    if (
        isinstance(replications, bool)
        or not isinstance(replications, int)
        or replications < 2
    ):
        raise ScenarioError("replications must be an integer of at least two")
    if not scenarios:
        raise ScenarioError("at least one scenario is required")
    ids = [scenario.scenario_id for scenario in scenarios]
    if len(set(ids)) != len(ids):
        raise ScenarioError("scenario_id values must be unique")
    if ids[0] != "baseline":
        raise ScenarioError("the first scenario must be named 'baseline'")

    seed_origin = base_config.seed if base_seed is None else base_seed
    if isinstance(seed_origin, bool) or not isinstance(seed_origin, int):
        raise ScenarioError("base_seed must be an integer")
    rates = cost_rates or LifecycleCostRates()
    if (
        isinstance(route_distance, bool)
        or not isinstance(route_distance, (int, float))
        or not math.isfinite(route_distance)
        or route_distance < 0
    ):
        raise ScenarioError("route_distance must be finite and non-negative")
    route_distance = float(route_distance)
    run_records: list[ReplicationResult] = []

    for scenario in scenarios:
        for replication in range(1, replications + 1):
            seed = seed_origin + (replication - 1)
            run_id = f"{scenario.scenario_id}-rep-{replication:04d}"
            config = replace(
                base_config,
                **cast(Any, dict(scenario.overrides)),
                seed=seed,
                run_id=run_id,
            )
            with LifecycleLedger() as ledger:
                result = LifecycleSimulator(config, ledger).run()
            cost = evaluate_lifecycle_cost(
                result, rates, route_distance=route_distance
            )
            run_records.append(
                ReplicationResult(
                    scenario_id=scenario.scenario_id,
                    replication=replication,
                    seed=seed,
                    completed_cycles=result.completed_cycles,
                    throughput_per_100_hours=result.throughput_per_100_hours,
                    mean_cycle_time_hours=result.mean_cycle_time_hours,
                    lost_packages=result.lost_packages,
                    retired_packages=result.retired_packages,
                    available_packages=result.state_counts[PackageState.AVAILABLE],
                    total_cost=cost.total,
                    cost_per_completed_cycle=cost.cost_per_completed_cycle,
                    inspection_utilization_pct=result.station_metrics[
                        StationName.INSPECTION
                    ].utilization_pct,
                    repair_utilization_pct=result.station_metrics[
                        StationName.REPAIR
                    ].utilization_pct,
                    cleaning_utilization_pct=result.station_metrics[
                        StationName.CLEANING
                    ].utilization_pct,
                    mean_station_queue_wait_hours=(
                        sum(
                            metric.total_queue_wait_hours
                            for metric in result.station_metrics.values()
                        )
                        / max(
                            1,
                            sum(
                                metric.jobs_arrived
                                for metric in result.station_metrics.values()
                            ),
                        )
                    ),
                )
            )

    summaries_raw = [
        _summarize(
            scenario,
            [row for row in run_records if row.scenario_id == scenario.scenario_id],
        )
        for scenario in scenarios
    ]
    baseline = summaries_raw[0]
    summaries: list[ScenarioSummary] = []
    for summary in summaries_raw:
        throughput_delta = _relative_delta(
            summary.mean_throughput_per_100_hours,
            baseline.mean_throughput_per_100_hours,
        )
        cost_delta = _relative_delta_optional(
            summary.mean_cost_per_completed_cycle,
            baseline.mean_cost_per_completed_cycle,
        )
        summaries.append(
            replace(
                summary,
                throughput_delta_vs_baseline_pct=throughput_delta,
                cost_per_cycle_delta_vs_baseline_pct=cost_delta,
            )
        )
    return ExperimentResult(
        base_seed=seed_origin,
        base_config=base_config,
        scenarios=tuple(scenarios),
        cost_rates=rates,
        route_distance=route_distance,
        replications=tuple(run_records),
        summaries=tuple(summaries),
    )


def write_experiment_reports(
    result: ExperimentResult, output_prefix: Path
) -> tuple[Path, Path, Path]:
    """Atomically write summary, replication, and configuration reports."""
    prefix = Path(output_prefix)
    prefix.parent.mkdir(parents=True, exist_ok=True)
    summary_path = prefix.with_name(prefix.name + "-summary.csv")
    replication_path = prefix.with_name(prefix.name + "-replications.csv")
    manifest_path = prefix.with_name(prefix.name + "-manifest.json")
    _atomic_csv(summary_path, _summary_rows(result.summaries))
    _atomic_csv(replication_path, _replication_rows(result.replications))
    _atomic_json(manifest_path, _experiment_manifest(result))
    return summary_path, replication_path, manifest_path


_T95_CRITICAL_BY_DF = (
    0.0,
    12.706204736,
    4.302652730,
    3.182446305,
    2.776445105,
    2.570581836,
    2.446911851,
    2.364624252,
    2.306004135,
    2.262157163,
    2.228138852,
    2.200985160,
    2.178812830,
    2.160368656,
    2.144786688,
    2.131449546,
    2.119905299,
    2.109815578,
    2.100922040,
    2.093024054,
    2.085963447,
    2.079613845,
    2.073873068,
    2.068657610,
    2.063898562,
    2.059538553,
    2.055529439,
    2.051830516,
    2.048407142,
    2.045229642,
    2.042272456,
)


def _student_t_critical_95(degrees_of_freedom: int) -> float:
    if degrees_of_freedom < 1:
        raise ValueError("degrees_of_freedom must be positive")
    if degrees_of_freedom < len(_T95_CRITICAL_BY_DF):
        return _T95_CRITICAL_BY_DF[degrees_of_freedom]
    return _T95_CRITICAL_BY_DF[-1]


def _summarize(
    scenario: ScenarioSpec, rows: Sequence[ReplicationResult]
) -> ScenarioSummary:
    throughput = [row.throughput_per_100_hours for row in rows]
    mean_throughput = statistics.fmean(throughput)
    standard_error = statistics.stdev(throughput) / math.sqrt(len(throughput))
    critical_value = _student_t_critical_95(len(throughput) - 1)
    mean_completed_cycles = statistics.fmean(row.completed_cycles for row in rows)
    mean_total_cost = statistics.fmean(row.total_cost for row in rows)
    total_completed_cycles = sum(row.completed_cycles for row in rows)
    pooled_cost_per_cycle = (
        sum(row.total_cost for row in rows) / total_completed_cycles
        if total_completed_cycles
        else None
    )
    return ScenarioSummary(
        scenario_id=scenario.scenario_id,
        description=scenario.description,
        replications=len(rows),
        mean_completed_cycles=mean_completed_cycles,
        completed_cycles_sd=statistics.pstdev(row.completed_cycles for row in rows),
        mean_throughput_per_100_hours=mean_throughput,
        throughput_ci95_low=max(
            0.0, mean_throughput - critical_value * standard_error
        ),
        throughput_ci95_high=mean_throughput + critical_value * standard_error,
        mean_cycle_time_hours=statistics.fmean(
            row.mean_cycle_time_hours for row in rows
        ),
        mean_total_cost=mean_total_cost,
        mean_cost_per_completed_cycle=pooled_cost_per_cycle,
        mean_lost_packages=statistics.fmean(row.lost_packages for row in rows),
        mean_retired_packages=statistics.fmean(row.retired_packages for row in rows),
        mean_available_packages=statistics.fmean(
            row.available_packages for row in rows
        ),
        inspection_utilization_pct=statistics.fmean(
            row.inspection_utilization_pct for row in rows
        ),
        repair_utilization_pct=statistics.fmean(
            row.repair_utilization_pct for row in rows
        ),
        cleaning_utilization_pct=statistics.fmean(
            row.cleaning_utilization_pct for row in rows
        ),
        mean_station_queue_wait_hours=statistics.fmean(
            row.mean_station_queue_wait_hours for row in rows
        ),
        throughput_delta_vs_baseline_pct=0.0,
        cost_per_cycle_delta_vs_baseline_pct=0.0,
    )


def _relative_delta(value: float, baseline: float) -> float | None:
    if baseline == 0:
        return 0.0 if value == 0 else None
    return (value - baseline) / abs(baseline) * 100


def _relative_delta_optional(
    value: float | None, baseline: float | None
) -> float | None:
    if value is None or baseline is None:
        return None
    return _relative_delta(value, baseline)


def _experiment_manifest(result: ExperimentResult) -> dict[str, object]:
    config = {
        item.name: _json_value(getattr(result.base_config, item.name))
        for item in fields(SimulationConfig)
    }
    return {
        "manifest_schema_version": 1,
        "base_seed": result.base_seed,
        "replications_per_scenario": len(
            [row for row in result.replications if row.scenario_id == "baseline"]
        ),
        "base_config": config,
        "cost_unit": result.cost_rates.cost_unit,
        "cost_rates": result.cost_rates.as_mapping(),
        "route_distance": result.route_distance,
        "scenarios": [
            {
                "scenario_id": scenario.scenario_id,
                "description": scenario.description,
                "overrides": dict(scenario.overrides),
            }
            for scenario in result.scenarios
        ],
        "replication_seeds": [
            {
                "scenario_id": row.scenario_id,
                "replication": row.replication,
                "seed": row.seed,
            }
            for row in result.replications
        ],
        "statistical_interval": {
            "method": "two-sided Student t interval",
            "confidence_level": 0.95,
            "standard_deviation": "sample standard deviation (n - 1 denominator)",
            "critical_value_note": (
                "For degrees of freedom above 30, the df=30 critical value is "
                "used as a conservative upper bound."
            ),
        },
        "random_stream_note": (
            "The same seed is assigned to matching replication numbers across "
            "scenarios, but event paths can consume random draws differently; "
            "this is not guaranteed common-random-number pairing."
        ),
    }


def _json_value(value: object) -> object:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    return value


def _atomic_json(path: Path, payload: Mapping[str, object]) -> None:
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            json.dump(payload, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        Path(temporary_name).replace(path)
    except BaseException:
        Path(temporary_name).unlink(missing_ok=True)
        raise


def _atomic_csv(path: Path, rows: Sequence[Mapping[str, object]]) -> None:
    if not rows:
        raise ScenarioError("cannot write an empty report")
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
            stream.flush()
            os.fsync(stream.fileno())
        Path(temporary_name).replace(path)
    except BaseException:
        Path(temporary_name).unlink(missing_ok=True)
        raise


def _summary_rows(summaries: Sequence[ScenarioSummary]) -> list[dict[str, object]]:
    return [
        {
            "scenario_id": item.scenario_id,
            "description": item.description,
            "replications": item.replications,
            "mean_completed_cycles": item.mean_completed_cycles,
            "completed_cycles_sd": item.completed_cycles_sd,
            "mean_throughput_per_100_hours": item.mean_throughput_per_100_hours,
            "throughput_ci95_low": item.throughput_ci95_low,
            "throughput_ci95_high": item.throughput_ci95_high,
            "mean_cycle_time_hours": item.mean_cycle_time_hours,
            "mean_total_cost": item.mean_total_cost,
            "mean_cost_per_completed_cycle": item.mean_cost_per_completed_cycle,
            "mean_lost_packages": item.mean_lost_packages,
            "mean_retired_packages": item.mean_retired_packages,
            "mean_available_packages": item.mean_available_packages,
            "inspection_utilization_pct": item.inspection_utilization_pct,
            "repair_utilization_pct": item.repair_utilization_pct,
            "cleaning_utilization_pct": item.cleaning_utilization_pct,
            "mean_station_queue_wait_hours": item.mean_station_queue_wait_hours,
            "throughput_delta_vs_baseline_pct": item.throughput_delta_vs_baseline_pct,
            "cost_per_cycle_delta_vs_baseline_pct": (
                item.cost_per_cycle_delta_vs_baseline_pct
            ),
        }
        for item in summaries
    ]


def _replication_rows(rows: Sequence[ReplicationResult]) -> list[dict[str, object]]:
    return [
        {
            "scenario_id": row.scenario_id,
            "replication": row.replication,
            "seed": row.seed,
            "completed_cycles": row.completed_cycles,
            "throughput_per_100_hours": row.throughput_per_100_hours,
            "mean_cycle_time_hours": row.mean_cycle_time_hours,
            "lost_packages": row.lost_packages,
            "retired_packages": row.retired_packages,
            "available_packages": row.available_packages,
            "total_cost": row.total_cost,
            "cost_per_completed_cycle": row.cost_per_completed_cycle,
            "inspection_utilization_pct": row.inspection_utilization_pct,
            "repair_utilization_pct": row.repair_utilization_pct,
            "cleaning_utilization_pct": row.cleaning_utilization_pct,
            "mean_station_queue_wait_hours": row.mean_station_queue_wait_hours,
        }
        for row in rows
    ]
