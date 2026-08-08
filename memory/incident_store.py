"""Transactional store operations for `dejaview.incidents` (FR-1, FR-4).

State transitions are validated against `memory/state_transitions.py` BEFORE any SQL runs;
the table's CHECK constraint is defense-in-depth, not the primary guard. Every write goes
through `memory/retry.py::run_in_txn` (NFR-5).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import tuple_row
from psycopg.types.json import Jsonb

from memory.logging_config import get_logger
from memory.models import Incident
from memory.retry import run_in_txn, run_read
from memory.state_transitions import ALL_STATES, is_noop_transition, validate_transition

logger = get_logger(__name__)

VALID_SEVERITIES = frozenset({"sev1", "sev2", "sev3", "sev4"})

_SELECT_COLUMNS = (
    "id, service, severity, title, description, state, metadata, created_at, updated_at"
)

_LIST_FILTERED_SQL = f"""
SELECT {_SELECT_COLUMNS} FROM dejaview.incidents
WHERE state = %(state)s ORDER BY created_at DESC LIMIT %(limit)s
"""

_LIST_UNFILTERED_SQL = f"""
SELECT {_SELECT_COLUMNS} FROM dejaview.incidents
ORDER BY created_at DESC LIMIT %(limit)s
"""


class ValidationError(ValueError):
    """Raised when incident input fails app-layer validation before hitting SQL."""


class IncidentNotFoundError(ValidationError):
    """Raised when a referenced incident id doesn't exist — a distinct case from a bad
    input shape (M7, docs/COCKROACHDB_REVIEW.md robustness review). Subclasses
    `ValidationError` so existing `except ValidationError` call sites keep working, but lets
    `api/router.py` map THIS specific case to 404 while other `ValidationError`s (bad
    severity, empty title, non-positive limit, ...) correctly map to 422 instead of both
    collapsing onto the same "not found" response.
    """


def _row_to_incident(row: tuple[Any, ...]) -> Incident:
    (id_, service, severity, title, description, state, metadata, created_at, updated_at) = row
    return Incident(
        id=id_,
        service=service,
        severity=severity,
        title=title,
        description=description,
        state=state,
        metadata=metadata or {},
        created_at=created_at,
        updated_at=updated_at,
    )


def _validate_new_incident(service: str, severity: str, title: str, description: str) -> None:
    if not service or not service.strip():
        raise ValidationError("service must be a non-empty string")
    if severity not in VALID_SEVERITIES:
        raise ValidationError(
            f"severity must be one of {sorted(VALID_SEVERITIES)}, got {severity!r}"
        )
    if not title or not title.strip():
        raise ValidationError("title must be a non-empty string")
    if not description or not description.strip():
        raise ValidationError("description must be a non-empty string")


def create_incident(
    conn: psycopg.Connection,
    *,
    service: str,
    severity: str,
    title: str,
    description: str,
    metadata: dict[str, Any] | None = None,
) -> Incident:
    """Insert a new incident row in state `open` (FR-1).

    Args:
        conn: An open psycopg connection.
        service: The affected service name.
        severity: One of `sev1`..`sev4`.
        title: Short incident title.
        description: Free-text incident description (never logged at INFO — NFR-4).
        metadata: Optional structured metadata (defaults to `{}`).

    Returns:
        The newly created `Incident`.

    Raises:
        ValidationError: input fails app-layer validation.
    """
    _validate_new_incident(service, severity, title, description)

    def _txn(cur: psycopg.Cursor) -> Incident:
        cur.execute(
            f"""
            INSERT INTO dejaview.incidents (service, severity, title, description, metadata)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING {_SELECT_COLUMNS}
            """,
            (service, severity, title, description, Jsonb(metadata or {})),
        )
        return _row_to_incident(cur.fetchone())

    incident = run_in_txn(conn, _txn)
    logger.info(
        "incident_created", incident_id=str(incident.id), service=service, severity=severity
    )
    return incident


def get_incident(conn: psycopg.Connection, incident_id: UUID) -> Incident | None:
    """Fetch one incident by id, or None if it doesn't exist. Read-only, no txn needed."""

    def _read(cur: psycopg.Cursor) -> tuple[Any, ...] | None:
        cur.execute(
            f"SELECT {_SELECT_COLUMNS} FROM dejaview.incidents WHERE id = %s",
            (incident_id,),
        )
        return cur.fetchone()

    row = run_read(conn, _read, row_factory=tuple_row)
    return _row_to_incident(row) if row else None


