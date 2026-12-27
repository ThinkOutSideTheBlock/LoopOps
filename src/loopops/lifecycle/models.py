"""Core immutable models for reusable-package lifecycle tracking."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from loopops._immutable import freeze_mapping


class PackageState(StrEnum):
    """Operational state of one reusable package."""

    AVAILABLE = "available"
    IN_USE = "in_use"
    RETURNED = "returned"
    INSPECTION = "inspection"
    CLEANING = "cleaning"
    REPAIR = "repair"
    RETIRED = "retired"
    LOST = "lost"


@dataclass(frozen=True, slots=True)
class LifecycleEvent:
    """One immutable, append-only state transition in a package's history."""

    event_id: str
    package_id: str
    sequence: int
    event_type: str
    from_state: PackageState | None
    to_state: PackageState
    occurred_at: datetime
    actor: str
    metadata: Mapping[str, object]

    def __post_init__(self) -> None:
        for field_name, value in (
            ("event_id", self.event_id),
            ("package_id", self.package_id),
            ("event_type", self.event_type),
            ("actor", self.actor),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string")
            if value != value.strip():
                raise ValueError(
                    f"{field_name} must not contain surrounding whitespace"
                )

        if self.sequence < 1:
            raise ValueError("sequence must be positive")
        if (self.sequence == 1) != (self.from_state is None):
            raise ValueError("only the registration event may omit from_state")
        if self.sequence == 1 and self.to_state is not PackageState.AVAILABLE:
            raise ValueError("a registered package must start as available")
        if self.occurred_at.tzinfo is None or self.occurred_at.utcoffset() is None:
            raise ValueError("occurred_at must be timezone-aware")
        if not isinstance(self.metadata, Mapping):
            raise TypeError("metadata must be a mapping")
        if any(not isinstance(key, str) for key in self.metadata):
            raise ValueError("metadata keys must be strings")

        object.__setattr__(
            self,
            "occurred_at",
            self.occurred_at.astimezone(UTC),
        )
        object.__setattr__(self, "metadata", freeze_mapping(self.metadata))


@dataclass(frozen=True, slots=True)
class PackageSnapshot:
    """Current state reconstructed from the latest ledger event."""

    package_id: str
    state: PackageState
    event_count: int
    last_event: LifecycleEvent
