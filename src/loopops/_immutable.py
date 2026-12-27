"""Recursive immutability helpers for JSON-compatible event metadata."""

from __future__ import annotations

import math
from collections.abc import Mapping
from types import MappingProxyType
from typing import cast


def freeze_json(value: object) -> object:
    """Return a recursively immutable copy of a JSON-compatible value."""
    if isinstance(value, Mapping):
        frozen: dict[str, object] = {}
        for key, nested in value.items():
            if not isinstance(key, str):
                raise TypeError("metadata object keys must be strings")
            frozen[key] = freeze_json(nested)
        return MappingProxyType(frozen)
    if isinstance(value, (list, tuple)):
        return tuple(freeze_json(item) for item in value)
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("metadata floats must be finite")
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError("metadata values must be JSON-compatible")


def freeze_mapping(value: Mapping[str, object]) -> Mapping[str, object]:
    """Freeze a mapping and all nested mappings/sequences."""
    frozen = freeze_json(value)
    if not isinstance(frozen, Mapping):
        raise TypeError("metadata must be a mapping")
    return cast(Mapping[str, object], frozen)


def thaw_mapping(value: Mapping[str, object]) -> dict[str, object]:
    """Return a recursively mutable JSON-compatible copy of a mapping."""
    return {key: thaw_json(nested) for key, nested in value.items()}


def thaw_json(value: object) -> object:
    """Convert frozen mappings/tuples back to JSON-serializable dicts/lists."""
    if isinstance(value, Mapping):
        return {key: thaw_json(nested) for key, nested in value.items()}
    if isinstance(value, (list, tuple)):
        return [thaw_json(item) for item in value]
    return value
