"""SQLite-backed append-only lifecycle event ledger."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from types import TracebackType
from uuid import uuid4

from loopops._immutable import thaw_mapping
from loopops.lifecycle.models import LifecycleEvent, PackageSnapshot, PackageState
from loopops.lifecycle.state_machine import LifecycleAction, resolve_transition


class LedgerError(RuntimeError):
    """Base error for lifecycle ledger operations."""


class PackageNotFoundError(LedgerError):
    """Raised when an operation references an unregistered package."""


class PackageAlreadyRegisteredError(LedgerError):
    """Raised when a package identifier is registered more than once."""


class LifecycleLedger:
    """Persist lifecycle events in SQLite without mutable state records.

    Package state is reconstructed from the latest event. Database triggers
    reject UPDATE and DELETE statements against the event table.
    """

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._path = str(path)
        if self._path != ":memory:":
            database_path = Path(self._path).expanduser()
            database_path.parent.mkdir(parents=True, exist_ok=True)
            self._path = str(database_path)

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
            raise LedgerError(
                "lifecycle schema version "
                f"{schema_version} is newer than supported version 1"
            )
        self._connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS lifecycle_events (
                event_id TEXT PRIMARY KEY,
                package_id TEXT NOT NULL,
                sequence INTEGER NOT NULL CHECK (sequence >= 1),
                event_type TEXT NOT NULL,
                from_state TEXT,
                to_state TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                actor TEXT NOT NULL,
                metadata_json TEXT NOT NULL,
                UNIQUE (package_id, sequence)
            );

            CREATE INDEX IF NOT EXISTS idx_lifecycle_events_package_sequence
            ON lifecycle_events(package_id, sequence);

            CREATE TRIGGER IF NOT EXISTS lifecycle_events_no_update
            BEFORE UPDATE ON lifecycle_events
            BEGIN
                SELECT RAISE(ABORT, 'lifecycle event ledger is append-only');
            END;

            CREATE TRIGGER IF NOT EXISTS lifecycle_events_no_delete
            BEFORE DELETE ON lifecycle_events
            BEGIN
                SELECT RAISE(ABORT, 'lifecycle event ledger is append-only');
            END;
            """
        )
        if schema_version == 0:
            self._connection.execute("PRAGMA user_version = 1")

    def register_package(
        self,
        package_id: str,
        *,
        actor: str,
        metadata: Mapping[str, object] | None = None,
        occurred_at: datetime | None = None,
    ) -> LifecycleEvent:
        """Register a package and append its initial AVAILABLE event."""
        return self._append(
            package_id=package_id,
            actor=actor,
            metadata=metadata,
            occurred_at=occurred_at,
            action=None,
        )

    def transition(
        self,
        package_id: str,
        action: LifecycleAction,
        *,
        actor: str,
        metadata: Mapping[str, object] | None = None,
        occurred_at: datetime | None = None,
    ) -> LifecycleEvent:
        """Apply one allowed action and append the resulting event atomically."""
        return self._append(
            package_id=package_id,
            actor=actor,
            metadata=metadata,
            occurred_at=occurred_at,
            action=action,
        )

    def get_snapshot(self, package_id: str) -> PackageSnapshot:
        """Return the package state reconstructed from its latest event."""
        self._validate_package_id(package_id)
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT * FROM lifecycle_events
                WHERE package_id = ?
                ORDER BY sequence DESC
                LIMIT 1
                """,
                (package_id,),
            ).fetchone()
            if row is None:
                raise PackageNotFoundError(f"package {package_id!r} is not registered")
            event = self._row_to_event(row)
            return PackageSnapshot(
                package_id=package_id,
                state=event.to_state,
                event_count=event.sequence,
                last_event=event,
            )

    def get_state(self, package_id: str) -> PackageState:
        """Return the current state reconstructed from the event ledger."""
        return self.get_snapshot(package_id).state

    def list_events(
        self,
        package_id: str,
        *,
        after_sequence: int = 0,
    ) -> tuple[LifecycleEvent, ...]:
        """Return events in sequence order, optionally after a sequence number."""
        self._validate_package_id(package_id)
        if after_sequence < 0:
            raise ValueError("after_sequence must not be negative")

        with self._lock:
            self._ensure_open()
            exists = self._connection.execute(
                "SELECT 1 FROM lifecycle_events WHERE package_id = ? LIMIT 1",
                (package_id,),
            ).fetchone()
            if exists is None:
                raise PackageNotFoundError(f"package {package_id!r} is not registered")
            rows = self._connection.execute(
                """
                SELECT * FROM lifecycle_events
                WHERE package_id = ? AND sequence > ?
                ORDER BY sequence ASC
                """,
                (package_id, after_sequence),
            ).fetchall()
            return tuple(self._row_to_event(row) for row in rows)

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            if not self._closed:
                self._connection.close()
                self._closed = True

    def __enter__(self) -> LifecycleLedger:
        self._ensure_open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del exc_type, exc_value, traceback
        self.close()

    def _append(
        self,
        *,
        package_id: str,
        actor: str,
        metadata: Mapping[str, object] | None,
        occurred_at: datetime | None,
        action: LifecycleAction | None,
    ) -> LifecycleEvent:
        self._validate_package_id(package_id)
        self._validate_text(actor, "actor")
        metadata_json = self._encode_metadata(metadata)
        timestamp = occurred_at if occurred_at is not None else datetime.now(UTC)
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError("occurred_at must be timezone-aware")
        timestamp = timestamp.astimezone(UTC)

        with self._lock:
            self._ensure_open()
            with self._write_transaction():
                row = self._connection.execute(
                    """
                    SELECT sequence, to_state, occurred_at FROM lifecycle_events
                    WHERE package_id = ?
                    ORDER BY sequence DESC
                    LIMIT 1
                    """,
                    (package_id,),
                ).fetchone()

                if action is None:
                    if row is not None:
                        raise PackageAlreadyRegisteredError(
                            f"package {package_id!r} is already registered"
                        )
                    sequence = 1
                    from_state = None
                    to_state = PackageState.AVAILABLE
                    event_type = "package_registered"
                else:
                    if row is None:
                        raise PackageNotFoundError(
                            f"package {package_id!r} is not registered"
                        )
                    previous_timestamp = datetime.fromisoformat(
                        str(row["occurred_at"])
                    )
                    if timestamp < previous_timestamp:
                        raise ValueError(
                            "occurred_at must not be earlier than the previous "
                            "event for this package"
                        )
                    sequence = int(row["sequence"]) + 1
                    from_state = PackageState(str(row["to_state"]))
                    to_state = resolve_transition(from_state, action)
                    event_type = action.value

                event = LifecycleEvent(
                    event_id=str(uuid4()),
                    package_id=package_id,
                    sequence=sequence,
                    event_type=event_type,
                    from_state=from_state,
                    to_state=to_state,
                    occurred_at=timestamp,
                    actor=actor,
                    metadata=self._decode_metadata(metadata_json),
                )
                self._connection.execute(
                    """
                    INSERT INTO lifecycle_events (
                        event_id, package_id, sequence, event_type,
                        from_state, to_state, occurred_at, actor, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event.event_id,
                        event.package_id,
                        event.sequence,
                        event.event_type,
                        (
                            event.from_state.value
                            if event.from_state is not None
                            else None
                        ),
                        event.to_state.value,
                        event.occurred_at.isoformat(),
                        event.actor,
                        metadata_json,
                    ),
                )
                return event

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
    def _validate_package_id(package_id: str) -> None:
        LifecycleLedger._validate_text(package_id, "package_id")

    @staticmethod
    def _validate_text(value: str, field_name: str) -> None:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field_name} must be a non-empty string")
        if value != value.strip():
            raise ValueError(f"{field_name} must not contain surrounding whitespace")

    @staticmethod
    def _encode_metadata(metadata: Mapping[str, object] | None) -> str:
        payload = thaw_mapping(metadata or {})
        if any(not isinstance(key, str) for key in payload):
            raise ValueError("metadata keys must be strings")
        try:
            return json.dumps(
                payload,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "metadata must contain only JSON-compatible values"
            ) from exc

    @staticmethod
    def _decode_metadata(metadata_json: str) -> dict[str, object]:
        value = json.loads(metadata_json)
        if not isinstance(value, dict):
            raise LedgerError("stored event metadata is not a JSON object")
        return value

    @classmethod
    def _row_to_event(cls, row: sqlite3.Row) -> LifecycleEvent:
        from_state_value = row["from_state"]
        return LifecycleEvent(
            event_id=str(row["event_id"]),
            package_id=str(row["package_id"]),
            sequence=int(row["sequence"]),
            event_type=str(row["event_type"]),
            from_state=(
                PackageState(str(from_state_value))
                if from_state_value is not None
                else None
            ),
            to_state=PackageState(str(row["to_state"])),
            occurred_at=datetime.fromisoformat(str(row["occurred_at"])),
            actor=str(row["actor"]),
            metadata=cls._decode_metadata(str(row["metadata_json"])),
        )

    def _ensure_open(self) -> None:
        if self._closed:
            raise LedgerError("lifecycle ledger is closed")
