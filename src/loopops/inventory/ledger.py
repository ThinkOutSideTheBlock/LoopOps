"""Transactional SQLite inventory ledger with append-only event history."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from types import TracebackType
from typing import cast
from uuid import uuid4

from loopops._immutable import thaw_mapping
from loopops.inventory.models import (
    InventoryBalance,
    InventoryEvent,
    InventoryMovement,
    MovementType,
)


class InventoryLedgerError(RuntimeError):
    """Base error raised by inventory ledger operations."""


class InsufficientStockError(InventoryLedgerError):
    """Raised when an issue or transfer would make stock negative."""


class InventoryLedger:
    """Append-only stock ledger; balances are projections of movement events.

    Every write is performed under ``BEGIN IMMEDIATE``. The balance check and
    event insert therefore share one SQLite write transaction, preventing two
    concurrent writers from issuing the same available units.
    """

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._path = str(path)
        if self._path != ":memory:":
            db_path = Path(self._path).expanduser()
            db_path.parent.mkdir(parents=True, exist_ok=True)
            self._path = str(db_path)
        self._lock = RLock()
        self._closed = False
        self._connection = sqlite3.connect(
            self._path,
            timeout=30.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA busy_timeout = 30000")
        if self._path != ":memory:":
            self._connection.execute("PRAGMA journal_mode = WAL")
        self._initialize_schema()

    def _initialize_schema(self) -> None:
        schema_version = int(
            self._connection.execute("PRAGMA user_version").fetchone()[0]
        )
        if schema_version > 1:
            raise InventoryLedgerError(
                "inventory schema version "
                f"{schema_version} is newer than supported version 1"
            )
        self._connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS inventory_events (
                event_id TEXT PRIMARY KEY,
                item_id TEXT NOT NULL,
                location_id TEXT NOT NULL,
                sequence INTEGER NOT NULL CHECK(sequence > 0),
                movement_type TEXT NOT NULL,
                quantity_delta INTEGER NOT NULL CHECK(quantity_delta <> 0),
                occurred_at TEXT NOT NULL,
                actor TEXT NOT NULL,
                reference_id TEXT,
                source_event_id TEXT UNIQUE,
                metadata_json TEXT NOT NULL,
                UNIQUE(item_id, location_id, sequence)
            );
            CREATE INDEX IF NOT EXISTS idx_inventory_item_location_time
                ON inventory_events(item_id, location_id, occurred_at, sequence);
            CREATE TRIGGER IF NOT EXISTS inventory_events_no_update
            BEFORE UPDATE ON inventory_events
            BEGIN
                SELECT RAISE(ABORT, 'inventory events are append-only');
            END;
            CREATE TRIGGER IF NOT EXISTS inventory_events_no_delete
            BEFORE DELETE ON inventory_events
            BEGIN
                SELECT RAISE(ABORT, 'inventory events are append-only');
            END;
            CREATE TRIGGER IF NOT EXISTS inventory_events_valid_sign
            BEFORE INSERT ON inventory_events
            WHEN
                (NEW.movement_type IN ('receipt', 'transfer_in')
                    AND NEW.quantity_delta <= 0)
                OR (NEW.movement_type IN ('issue', 'transfer_out')
                    AND NEW.quantity_delta >= 0)
                OR NEW.movement_type NOT IN (
                    'receipt', 'issue', 'transfer_in', 'transfer_out', 'adjustment'
                )
            BEGIN
                SELECT RAISE(
                    ABORT, 'inventory movement type and quantity sign disagree'
                );
            END;
            """
        )
        if schema_version == 0:
            self._connection.execute("PRAGMA user_version = 1")

    def receive(
        self,
        item_id: str,
        location_id: str,
        quantity: int,
        *,
        actor: str,
        occurred_at: datetime | None = None,
        reference_id: str | None = None,
        source_event_id: str | None = None,
        metadata: Mapping[str, object] | None = None,
    ) -> InventoryEvent:
        self._validate_quantity(quantity)
        return self._post(
            item_id,
            location_id,
            quantity,
            MovementType.RECEIPT,
            actor=actor,
            occurred_at=occurred_at,
            reference_id=reference_id,
            source_event_id=source_event_id,
            metadata=metadata,
        )

    def issue(
        self,
        item_id: str,
        location_id: str,
        quantity: int,
        *,
        actor: str,
        occurred_at: datetime | None = None,
        reference_id: str | None = None,
        source_event_id: str | None = None,
        metadata: Mapping[str, object] | None = None,
    ) -> InventoryEvent:
        self._validate_quantity(quantity)
        return self._post(
            item_id,
            location_id,
            -quantity,
            MovementType.ISSUE,
            actor=actor,
            occurred_at=occurred_at,
            reference_id=reference_id,
            source_event_id=source_event_id,
            metadata=metadata,
        )

    def adjust(
        self,
        item_id: str,
        location_id: str,
        quantity_delta: int,
        *,
        actor: str,
        occurred_at: datetime | None = None,
        reference_id: str | None = None,
        source_event_id: str | None = None,
        metadata: Mapping[str, object] | None = None,
    ) -> InventoryEvent:
        if isinstance(quantity_delta, bool) or not isinstance(quantity_delta, int):
            raise ValueError("quantity_delta must be an integer")
        if quantity_delta == 0:
            raise ValueError("quantity_delta must not be zero")
        return self._post(
            item_id,
            location_id,
            quantity_delta,
            MovementType.ADJUSTMENT,
            actor=actor,
            occurred_at=occurred_at,
            reference_id=reference_id,
            source_event_id=source_event_id,
            metadata=metadata,
        )

    def transfer(
        self,
        item_id: str,
        source_location: str,
        destination_location: str,
        quantity: int,
        *,
        actor: str,
        occurred_at: datetime | None = None,
        reference_id: str | None = None,
        source_event_id: str | None = None,
        metadata: Mapping[str, object] | None = None,
    ) -> tuple[InventoryEvent, InventoryEvent]:
        self._validate_quantity(quantity)
        self._validate_text(item_id, "item_id")
        self._validate_text(source_location, "source_location")
        self._validate_text(destination_location, "destination_location")
        self._validate_text(actor, "actor")
        if reference_id is not None:
            self._validate_text(reference_id, "reference_id")
        if source_event_id is not None:
            self._validate_text(source_event_id, "source_event_id")
        if source_location == destination_location:
            raise ValueError("source and destination locations must differ")
        timestamp = occurred_at or datetime.now(UTC)
        payload = self._encode_metadata(metadata)
        out_source = f"{source_event_id}:out" if source_event_id else None
        in_source = f"{source_event_id}:in" if source_event_id else None

        with self._lock:
            self._ensure_open()
            with self._write_transaction():
                existing_out = self._find_source_event_locked(out_source)
                existing_in = self._find_source_event_locked(in_source)
                if existing_out is not None or existing_in is not None:
                    if existing_out is None or existing_in is None:
                        raise InventoryLedgerError(
                            "transfer idempotency record is incomplete"
                        )
                    out_event = self._row_to_event(existing_out)
                    in_event = self._row_to_event(existing_in)
                    if (
                        out_event.item_id != item_id
                        or out_event.location_id != source_location
                        or out_event.quantity_delta != -quantity
                        or out_event.actor != actor
                        or out_event.reference_id != reference_id
                        or (
                            occurred_at is not None
                            and out_event.occurred_at != timestamp.astimezone(UTC)
                        )
                        or dict(out_event.metadata) != json.loads(payload)
                        or in_event.item_id != item_id
                        or in_event.location_id != destination_location
                        or in_event.quantity_delta != quantity
                        or in_event.actor != actor
                        or in_event.reference_id != reference_id
                        or (
                            occurred_at is not None
                            and in_event.occurred_at != timestamp.astimezone(UTC)
                        )
                        or dict(in_event.metadata) != json.loads(payload)
                    ):
                        raise InventoryLedgerError(
                            "source_event_id was already used for a different transfer"
                        )
                    return out_event, in_event

                balance = self._balance_locked(item_id, source_location)
                if balance < quantity:
                    raise InsufficientStockError(
                        f"cannot transfer {quantity} {item_id!r} from "
                        f"{source_location!r}; on hand is {balance}"
                    )
                out_event = self._append_locked(
                    item_id,
                    source_location,
                    -quantity,
                    MovementType.TRANSFER_OUT,
                    actor,
                    timestamp,
                    reference_id,
                    out_source,
                    payload,
                )
                in_event = self._append_locked(
                    item_id,
                    destination_location,
                    quantity,
                    MovementType.TRANSFER_IN,
                    actor,
                    timestamp,
                    reference_id,
                    in_source,
                    payload,
                )
                return out_event, in_event

    def post_movements(
        self, movements: tuple[InventoryMovement, ...] | list[InventoryMovement]
    ) -> tuple[InventoryEvent, ...]:
        """Post a sequence of movements atomically, including stock checks."""
        prepared: list[tuple[InventoryMovement, datetime, str]] = []
        for movement in movements:
            self._validate_text(movement.item_id, "item_id")
            self._validate_text(movement.location_id, "location_id")
            self._validate_text(movement.actor, "actor")
            if (
                isinstance(movement.quantity_delta, bool)
                or not isinstance(movement.quantity_delta, int)
                or movement.quantity_delta == 0
            ):
                raise ValueError("quantity_delta must be a non-zero integer")
            if not isinstance(movement.movement_type, MovementType):
                raise ValueError("movement_type must be a MovementType")
            if movement.reference_id is not None:
                self._validate_text(movement.reference_id, "reference_id")
            if movement.source_event_id is not None:
                self._validate_text(movement.source_event_id, "source_event_id")
            timestamp = movement.occurred_at or datetime.now(UTC)
            if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                raise ValueError("occurred_at must be timezone-aware")
            prepared.append(
                (
                    movement,
                    timestamp.astimezone(UTC),
                    self._encode_metadata(movement.metadata),
                )
            )

        with self._lock:
            self._ensure_open()
            with self._write_transaction():
                events: list[InventoryEvent] = []
                for movement, timestamp, metadata_json in prepared:
                    existing = self._find_source_event_locked(movement.source_event_id)
                    if existing is not None:
                        event = self._row_to_event(existing)
                        if (
                            event.item_id != movement.item_id
                            or event.location_id != movement.location_id
                            or event.quantity_delta != movement.quantity_delta
                            or event.movement_type is not movement.movement_type
                            or event.actor != movement.actor
                            or event.reference_id != movement.reference_id
                            or (
                                movement.occurred_at is not None
                                and event.occurred_at != timestamp
                            )
                            or dict(event.metadata) != dict(movement.metadata)
                        ):
                            raise InventoryLedgerError(
                                "source_event_id was already used for a "
                                "different movement"
                            )
                        events.append(event)
                        continue
                    events.append(
                        self._append_locked(
                            movement.item_id,
                            movement.location_id,
                            movement.quantity_delta,
                            movement.movement_type,
                            movement.actor,
                            timestamp,
                            movement.reference_id,
                            movement.source_event_id,
                            metadata_json,
                        )
                    )
                return tuple(events)

    def get_balance(self, item_id: str, location_id: str) -> InventoryBalance:
        self._validate_text(item_id, "item_id")
        self._validate_text(location_id, "location_id")
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT COALESCE(SUM(quantity_delta), 0) AS on_hand,
                       COUNT(*) AS event_count,
                       MAX(occurred_at) AS last_event_at
                FROM inventory_events WHERE item_id = ? AND location_id = ?
                """,
                (item_id, location_id),
            ).fetchone()
            return InventoryBalance(
                item_id=item_id,
                location_id=location_id,
                on_hand=int(row["on_hand"]),
                event_count=int(row["event_count"]),
                last_event_at=(
                    datetime.fromisoformat(str(row["last_event_at"]))
                    if row["last_event_at"] is not None
                    else None
                ),
            )

    def list_events(
        self,
        item_id: str,
        location_id: str,
        *,
        after_sequence: int = 0,
    ) -> tuple[InventoryEvent, ...]:
        self._validate_text(item_id, "item_id")
        self._validate_text(location_id, "location_id")
        if (
            isinstance(after_sequence, bool)
            or not isinstance(after_sequence, int)
            or after_sequence < 0
        ):
            raise ValueError("after_sequence must be a non-negative integer")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT * FROM inventory_events
                WHERE item_id = ? AND location_id = ? AND sequence > ?
                ORDER BY sequence ASC
                """,
                (item_id, location_id, after_sequence),
            ).fetchall()
            return tuple(self._row_to_event(row) for row in rows)

    def get_event_by_source_id(self, source_event_id: str) -> InventoryEvent | None:
        self._validate_text(source_event_id, "source_event_id")
        with self._lock:
            self._ensure_open()
            row = self._find_source_event_locked(source_event_id)
            return self._row_to_event(row) if row is not None else None

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._connection.close()
                self._closed = True

    def __enter__(self) -> InventoryLedger:
        self._ensure_open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def _post(
        self,
        item_id: str,
        location_id: str,
        quantity_delta: int,
        movement_type: MovementType,
        *,
        actor: str,
        occurred_at: datetime | None,
        reference_id: str | None,
        source_event_id: str | None,
        metadata: Mapping[str, object] | None,
    ) -> InventoryEvent:
        self._validate_text(item_id, "item_id")
        self._validate_text(location_id, "location_id")
        self._validate_text(actor, "actor")
        if source_event_id is not None:
            self._validate_text(source_event_id, "source_event_id")
        if reference_id is not None:
            self._validate_text(reference_id, "reference_id")
        timestamp = occurred_at or datetime.now(UTC)
        metadata_json = self._encode_metadata(metadata)
        with self._lock:
            self._ensure_open()
            with self._write_transaction():
                existing = self._find_source_event_locked(source_event_id)
                if existing is not None:
                    event = self._row_to_event(existing)
                    if (
                        event.item_id != item_id
                        or event.location_id != location_id
                        or event.quantity_delta != quantity_delta
                        or event.movement_type is not movement_type
                        or event.actor != actor
                        or event.reference_id != reference_id
                        or (
                            occurred_at is not None
                            and event.occurred_at != timestamp.astimezone(UTC)
                        )
                        or dict(event.metadata) != json.loads(metadata_json)
                    ):
                        raise InventoryLedgerError(
                            "source_event_id was already used for a different movement"
                        )
                    return event
                return self._append_locked(
                    item_id,
                    location_id,
                    quantity_delta,
                    movement_type,
                    actor,
                    timestamp,
                    reference_id,
                    source_event_id,
                    metadata_json,
                )

    def _append_locked(
        self,
        item_id: str,
        location_id: str,
        quantity_delta: int,
        movement_type: MovementType,
        actor: str,
        occurred_at: datetime,
        reference_id: str | None,
        source_event_id: str | None,
        metadata_json: str,
    ) -> InventoryEvent:
        if occurred_at.tzinfo is None or occurred_at.utcoffset() is None:
            raise ValueError("occurred_at must be timezone-aware")
        timestamp = occurred_at.astimezone(UTC)
        current = self._balance_locked(item_id, location_id)
        if current + quantity_delta < 0:
            raise InsufficientStockError(
                f"movement would make {item_id!r} at {location_id!r} negative: "
                f"{current} + ({quantity_delta})"
            )
        row = self._connection.execute(
            """SELECT COALESCE(MAX(sequence), 0) + 1 AS next_sequence
               FROM inventory_events WHERE item_id = ? AND location_id = ?""",
            (item_id, location_id),
        ).fetchone()
        sequence = int(row["next_sequence"])
        event = InventoryEvent(
            event_id=str(uuid4()),
            item_id=item_id,
            location_id=location_id,
            sequence=sequence,
            movement_type=movement_type,
            quantity_delta=quantity_delta,
            occurred_at=timestamp,
            actor=actor,
            reference_id=reference_id,
            source_event_id=source_event_id,
            metadata=json.loads(metadata_json),
        )
        self._connection.execute(
            """INSERT INTO inventory_events (
                event_id, item_id, location_id, sequence, movement_type,
                quantity_delta, occurred_at, actor, reference_id,
                source_event_id, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                event.event_id,
                event.item_id,
                event.location_id,
                event.sequence,
                event.movement_type.value,
                event.quantity_delta,
                event.occurred_at.isoformat(),
                event.actor,
                event.reference_id,
                event.source_event_id,
                metadata_json,
            ),
        )
        return event

    def _balance_locked(self, item_id: str, location_id: str) -> int:
        row = self._connection.execute(
            """SELECT COALESCE(SUM(quantity_delta), 0) AS on_hand
               FROM inventory_events WHERE item_id = ? AND location_id = ?""",
            (item_id, location_id),
        ).fetchone()
        return int(row["on_hand"])

    def _find_source_event_locked(
        self, source_event_id: str | None
    ) -> sqlite3.Row | None:
        if source_event_id is None:
            return None
        row = self._connection.execute(
            "SELECT * FROM inventory_events WHERE source_event_id = ?",
            (source_event_id,),
        ).fetchone()
        return cast(sqlite3.Row | None, row)

    @contextmanager
    def _write_transaction(self) -> Iterator[None]:
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._connection.rollback()
            raise
        else:
            self._connection.commit()

    @staticmethod
    def _validate_text(value: str, field: str) -> None:
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            raise ValueError(f"{field} must be a non-empty trimmed string")

    @staticmethod
    def _validate_quantity(quantity: int) -> None:
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
            raise ValueError("quantity must be a positive integer")

    @staticmethod
    def _encode_metadata(metadata: Mapping[str, object] | None) -> str:
        value = thaw_mapping(metadata or {})
        if any(not isinstance(key, str) for key in value):
            raise ValueError("metadata keys must be strings")
        try:
            return json.dumps(
                value,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "metadata must contain JSON-compatible finite values"
            ) from exc

    @staticmethod
    def _row_to_event(row: sqlite3.Row) -> InventoryEvent:
        return InventoryEvent(
            event_id=str(row["event_id"]),
            item_id=str(row["item_id"]),
            location_id=str(row["location_id"]),
            sequence=int(row["sequence"]),
            movement_type=MovementType(str(row["movement_type"])),
            quantity_delta=int(row["quantity_delta"]),
            occurred_at=datetime.fromisoformat(str(row["occurred_at"])),
            actor=str(row["actor"]),
            reference_id=(
                str(row["reference_id"]) if row["reference_id"] is not None else None
            ),
            source_event_id=(
                str(row["source_event_id"])
                if row["source_event_id"] is not None
                else None
            ),
            metadata=json.loads(str(row["metadata_json"])),
        )

    def _ensure_open(self) -> None:
        if self._closed:
            raise InventoryLedgerError("inventory ledger is closed")
