from __future__ import annotations

import argparse
import json

from loopops.lifecycle.cli import add_lifecycle_subcommands, run_lifecycle_command


def test_simulate_lifecycle_cli_writes_report_and_persistent_ledger(tmp_path) -> None:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    add_lifecycle_subcommands(subparsers)
    report = tmp_path / "run.json"
    database = tmp_path / "runtime.sqlite3"
    args = parser.parse_args(
        [
            "simulate-lifecycle",
            "--packages",
            "6",
            "--horizon-hours",
            "24",
            "--seed",
            "5",
            "--run-id",
            "cli-test",
            "--ledger",
            str(database),
            "--output",
            str(report),
        ]
    )
    assert run_lifecycle_command(args) == 0
    payload = json.loads(report.read_text())
    assert payload["run_id"] == "cli-test"
    assert payload["package_count"] == 6
    assert payload["event_count"] >= 6
    assert database.is_file()


def test_compare_scenarios_cli_writes_summary_and_replications(tmp_path) -> None:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    add_lifecycle_subcommands(subparsers)
    prefix = tmp_path / "reports" / "capacity"
    args = parser.parse_args(
        [
            "compare-scenarios",
            "--packages",
            "6",
            "--horizon-hours",
            "24",
            "--replications",
            "2",
            "--seed",
            "3",
            "--inspection-cost",
            "1.5",
            "--cost-unit",
            "EUR",
            "--output-prefix",
            str(prefix),
        ]
    )
    assert run_lifecycle_command(args) == 0
    assert (tmp_path / "reports" / "capacity-summary.csv").is_file()
    assert (tmp_path / "reports" / "capacity-replications.csv").is_file()
    manifest = tmp_path / "reports" / "capacity-manifest.json"
    assert manifest.is_file()
    payload = json.loads(manifest.read_text())
    assert payload["cost_rates"]["inspection_cost"] == 1.5
    assert payload["cost_unit"] == "EUR"
