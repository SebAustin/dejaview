"""Unit tests for `memory.state_transitions` (FR-4) — pure logic, no DB."""

from __future__ import annotations

import pytest

from memory.state_transitions import (
    ALL_STATES,
    ALLOWED_TRANSITIONS,
    AWAITING_HUMAN,
    DIAGNOSING,
    FAILED,
    MITIGATED,
    OPEN,
    RESOLVED,
    STALE,
    InvalidTransitionError,
    UnknownStateError,
    is_noop_transition,
    validate_transition,
)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (OPEN, DIAGNOSING),
        (DIAGNOSING, AWAITING_HUMAN),
        (DIAGNOSING, MITIGATED),
        (AWAITING_HUMAN, RESOLVED),
        (AWAITING_HUMAN, MITIGATED),
        (MITIGATED, RESOLVED),
        (OPEN, FAILED),
        (DIAGNOSING, STALE),
    ],
)
def test_validate_transition_allows_documented_edges(current: str, target: str) -> None:
    validate_transition(current, target)  # must not raise


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (OPEN, RESOLVED),  # can't skip diagnosing
        (OPEN, AWAITING_HUMAN),
        (OPEN, MITIGATED),
        (RESOLVED, OPEN),  # resolved is terminal
        (FAILED, DIAGNOSING),  # failed is terminal
        (STALE, OPEN),  # stale is terminal
        (MITIGATED, DIAGNOSING),  # no going backwards
    ],
)
def test_validate_transition_rejects_undocumented_edges(current: str, target: str) -> None:
    with pytest.raises(InvalidTransitionError) as exc_info:
        validate_transition(current, target)
    assert exc_info.value.current == current
    assert exc_info.value.target == target


@pytest.mark.parametrize("state", sorted(ALL_STATES))
def test_self_transition_is_always_a_noop_even_from_terminal_states(state: str) -> None:
    assert is_noop_transition(state, state)
    validate_transition(state, state)  # must not raise, even for terminal states


def test_validate_transition_rejects_unknown_current_state() -> None:
    with pytest.raises(UnknownStateError):
        validate_transition("not_a_real_state", OPEN)


def test_validate_transition_rejects_unknown_target_state() -> None:
    with pytest.raises(UnknownStateError):
        validate_transition(OPEN, "not_a_real_state")


def test_terminal_states_have_no_outbound_transitions() -> None:
    for state in (RESOLVED, FAILED, STALE):
        assert ALLOWED_TRANSITIONS[state] == frozenset()


def test_every_state_is_covered_by_the_transition_map() -> None:
    assert set(ALLOWED_TRANSITIONS) == ALL_STATES
