"""Immutable inventory movement and balance records."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from types import MappingProxyType


class MovementType(StrEnum):
    RECEIPT = "receipt"
    ISSUE = "issue"
    TRANSFER_IN = "transfer_in"
    TRANSFER_OUT = "transfer_out"
    ADJUSTMENT = "adjustment"


def _validate_movement_sign(movement_type: MovementType, quantity_delta: int) -> None:
    positive_types = {MovementType.RECEIPT, MovementType.TRANSFER_IN}
    negative_types = {MovementType.ISSUE, MovementType.TRANSFER_OUT}
    if movement_type in positive_types and quantity_delta < 0:
        raise ValueError(f"{movement_type.value} movements require a positive quantity")
    if movement_type in negative_types and quantity_delta > 0:
        raise ValueError(f"{movement_type.value} movements require a negative quantity")


@dataclass(frozen=True, slots=True)
class InventoryEvent:
    event_id: str
    item_id: str
    location_id: str
    sequence: int
    movement_type: MovementType
    quantity_delta: int
    occurred_at: datetime
    actor: str
    reference_id: str | None
    source_event_id: str | None
    metadata: Mapping[str, object]

    def __post_init__(self) -> None:
        for name, value in (
            ("event_id", self.event_id),
            ("item_id", self.item_id),
            ("location_id", self.location_id),
            ("actor", self.actor),
        ):
            if (
                not isinstance(value, str)
                or not value.strip()
                or value != value.strip()
            ):
                raise ValueError(f"{name} must be a non-empty trimmed string")
        if isinstance(self.sequence, bool) or not isinstance(self.sequence, int):
            raise ValueError("sequence must be a positive integer")
        if self.sequence < 1:
            raise ValueError("sequence must be a positive integer")
        if (
            isinstance(self.quantity_delta, bool)
            or not isinstance(self.quantity_delta, int)
            or self.quantity_delta == 0
        ):
            raise ValueError("quantity_delta must be a non-zero integer")
        if not isinstance(self.movement_type, MovementType):
            raise ValueError("movement_type must be a MovementType")
        _validate_movement_sign(self.movement_type, self.quantity_delta)
        if self.occurred_at.tzinfo is None or self.occurred_at.utcoffset() is None:
            raise ValueError("occurred_at must be timezone-aware")
        if not isinstance(self.metadata, Mapping):
            raise TypeError("metadata must be a mapping")
        if any(not isinstance(key, str) for key in self.metadata):
            raise ValueError("metadata keys must be strings")
        object.__setattr__(self, "occurred_at", self.occurred_at.astimezone(UTC))
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))


@dataclass(frozen=True, slots=True)
class InventoryMovement:
    item_id: str
    location_id: str
    quantity_delta: int
    movement_type: MovementType
    actor: str
    occurred_at: datetime | None = None
    reference_id: str | None = None
    source_event_id: str | None = None
    metadata: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if (
            isinstance(self.quantity_delta, bool)
            or not isinstance(self.quantity_delta, int)
            or self.quantity_delta == 0
        ):
            raise ValueError("quantity_delta must be a non-zero integer")
        if not isinstance(self.movement_type, MovementType):
            raise ValueError("movement_type must be a MovementType")
        _validate_movement_sign(self.movement_type, self.quantity_delta)
        if self.occurred_at is not None and (
            self.occurred_at.tzinfo is None or self.occurred_at.utcoffset() is None
        ):
            raise ValueError("occurred_at must be timezone-aware")
        for name, value in (
            ("item_id", self.item_id),
            ("location_id", self.location_id),
            ("actor", self.actor),
        ):
            if (
                not isinstance(value, str)
                or not value.strip()
                or value != value.strip()
            ):
                raise ValueError(f"{name} must be a non-empty trimmed string")
        for name, optional_value in (
            ("reference_id", self.reference_id),
            ("source_event_id", self.source_event_id),
        ):
            if optional_value is not None and (
                not isinstance(optional_value, str)
                or not optional_value.strip()
                or optional_value != optional_value.strip()
            ):
                raise ValueError(f"{name} must be None or a non-empty trimmed string")
        if not isinstance(self.metadata, Mapping):
            raise TypeError("metadata must be a mapping")
        if any(not isinstance(key, str) for key in self.metadata):
            raise ValueError("metadata keys must be strings")
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))


@dataclass(frozen=True, slots=True)
class InventoryBalance:
    item_id: str
    location_id: str
    on_hand: int
    event_count: int
    last_event_at: datetime | None
