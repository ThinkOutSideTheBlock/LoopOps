from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from loopops.lifecycle import (
    LifecycleAction,
    LifecycleLedger,
    PackageAlreadyRegisteredError,
    PackageNotFoundError,
    PackageState,
)


def test_registration_and_state_are_reconstructed_from_events() -> None:
    with LifecycleLedger() as ledger:
        registered = ledger.register_package(
            "crate-001",
            actor="operator-1",
            metadata={"material": "HDPE", "batch": 7},
        )

        assert registered.sequence == 1
        assert registered.from_state is None
        assert registered.to_state is PackageState.AVAILABLE
        assert registered.event_type == "package_registered"
        assert ledger.get_state("crate-001") is PackageState.AVAILABLE

        snapshot = ledger.get_snapshot("crate-001")
        assert snapshot.event_count == 1
        assert snapshot.last_event.event_id == registered.event_id


def test_full_package_cycle_is_append_only_and_sequential(tmp_path: Path) -> None:
    database = tmp_path / "lifecycle.sqlite3"
    with LifecycleLedger(database) as ledger:
        ledger.register_package("crate-002", actor="system")
        ledger.transition("crate-002", LifecycleAction.CHECK_OUT, actor="warehouse")
        ledger.transition("crate-002", LifecycleAction.RETURN, actor="customer")
        ledger.transition(
            "crate-002", LifecycleAction.START_INSPECTION, actor="inspector"
        )
        ledger.transition(
            "crate-002", LifecycleAction.SEND_TO_REPAIR, actor="inspector"
        )
        ledger.transition(
            "crate-002", LifecycleAction.SEND_TO_CLEANING, actor="technician"
        )
        ledger.transition(
            "crate-002", LifecycleAction.COMPLETE_CLEANING, actor="technician"
        )

        snapshot = ledger.get_snapshot("crate-002")
        events = ledger.list_events("crate-002")
        assert snapshot.state is PackageState.AVAILABLE
        assert snapshot.event_count == 7
        assert [event.sequence for event in events] == list(range(1, 8))
        assert [event.to_state for event in events] == [
            PackageState.AVAILABLE,
            PackageState.IN_USE,
            PackageState.RETURNED,
            PackageState.INSPECTION,
            PackageState.REPAIR,
            PackageState.CLEANING,
            PackageState.AVAILABLE,
        ]
        assert events[4].event_type == "sent_to_repair"

    with sqlite3.connect(database) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "UPDATE lifecycle_events SET actor = 'tampered' WHERE package_id = ?",
                ("crate-002",),
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "DELETE FROM lifecycle_events WHERE package_id = ?",
                ("crate-002",),
            )


def test_ledger_persists_and_reads_events_after_reopening(tmp_path: Path) -> None:
    database = tmp_path / "persistent.sqlite3"
    with LifecycleLedger(database) as ledger:
        ledger.register_package("crate-003", actor="system")
        ledger.transition("crate-003", LifecycleAction.CHECK_OUT, actor="operator")

    with LifecycleLedger(database) as reopened:
        assert reopened.get_state("crate-003") is PackageState.IN_USE
        assert len(reopened.list_events("crate-003")) == 2


def test_duplicate_registration_is_rejected_without_appending() -> None:
    with LifecycleLedger() as ledger:
        ledger.register_package("crate-004", actor="system")
        with pytest.raises(PackageAlreadyRegisteredError):
            ledger.register_package("crate-004", actor="system")
        assert len(ledger.list_events("crate-004")) == 1


def test_unknown_package_operations_are_rejected() -> None:
    with LifecycleLedger() as ledger:
        with pytest.raises(PackageNotFoundError):
            ledger.get_state("missing")
        with pytest.raises(PackageNotFoundError):
            ledger.transition("missing", LifecycleAction.CHECK_OUT, actor="operator")
        with pytest.raises(PackageNotFoundError):
            ledger.list_events("missing")


