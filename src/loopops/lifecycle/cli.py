"""Command-line entry points for lifecycle runs and capacity experiments."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

from loopops.decision.costs import LifecycleCostRates
from loopops.decision.scenarios import (
    default_capacity_scenarios,
    run_scenario_experiment,
    write_experiment_reports,
)
from loopops.lifecycle.ledger import LifecycleLedger
from loopops.lifecycle.simulation import (
    LifecycleSimulator,
    SimulationConfig,
    SimulationResult,
)


def add_lifecycle_subcommands(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    simulate = subparsers.add_parser(
        "simulate-lifecycle",
        help="run a package lifecycle simulation and persist its event ledger",
    )
    simulate.add_argument("--packages", type=int, default=40)
    simulate.add_argument("--horizon-hours", type=float, default=168.0)
    simulate.add_argument("--seed", type=int, default=7)
    simulate.add_argument("--dispatch-interval-hours", type=float, default=1.0)
    simulate.add_argument("--dispatch-batch-size", type=int, default=4)
    simulate.add_argument("--inspection-servers", type=int, default=2)
    simulate.add_argument("--repair-servers", type=int, default=1)
    simulate.add_argument("--cleaning-servers", type=int, default=3)
    simulate.add_argument("--run-id", default=None)
    simulate.add_argument(
        "--ledger",
        type=Path,
        default=Path("data/runtime/lifecycle.sqlite3"),
        help="SQLite event ledger path (default: data/runtime/lifecycle.sqlite3)",
    )
    simulate.add_argument("--output", type=Path, default=None)

    compare = subparsers.add_parser(
        "compare-scenarios",
        help="compare baseline and station-capacity alternatives over multiple seeds",
    )
    compare.add_argument("--packages", type=int, default=40)
    compare.add_argument("--horizon-hours", type=float, default=168.0)
    compare.add_argument("--replications", type=int, default=10)
    compare.add_argument("--seed", type=int, default=7)
    compare.add_argument(
        "--cost-unit",
        default="unspecified",
        help="label for all supplied cost rates, for example EUR or USD",
    )
    compare.add_argument(
        "--route-distance",
        type=float,
        default=0.0,
        help="total routing distance to price with the routing cost rate",
    )
    compare.add_argument(
        "--output-prefix",
        type=Path,
        default=Path("reports/generated/lifecycle-capacity"),
    )
    for option, default in (
        ("checkout-cost", 0.0),
        ("inspection-cost", 0.0),
        ("repair-cost", 0.0),
        ("cleaning-cost", 0.0),
        ("lost-asset-replacement-cost", 0.0),
        ("retired-asset-replacement-cost", 0.0),
        ("queue-wait-cost-per-hour", 0.0),
        ("inspection-server-hour-cost", 0.0),
        ("repair-server-hour-cost", 0.0),
        ("cleaning-server-hour-cost", 0.0),
        ("routing-cost-per-distance-unit", 0.0),
    ):
        compare.add_argument(f"--{option}", type=float, default=default)


def run_lifecycle_command(args: argparse.Namespace) -> int:
    try:
        if args.command == "simulate-lifecycle":
            config = SimulationConfig(
                package_count=args.packages,
                horizon_hours=args.horizon_hours,
                seed=args.seed,
                dispatch_interval_hours=args.dispatch_interval_hours,
                dispatch_batch_size=args.dispatch_batch_size,
                inspection_servers=args.inspection_servers,
                repair_servers=args.repair_servers,
                cleaning_servers=args.cleaning_servers,
                run_id=args.run_id,
            )
            with LifecycleLedger(args.ledger) as ledger:
                result = LifecycleSimulator(config, ledger).run()
            payload = _simulation_payload(result)
            if args.output is None:
                print(json.dumps(payload, indent=2, sort_keys=True))
            else:
                _write_json(args.output, payload)
                print(f"Simulation report: {args.output}")
                print(f"Event ledger:      {args.ledger}")
            return 0

        if args.command == "compare-scenarios":
            config = SimulationConfig(
                package_count=args.packages,
                horizon_hours=args.horizon_hours,
                seed=args.seed,
            )
            rates = LifecycleCostRates(
                checkout_cost=args.checkout_cost,
                inspection_cost=args.inspection_cost,
                repair_cost=args.repair_cost,
                cleaning_cost=args.cleaning_cost,
                lost_asset_replacement_cost=args.lost_asset_replacement_cost,
                retired_asset_replacement_cost=args.retired_asset_replacement_cost,
                queue_wait_cost_per_hour=args.queue_wait_cost_per_hour,
                inspection_server_hour_cost=args.inspection_server_hour_cost,
                repair_server_hour_cost=args.repair_server_hour_cost,
                cleaning_server_hour_cost=args.cleaning_server_hour_cost,
                routing_cost_per_distance_unit=(
                    args.routing_cost_per_distance_unit
                ),
                cost_unit=args.cost_unit,
            )
            experiment_result = run_scenario_experiment(
                config,
                default_capacity_scenarios(config),
                replications=args.replications,
                cost_rates=rates,
                route_distance=args.route_distance,
            )
            summary_path, replication_path, manifest_path = write_experiment_reports(
                experiment_result, args.output_prefix
            )
            print(f"Scenario summary: {summary_path}")
            print(f"Replication data: {replication_path}")
            print(f"Experiment manifest: {manifest_path}")
            for item in experiment_result.summaries:
                print(
                    f"{item.scenario_id:24} "
                    f"throughput={item.mean_throughput_per_100_hours:.3f}/100h "
                    f"cost/cycle={item.mean_cost_per_completed_cycle} "
                    f"{experiment_result.cost_rates.cost_unit}"
                )
            return 0

        raise ValueError(f"unsupported lifecycle command: {args.command}")
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        print(f"loopops: error: {exc}", file=sys.stderr)
        return 2


def _simulation_payload(result: SimulationResult) -> dict[str, object]:
    return {
        "run_id": result.run_id,
        "seed": result.seed,
        "horizon_hours": result.horizon_hours,
        "package_count": result.package_count,
        "checkout_count": result.checkout_count,
        "completed_cycles": result.completed_cycles,
        "lost_packages": result.lost_packages,
        "retired_packages": result.retired_packages,
        "in_process_packages": result.in_process_packages,
        "event_count": result.event_count,
        "mean_cycle_time_hours": result.mean_cycle_time_hours,
        "throughput_per_100_hours": result.throughput_per_100_hours,
        "state_counts": {
            state.value: count for state, count in result.state_counts.items()
        },
        "stations": {
            name.value: {
                "capacity": metric.capacity,
                "jobs_arrived": metric.jobs_arrived,
                "jobs_started": metric.jobs_started,
                "jobs_completed": metric.jobs_completed,
                "running_at_horizon": metric.running_at_horizon,
                "queued_at_horizon": metric.queued_at_horizon,
                "total_queue_wait_hours": metric.total_queue_wait_hours,
                "mean_queue_wait_hours": metric.mean_queue_wait_hours,
                "busy_hours": metric.busy_hours,
                "utilization_pct": metric.utilization_pct,
            }
            for name, metric in result.station_metrics.items()
        },
    }


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
        temporary.replace(path)
    except BaseException:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise
