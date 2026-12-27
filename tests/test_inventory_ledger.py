from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from loopops.inventory import (
    InsufficientStockError,
    InventoryLedger,
    InventoryMovement,
    MovementType,
)


def test_receipt_issue_and_balance_projection() -> None:
    with InventoryLedger() as ledger:
        receipt = ledger.receive("repair-kit", "depot-a", 12, actor="buyer")
        issue = ledger.issue("repair-kit", "depot-a", 5, actor="maintenance")
        balance = ledger.get_balance("repair-kit", "depot-a")

    assert receipt.quantity_delta == 12
    assert issue.quantity_delta == -5
    assert balance.on_hand == 7
    assert balance.event_count == 2


def test_issue_beyond_available_stock_is_rejected_without_partial_write() -> None:
    with InventoryLedger() as ledger:
        ledger.receive("filter", "repair-shop", 3, actor="buyer")
        with pytest.raises(InsufficientStockError):
            ledger.issue("filter", "repair-shop", 4, actor="technician")
        assert ledger.get_balance("filter", "repair-shop").on_hand == 3
        assert len(ledger.list_events("filter", "repair-shop")) == 1


def test_transfer_is_atomic_and_idempotent() -> None:
    with InventoryLedger() as ledger:
        ledger.receive("crate", "north", 10, actor="warehouse")
        outbound, inbound = ledger.transfer(
            "crate",
            "north",
            "south",
            4,
            actor="dispatcher",
            source_event_id="move-001",
        )
        repeated = ledger.transfer(
            "crate",
            "north",
            "south",
            4,
            actor="dispatcher",
            source_event_id="move-001",
        )

        assert repeated[0].event_id == outbound.event_id
        assert repeated[1].event_id == inbound.event_id
        assert ledger.get_balance("crate", "north").on_hand == 6
        assert ledger.get_balance("crate", "south").on_hand == 4

        with pytest.raises(InsufficientStockError):
            ledger.transfer("crate", "north", "south", 7, actor="dispatcher")
        assert ledger.get_balance("crate", "north").on_hand == 6
        assert ledger.get_balance("crate", "south").on_hand == 4


def test_source_event_id_prevents_duplicate_posting() -> None:
    with InventoryLedger() as ledger:
        first = ledger.receive(
            "label-roll", "depot", 5, actor="buyer", source_event_id="purchase-22"
        )
        second = ledger.receive(
            "label-roll", "depot", 5, actor="buyer", source_event_id="purchase-22"
        )
        assert first.event_id == second.event_id
        assert ledger.get_balance("label-roll", "depot").on_hand == 5
        with pytest.raises(RuntimeError, match="different movement"):
            ledger.receive(
                "label-roll", "depot", 6, actor="buyer", source_event_id="purchase-22"
            )


