"""Transactional store operations for `dejaview.resolutions` (FR-6, FR-12).

A resolution row records what fixed an incident (agent-proposed + human-confirmed, or
direct human entry). Turning a resolution into a recallable memory (embedding + insert into
`dejaview.memories`) is orchestrated one layer up (agent/api), which then links the memory
back via `memory_id` — kept as two steps here so the embedding call (Bedrock) never happens
inside a SQL transaction.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import tuple_row

from memory.logging_config import get_logger
from memory.models import Resolution
from memory.retry import run_in_txn, run_read

logger = get_logger(__name__)

VALID_RESOLVED_BY = frozenset({"agent", "human"})

_SELECT_COLUMNS = "id, incident_id, resolution_text, resolved_by, memory_id, created_at"


class ValidationError(ValueError):
    """Raised when resolution input fails app-layer validation before hitting SQL."""


def _row_to_resolution(row: tuple[Any, ...]) -> Resolution:
    (id_, incident_id, resolution_text, resolved_by, memory_id, created_at) = row
    return Resolution(
        id=id_,
        incident_id=incident_id,
        resolution_text=resolution_text,
        resolved_by=resolved_by,
        memory_id=memory_id,
        created_at=created_at,
    )


def create_resolution(
    conn: psycopg.Connection,
    *,
    incident_id: UUID,
    resolution_text: str,
    resolved_by: str,
    memory_id: UUID | None = None,
    max_retries: int | None = None,
) -> Resolution:
    """Insert a resolution row for an incident (FR-6/FR-12).

    Args:
        conn: An open psycopg connection.
        incident_id: The resolved incident.
        resolution_text: Free-text description of what fixed it.
        resolved_by: `agent` or `human`.
        memory_id: The `dejaview.memories` row embedded from this resolution, if already
            created; may be attached later via `link_memory`.
        max_retries: Optional override for the 40001 retry budget.

    Returns:
        The newly created `Resolution`.

    Raises:
        ValidationError: `resolved_by` is unknown or `resolution_text` is empty.
    """
    if resolved_by not in VALID_RESOLVED_BY:
        raise ValidationError(
            f"resolved_by must be one of {sorted(VALID_RESOLVED_BY)}, got {resolved_by!r}"
        )
    if not resolution_text or not resolution_text.strip():
        raise ValidationError("resolution_text must be a non-empty string")

    def _txn(cur: psycopg.Cursor) -> Resolution:
        cur.execute(
            f"""
            INSERT INTO dejaview.resolutions (incident_id, resolution_text, resolved_by, memory_id)
            VALUES (%s, %s, %s, %s)
            RETURNING {_SELECT_COLUMNS}
            """,
            (incident_id, resolution_text, resolved_by, memory_id),
        )
        return _row_to_resolution(cur.fetchone())

    kwargs = {} if max_retries is None else {"max_retries": max_retries}
    resolution = run_in_txn(conn, _txn, **kwargs)
    logger.info(
        "resolution_created", incident_id=str(incident_id), resolution_id=str(resolution.id)
    )
    return resolution


def link_memory(
    conn: psycopg.Connection,
    resolution_id: UUID,
    memory_id: UUID,
    *,
    max_retries: int | None = None,
) -> Resolution:
    """Attach a `memories` row id to an already-created resolution (FR-6, two-phase write).

    Separate from `create_resolution` so the embedding call (Bedrock, outside any SQL
    transaction) can happen between "resolution recorded" and "memory linked".
    """

    def _txn(cur: psycopg.Cursor) -> Resolution:
        cur.execute(
            f"""
            UPDATE dejaview.resolutions SET memory_id = %s
            WHERE id = %s
            RETURNING {_SELECT_COLUMNS}
            """,
            (memory_id, resolution_id),
        )
        row = cur.fetchone()
        if row is None:
            raise ValidationError(f"resolution {resolution_id} does not exist")
        return _row_to_resolution(row)

    kwargs = {} if max_retries is None else {"max_retries": max_retries}
    return run_in_txn(conn, _txn, **kwargs)


def get_resolutions_for_incident(conn: psycopg.Connection, incident_id: UUID) -> list[Resolution]:
    """Return all resolutions recorded for an incident, oldest first (read-only)."""

    def _read(cur: psycopg.Cursor) -> list[tuple[Any, ...]]:
        cur.execute(
            f"""
            SELECT {_SELECT_COLUMNS} FROM dejaview.resolutions
            WHERE incident_id = %s ORDER BY created_at ASC
            """,
            (incident_id,),
        )
        return cur.fetchall()

    rows = run_read(conn, _read, row_factory=tuple_row)
    return [_row_to_resolution(row) for row in rows]


__all__ = [
    "VALID_RESOLVED_BY",
    "ValidationError",
    "create_resolution",
    "get_resolutions_for_incident",
    "link_memory",
]
