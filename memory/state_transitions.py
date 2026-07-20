"""Incident state-transition rules (FR-4, PLAN.md §3.3).

Pure logic, no SQL/IO — validated before any write reaches the database so an invalid
transition never gets close to SQL. A transition whose target equals the current state is
treated as an idempotent no-op rather than an error, which is what makes agent checkpoint
replay of `mark_state` safe (PLAN.md §4.3).
"""

from __future__ import annotations

OPEN = "open"
DIAGNOSING = "diagnosing"
AWAITING_HUMAN = "awaiting_human"
MITIGATED = "mitigated"
RESOLVED = "resolved"
FAILED = "failed"
STALE = "stale"

ALL_STATES = frozenset({OPEN, DIAGNOSING, AWAITING_HUMAN, MITIGATED, RESOLVED, FAILED, STALE})

# Terminal states: no outbound transition is ever valid (not even to failed/stale).
TERMINAL_STATES = frozenset({RESOLVED, FAILED, STALE})

# Explicit allowed-transition map (PLAN.md §3.3):
#   open -> diagnosing -> {awaiting_human, mitigated} -> resolved, plus ->failed/->stale
#   from any non-terminal state.
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    OPEN: frozenset({DIAGNOSING, FAILED, STALE}),
    DIAGNOSING: frozenset({AWAITING_HUMAN, MITIGATED, FAILED, STALE}),
    AWAITING_HUMAN: frozenset({MITIGATED, RESOLVED, FAILED, STALE}),
    MITIGATED: frozenset({RESOLVED, FAILED, STALE}),
    RESOLVED: frozenset(),
    FAILED: frozenset(),
    STALE: frozenset(),
}


class UnknownStateError(ValueError):
    """Raised when `current` or `target` is not one of the known incident states."""


class InvalidTransitionError(ValueError):
    """Raised when `target` is not reachable from `current` per `ALLOWED_TRANSITIONS`."""

    def __init__(self, current: str, target: str) -> None:
        super().__init__(f"cannot transition incident state from {current!r} to {target!r}")
        self.current = current
        self.target = target


def is_noop_transition(current: str, target: str) -> bool:
    """True when `target` equals `current` — always allowed, never a write-worthy change."""
    return current == target


def validate_transition(current: str, target: str) -> None:
    """Raise if `current` -> `target` is not an allowed incident state transition.

    A self-transition (`target == current`) is always valid (idempotent no-op) and never
    raises, even from a terminal state — this is what makes replaying a checkpointed
    `mark_state` step safe.

    Args:
        current: The incident's current `state` column value.
        target: The proposed new state.

    Raises:
        UnknownStateError: `current` or `target` isn't a recognized state.
        InvalidTransitionError: the transition isn't in `ALLOWED_TRANSITIONS` and isn't a
            self-transition.
    """
    if current not in ALL_STATES:
        raise UnknownStateError(f"unknown current state: {current!r}")
    if target not in ALL_STATES:
        raise UnknownStateError(f"unknown target state: {target!r}")
    if is_noop_transition(current, target):
        return
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidTransitionError(current, target)