def list_incidents(
    conn: psycopg.Connection,
    *,
    state: str | None = None,
    limit: int = 50,
) -> Sequence[Incident]:
    """List incidents, most-recently-created first (FR-8), optionally filtered by state."""
    if limit <= 0:
        raise ValidationError("limit must be positive")

    def _read(cur: psycopg.Cursor) -> list[tuple[Any, ...]]:
        if state is not None:
            cur.execute(_LIST_FILTERED_SQL, {"state": state, "limit": limit})
        else:
            cur.execute(_LIST_UNFILTERED_SQL, {"limit": limit})
        return cur.fetchall()

    rows = run_read(conn, _read, row_factory=tuple_row)
    return [_row_to_incident(row) for row in rows]


def explain_list_incidents(
    conn: psycopg.Connection,
    *,
    state: str | None = None,
    limit: int = 50,
) -> str:
    """Run `EXPLAIN` on the exact `list_incidents` query and return the plan as one string.

    Runs the identical SQL text `list_incidents` executes (just `state=None` vs. filtered),
    the same pattern `memory/vector_store.py::explain_recall` uses, so
    `tests/integration/test_incident_store.py` can assert the unfiltered path uses
    `incidents_created_idx` instead of a full scan (docs/COCKROACHDB_REVIEW.md §1).
    """
    if limit <= 0:
        raise ValidationError("limit must be positive")

    def _read(cur: psycopg.Cursor) -> list[tuple[Any, ...]]:
        if state is not None:
            cur.execute(f"EXPLAIN {_LIST_FILTERED_SQL}", {"state": state, "limit": limit})
        else:
            cur.execute(f"EXPLAIN {_LIST_UNFILTERED_SQL}", {"limit": limit})
        return cur.fetchall()

    rows = run_read(conn, _read, row_factory=tuple_row)
    return "\n".join(str(row[0]) for row in rows)


def update_incident_state(
    conn: psycopg.Connection,
    incident_id: UUID,
    target_state: str,
    *,
    max_retries: int | None = None,
) -> tuple[Incident, bool]:
    """Validate and apply an incident state transition (FR-4).

    A self-transition (`target_state == current state`) is an idempotent no-op: the row is
    not written and `changed` is False, so replaying a checkpointed `mark_state` step never
    errors or double-writes (PLAN.md §3.3/§4.3).

    Args:
        conn: An open psycopg connection.
        incident_id: The incident to transition.
        target_state: The proposed new state.
        max_retries: Optional override for the 40001 retry budget.

    Returns:
        `(incident, changed)` — the incident row after the (possibly no-op) transition, and
        whether a write actually occurred.

    Raises:
        IncidentNotFoundError: `incident_id` doesn't exist.
        UnknownStateError / InvalidTransitionError: see `memory.state_transitions`.
    """

    kwargs = {} if max_retries is None else {"max_retries": max_retries}
    incident, changed = run_in_txn(
        conn, lambda cur: update_incident_state_cur(cur, incident_id, target_state), **kwargs
    )
    if changed:
        logger.info(
            "incident_state_changed",
            incident_id=str(incident_id),
            new_state=incident.state,
        )
    return incident, changed


def update_incident_state_cur(
    cur: psycopg.Cursor, incident_id: UUID, target_state: str
) -> tuple[Incident, bool]:
    """Cursor-level transition, no commit — composable inside a caller-managed transaction.

    Used directly by `agent/persist.py::persist_step` so a `mark_state` write commits
    atomically together with its `agent_run_steps` checkpoint and any event write (PLAN.md
    §4.1). Standalone callers should use `update_incident_state` instead, which owns its own
    transaction via `run_in_txn`.

    Raises:
        IncidentNotFoundError: `incident_id` doesn't exist.
        UnknownStateError / InvalidTransitionError: see `memory.state_transitions`.
    """
    cur.execute(
        f"SELECT {_SELECT_COLUMNS} FROM dejaview.incidents WHERE id = %s FOR UPDATE",
        (incident_id,),
    )
    row = cur.fetchone()
    if row is None:
        raise IncidentNotFoundError(f"incident {incident_id} does not exist")
    current = _row_to_incident(row)
    validate_transition(current.state, target_state)
    if is_noop_transition(current.state, target_state):
        return current, False
    cur.execute(
        f"""
        UPDATE dejaview.incidents SET state = %s, updated_at = now()
        WHERE id = %s
        RETURNING {_SELECT_COLUMNS}
        """,
        (target_state, incident_id),
    )
    return _row_to_incident(cur.fetchone()), True


__all__ = [
    "ALL_STATES",
    "IncidentNotFoundError",
    "ValidationError",
    "create_incident",
    "explain_list_incidents",
    "get_incident",
    "list_incidents",
    "update_incident_state",
    "update_incident_state_cur",
]
