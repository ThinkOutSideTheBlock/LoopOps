from __future__ import annotations

import pytest

from loopops.lifecycle import (
    InvalidTransitionError,
    LifecycleAction,
    PackageState,
    allowed_actions,
    resolve_transition,
)


def test_happy_path_transitions_cover_return_repair_and_reuse() -> None:
    state = PackageState.AVAILABLE
    steps = (
        (LifecycleAction.CHECK_OUT, PackageState.IN_USE),
        (LifecycleAction.RETURN, PackageState.RETURNED),
        (LifecycleAction.START_INSPECTION, PackageState.INSPECTION),
        (LifecycleAction.SEND_TO_REPAIR, PackageState.REPAIR),
        (LifecycleAction.SEND_TO_CLEANING, PackageState.CLEANING),
        (LifecycleAction.COMPLETE_CLEANING, PackageState.AVAILABLE),
    )

    for action, expected_state in steps:
        state = resolve_transition(state, action)
        assert state is expected_state


def test_clean_return_can_skip_repair_but_not_inspection() -> None:
    assert (
        resolve_transition(
            PackageState.INSPECTION,
            LifecycleAction.SEND_TO_CLEANING,
        )
        is PackageState.CLEANING
    )

    with pytest.raises(InvalidTransitionError):
        resolve_transition(PackageState.RETURNED, LifecycleAction.CHECK_OUT)


def test_lost_and_retired_are_terminal() -> None:
    for state in (PackageState.LOST, PackageState.RETIRED):
        assert allowed_actions(state) == ()
        with pytest.raises(InvalidTransitionError):
            resolve_transition(state, LifecycleAction.CHECK_OUT)


def test_unavailable_action_is_rejected_with_context() -> None:
    with pytest.raises(
        InvalidTransitionError, match="not allowed from state 'available'"
    ):
        resolve_transition(PackageState.AVAILABLE, LifecycleAction.RETURN)


def test_available_state_can_be_retired_without_checkout() -> None:
    assert (
        resolve_transition(
            PackageState.AVAILABLE,
            LifecycleAction.RETIRE,
        )
        is PackageState.RETIRED
    )
