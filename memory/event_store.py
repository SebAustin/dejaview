"""Transactional store operations for `dejaview.incident_events` (FR-5, FR-7).

The append-only audit timeline. `seq` is computed inside the same transaction as the insert
(re-derived correctly on a 40001 retry — PLAN.md §3.3). Agent-originated events carry
`(run_id, step_index)` and are idempotent under checkpoint replay via
`ON CONFLICT (run_id, step_index, event_type) WHERE run_id IS NOT NULL DO NOTHING`; a
replayed insert is then a true no-op — it does not consume a `seq` value.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import tuple_row
from psycopg.types.json import Jsonb

from memory.logging_config import get_logger
from memory.models import IncidentEvent
from memory.retry import run_in_txn

logger = get_logger(__name__)

VALID_EVENT_TYPES = frozenset(
    {"state_change", "tool_call", "agent_message", "human_action", "ingest"}
)

_SELECT_COLUMNS = "id, incident_id, run_id, step_index, seq, event_type, payload, created_at"

_INSERT_SQL = f"""
WITH next_seq AS (
    SELECT coalesce(max(seq), 0) + 1 AS seq
    FROM dejaview.incident_events
    WHERE incident_id = %(incident_id)s
)
INSERT INTO dejaview.incident_events (incident_id, run_id, step_index, seq, event_type, payload)
SELECT %(incident_id)s, %(run_id)s, %(step_index)s, next_seq.seq, %(event_type)s, %(payload)s
FROM next_seq
ON CONFLICT (run_id, step_index, event_type) WHERE run_id IS NOT NULL DO NOTHING
RETURNING {_SELECT_COLUMNS}
"""


class ValidationError(ValueError):
    """Raised when event input fails app-layer validation before hitting SQL."""


def _row_to_event(row: tuple[Any, ...]) -> IncidentEvent:
    (id_, incident_id, run_id, step_index, seq, event_type, payload, created_at) = row
    return IncidentEvent(
        id=id_,
        incident_id=incident_id,
        run_id=run_id,
        step_index=step_index,
        seq=seq,
        event_type=event_type,
        payload=payload or {},
        created_at=created_at,
    )


def _validate_event_inputs(event_type: str, run_id: UUID | None, step_index: int | None) -> None:
    if event_type not in VALID_EVENT_TYPES:
        raise ValidationError(
            f"event_type must be one of {sorted(VALID_EVENT_TYPES)}, got {event_type!r}"
        )
    if (run_id is None) != (step_index is None):
        raise ValidationError("run_id and step_index must both be set or both be None")


def append_event_cur(
    cur: psycopg.Cursor,
    *,
    incident_id: UUID,
    event_type: str,
    payload: dict[str, Any] | None = None,
    run_id: UUID | None = None,
    step_index: int | None = None,
) -> IncidentEvent | None:
    """Cursor-level insert, no commit — composable inside a caller-managed transaction.

    Used directly by `agent/persist.py::persist_step` so an event write commits atomically
    together with its `agent_run_steps` checkpoint and any incident state change (PLAN.md
    §4.1). Standalone callers should use `append_event` instead, which validates input and
    owns its own transaction via `run_in_txn`.
    """
    _validate_event_inputs(event_type, run_id, step_index)
    params = {
        "incident_id": incident_id,
        "run_id": run_id,
        "step_index": step_index,
        "event_type": event_type,
        "payload": Jsonb(payload or {}),
    }
    cur.execute(_INSERT_SQL, params)
    row = cur.fetchone()
    return _row_to_event(row) if row else None


def append_event(
    conn: psycopg.Connection,
    *,
    incident_id: UUID,
    event_type: str,
    payload: dict[str, Any] | None = None,
    run_id: UUID | None = None,
    step_index: int | None = None,
    max_retries: int | None = None,
) -> IncidentEvent | None:
    """Append one event to an incident's timeline (FR-5), in its own transaction.

    Args:
        conn: An open psycopg connection.
        incident_id: The incident this event belongs to.
        event_type: One of `VALID_EVENT_TYPES`.
        payload: Optional structured event payload (defaults to `{}`).
        run_id: The `agent_runs.id` that emitted this event, or None for human/ingest events.
        step_index: The loop step that emitted this event; required iff `run_id` is set.
        max_retries: Optional override for the 40001 retry budget.

    Returns:
        The inserted `IncidentEvent`, or `None` if this exact `(run_id, step_index,
        event_type)` was already recorded (idempotent checkpoint replay, PLAN.md §4.3).

    Raises:
        ValidationError: `event_type` is unknown, or `run_id`/`step_index` are inconsistent.
    """
    _validate_event_inputs(event_type, run_id, step_index)

    def _txn(cur: psycopg.Cursor) -> IncidentEvent | None:
        return append_event_cur(
            cur,
            incident_id=incident_id,
            event_type=event_type,
            payload=payload,
            run_id=run_id,
            step_index=step_index,
        )

    kwargs = {} if max_retries is None else {"max_retries": max_retries}
    event = run_in_txn(conn, _txn, **kwargs)
    if event is None:
        logger.info(
            "event_append_deduped",
            incident_id=str(incident_id),
            run_id=str(run_id) if run_id else None,
            step_index=step_index,
            event_type=event_type,
        )
    else:
        logger.info(
            "event_appended",
            incident_id=str(incident_id),
            event_id=str(event.id),
            seq=event.seq,
            event_type=event_type,
        )
    return event


def list_events(conn: psycopg.Connection, incident_id: UUID) -> Sequence[IncidentEvent]:
    """Return an incident's full timeline in `seq` order (read-only)."""
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute(
            f"""
            SELECT {_SELECT_COLUMNS} FROM dejaview.incident_events
            WHERE incident_id = %s ORDER BY seq ASC
            """,
            (incident_id,),
        )
        rows = cur.fetchall()
    conn.commit()
    return [_row_to_event(row) for row in rows]


__all__ = [
    "VALID_EVENT_TYPES",
    "ValidationError",
    "append_event",
    "append_event_cur",
    "list_events",
]