def test_invalid_transition_does_not_append_an_event() -> None:
    with LifecycleLedger() as ledger:
        ledger.register_package("crate-005", actor="system")
        with pytest.raises(ValueError, match="not allowed"):
            ledger.transition("crate-005", LifecycleAction.RETURN, actor="operator")
        assert len(ledger.list_events("crate-005")) == 1
        assert ledger.get_state("crate-005") is PackageState.AVAILABLE


def test_event_timestamp_is_normalized_to_utc_and_metadata_is_read_only() -> None:
    local_time = datetime(2026, 1, 2, 12, 0, tzinfo=timezone(timedelta(hours=3)))
    with LifecycleLedger() as ledger:
        event = ledger.register_package(
            "crate-006",
            actor="system",
            occurred_at=local_time,
            metadata={"condition": "new"},
        )
        assert event.occurred_at == datetime(2026, 1, 2, 9, 0, tzinfo=UTC)
        assert event.metadata["condition"] == "new"
        with pytest.raises(TypeError):
            event.metadata["condition"] = "tampered"  # type: ignore[index]


def test_naive_timestamp_is_rejected_without_partial_write() -> None:
    with LifecycleLedger() as ledger:
        with pytest.raises(ValueError, match="timezone-aware"):
            ledger.register_package(
                "crate-007",
                actor="system",
                occurred_at=datetime(2026, 1, 2, 12, 0),
            )
        with pytest.raises(PackageNotFoundError):
            ledger.get_state("crate-007")


def test_non_json_metadata_is_rejected_before_write() -> None:
    with LifecycleLedger() as ledger:
        with pytest.raises(ValueError, match="JSON-compatible"):
            ledger.register_package(
                "crate-008",
                actor="system",
                metadata={"not_serializable": object()},
            )
        with pytest.raises(PackageNotFoundError):
            ledger.get_state("crate-008")


def test_event_query_can_resume_after_a_sequence_number() -> None:
    with LifecycleLedger() as ledger:
        ledger.register_package("crate-009", actor="system")
        ledger.transition("crate-009", LifecycleAction.CHECK_OUT, actor="warehouse")
        ledger.transition("crate-009", LifecycleAction.RETURN, actor="customer")

        remaining = ledger.list_events("crate-009", after_sequence=1)
        assert [event.sequence for event in remaining] == [2, 3]
        assert ledger.list_events("crate-009", after_sequence=3) == ()


def test_invalid_event_query_cursor_is_rejected() -> None:
    with LifecycleLedger() as ledger:
        ledger.register_package("crate-010", actor="system")
        with pytest.raises(ValueError, match="must not be negative"):
            ledger.list_events("crate-010", after_sequence=-1)

def test_lifecycle_rejects_backdated_event_without_partial_write() -> None:
    first = datetime(2026, 1, 2, 10, 0, tzinfo=UTC)
    second = first + timedelta(hours=1)
    backdated = first + timedelta(minutes=30)
    with LifecycleLedger() as ledger:
        ledger.register_package("crate-time", actor="system", occurred_at=first)
        ledger.transition(
            "crate-time",
            LifecycleAction.CHECK_OUT,
            actor="warehouse",
            occurred_at=second,
        )
        with pytest.raises(ValueError, match="not be earlier"):
            ledger.transition(
                "crate-time",
                LifecycleAction.RETURN,
                actor="customer",
                occurred_at=backdated,
            )
        assert len(ledger.list_events("crate-time")) == 2
        assert ledger.get_state("crate-time") is PackageState.IN_USE


def test_lifecycle_metadata_is_recursively_immutable() -> None:
    with LifecycleLedger() as ledger:
        event = ledger.register_package(
            "crate-deep-metadata",
            actor="system",
            metadata={"nested": {"items": [1, {"label": "original"}]}},
        )
        nested = event.metadata["nested"]
        assert nested["items"][1]["label"] == "original"  # type: ignore[index]
        with pytest.raises(TypeError):
            nested["flag"] = True  # type: ignore[index]
        with pytest.raises(TypeError):
            nested["items"][1]["label"] = "changed"  # type: ignore[index]
        with pytest.raises(AttributeError):
            nested["items"].append(2)  # type: ignore[attr-defined]
