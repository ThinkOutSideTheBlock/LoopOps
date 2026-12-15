"""Explicit and auditable package lifecycle transitions."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

from loopops.lifecycle.models import PackageState


class LifecycleAction(StrEnum):
    """Business action requested for a package."""

    CHECK_OUT = "checked_out"
    RETURN = "returned"
    START_INSPECTION = "inspection_started"
    SEND_TO_REPAIR = "sent_to_repair"
    SEND_TO_CLEANING = "sent_to_cleaning"
    COMPLETE_CLEANING = "cleaning_completed"
    RETIRE = "retired"
    REPORT_LOST = "reported_lost"


class InvalidTransitionError(ValueError):
    """Raised when an action is invalid for the package's current state."""


_TRANSITIONS: Mapping[tuple[PackageState, LifecycleAction], PackageState] = (
    MappingProxyType(
        {
            (PackageState.AVAILABLE, LifecycleAction.CHECK_OUT): PackageState.IN_USE,
            (PackageState.AVAILABLE, LifecycleAction.RETIRE): PackageState.RETIRED,
            (PackageState.IN_USE, LifecycleAction.RETURN): PackageState.RETURNED,
            (PackageState.IN_USE, LifecycleAction.REPORT_LOST): PackageState.LOST,
            (
                PackageState.RETURNED,
                LifecycleAction.START_INSPECTION,
            ): PackageState.INSPECTION,
            (
                PackageState.INSPECTION,
                LifecycleAction.SEND_TO_REPAIR,
            ): PackageState.REPAIR,
            (
                PackageState.INSPECTION,
                LifecycleAction.SEND_TO_CLEANING,
            ): PackageState.CLEANING,
            (PackageState.INSPECTION, LifecycleAction.RETIRE): PackageState.RETIRED,
            (
                PackageState.REPAIR,
                LifecycleAction.SEND_TO_CLEANING,
            ): PackageState.CLEANING,
            (PackageState.REPAIR, LifecycleAction.RETIRE): PackageState.RETIRED,
            (
                PackageState.CLEANING,
                LifecycleAction.COMPLETE_CLEANING,
            ): PackageState.AVAILABLE,
            (PackageState.CLEANING, LifecycleAction.RETIRE): PackageState.RETIRED,
        }
    )
)


def resolve_transition(
    current_state: PackageState,
    action: LifecycleAction,
) -> PackageState:
    """Return the next state or reject an action that is not allowed."""
    try:
        return _TRANSITIONS[(current_state, action)]
    except KeyError as exc:
        raise InvalidTransitionError(
            f"action {action.value!r} is not allowed from state {current_state.value!r}"
        ) from exc


def allowed_actions(current_state: PackageState) -> tuple[LifecycleAction, ...]:
    """Return the allowed actions from a state in stable declaration order."""
    return tuple(action for state, action in _TRANSITIONS if state is current_state)