def test_events_are_append_only() -> None:
    with InventoryLedger() as ledger:
        event = ledger.receive("seal", "depot", 4, actor="buyer")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            ledger._connection.execute(
                "UPDATE inventory_events SET quantity_delta = 9 WHERE event_id = ?",
                (event.event_id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            ledger._connection.execute(
                "DELETE FROM inventory_events WHERE event_id = ?", (event.event_id,)
            )


def test_persistent_ledger_survives_reopen(tmp_path) -> None:
    database = tmp_path / "inventory.sqlite3"
    with InventoryLedger(database) as ledger:
        assert ledger._connection.execute("PRAGMA user_version").fetchone()[0] == 1
        ledger.receive("tote", "hub", 8, actor="system")
    with InventoryLedger(database) as reopened:
        assert reopened.get_balance("tote", "hub").on_hand == 8
        assert [event.sequence for event in reopened.list_events("tote", "hub")] == [1]


def test_timestamps_are_normalized_to_utc() -> None:
    local = datetime(2026, 2, 1, 12, tzinfo=UTC) + timedelta(hours=3)
    with InventoryLedger() as ledger:
        event = ledger.receive("strap", "hub", 1, actor="system", occurred_at=local)
    assert event.occurred_at.utcoffset() == timedelta(0)
    assert event.occurred_at.hour == 15


def test_list_events_resumes_after_sequence() -> None:
    with InventoryLedger() as ledger:
        ledger.receive("tote", "hub", 5, actor="system")
        ledger.issue("tote", "hub", 1, actor="operator")
        ledger.receive("tote", "hub", 2, actor="system")
        assert [
            event.sequence
            for event in ledger.list_events("tote", "hub", after_sequence=1)
        ] == [2, 3]


def test_post_movements_rolls_back_the_entire_batch_on_shortage() -> None:
    with InventoryLedger() as ledger:
        ledger.receive("filter", "repair-shop", 5, actor="buyer")
        movements = [
            InventoryMovement(
                item_id="filter",
                location_id="repair-shop",
                quantity_delta=-2,
                movement_type=MovementType.ISSUE,
                actor="technician",
                source_event_id="repair-001",
            ),
            InventoryMovement(
                item_id="filter",
                location_id="repair-shop",
                quantity_delta=-6,
                movement_type=MovementType.ISSUE,
                actor="technician",
                source_event_id="repair-002",
            ),
        ]

        with pytest.raises(InsufficientStockError):
            ledger.post_movements(movements)

        assert ledger.get_balance("filter", "repair-shop").on_hand == 5
        assert len(ledger.list_events("filter", "repair-shop")) == 1
        assert ledger.get_event_by_source_id("repair-001") is None


def test_post_movements_idempotency_includes_explicit_event_time() -> None:
    first_time = datetime(2026, 3, 1, 10, tzinfo=UTC)
    second_time = datetime(2026, 3, 1, 11, tzinfo=UTC)
    with InventoryLedger() as ledger:
        first = InventoryMovement(
            item_id="tote",
            location_id="hub",
            quantity_delta=3,
            movement_type=MovementType.RECEIPT,
            actor="buyer",
            occurred_at=first_time,
            source_event_id="receiving-001",
        )
        ledger.post_movements([first])
        changed = InventoryMovement(
            item_id="tote",
            location_id="hub",
            quantity_delta=3,
            movement_type=MovementType.RECEIPT,
            actor="buyer",
            occurred_at=second_time,
            source_event_id="receiving-001",
        )
        with pytest.raises(RuntimeError, match="different movement"):
            ledger.post_movements([changed])
        assert ledger.get_balance("tote", "hub").on_hand == 3


def test_inventory_movement_enforces_movement_sign_convention() -> None:
    with pytest.raises(ValueError, match="receipt movements require a positive"):
        InventoryMovement(
            item_id="crate",
            location_id="depot",
            quantity_delta=-2,
            movement_type=MovementType.RECEIPT,
            actor="operator",
        )
    with pytest.raises(ValueError, match="issue movements require a negative"):
        InventoryMovement(
            item_id="crate",
            location_id="depot",
            quantity_delta=2,
            movement_type=MovementType.ISSUE,
            actor="operator",
        )
    adjustment = InventoryMovement(
        item_id="crate",
        location_id="depot",
        quantity_delta=-1,
        movement_type=MovementType.ADJUSTMENT,
        actor="operator",
    )
    assert adjustment.quantity_delta == -1


def test_inventory_movement_sign_is_enforced_by_database_trigger() -> None:
    with InventoryLedger() as ledger:
        with pytest.raises(sqlite3.IntegrityError, match="quantity sign disagree"):
            ledger._connection.execute(
                """INSERT INTO inventory_events (
                    event_id, item_id, location_id, sequence, movement_type,
                    quantity_delta, occurred_at, actor, reference_id,
                    source_event_id, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    "bad-event",
                    "crate",
                    "depot",
                    1,
                    MovementType.RECEIPT.value,
                    -1,
                    datetime(2026, 1, 1, tzinfo=UTC).isoformat(),
                    "operator",
                    None,
                    None,
                    "{}",
                ),
            )
        assert ledger.get_balance("crate", "depot").on_hand == 0

def test_inventory_event_metadata_is_recursively_immutable() -> None:
    with InventoryLedger() as ledger:
        event = ledger.receive(
            "crate",
            "depot",
            1,
            actor="operator",
            metadata={"nested": {"items": ["original"]}},
        )
        nested = event.metadata["nested"]
        assert nested["items"][0] == "original"  # type: ignore[index]
        with pytest.raises(TypeError):
            nested["items"][0] = "changed"  # type: ignore[index]
        with pytest.raises(AttributeError):
            nested["items"].append("extra")  # type: ignore[attr-defined]
