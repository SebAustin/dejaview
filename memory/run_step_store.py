"""Transactional store operations for `dejaview.agent_run_steps` (FR-7).

This table is the resumability substrate: one append-only checkpoint row per loop step,
keyed `(run_id, step_index)`. A replayed write for a step already committed is a no-op
(`ON CONFLICT DO NOTHING` on the primary key) rather than an error, so re-executing a step
after a crash-before-commit is always safe.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import tuple_row
from psycopg.types.json import Jsonb

from memory.logging_config import get_logger
from memory.models import AgentRunStep
from memory.retry import run_in_txn, run_read

logger = get_logger(__name__)

_SELECT_COLUMNS = (
    "run_id, step_index, model_input, model_output, tool_name, tool_input, tool_result, created_at"
)


def _row_to_step(row: tuple[Any, ...]) -> AgentRunStep:
    (
        run_id,
        step_index,
        model_input,
        model_output,
        tool_name,
        tool_input,
        tool_result,
        created_at,
    ) = row
    return AgentRunStep(
        run_id=run_id,
        step_index=step_index,
        model_input=model_input or {},
        model_output=model_output or {},
        tool_name=tool_name,
        tool_input=tool_input,
        tool_result=tool_result,
        created_at=created_at,
    )


def insert_run_step_cur(
    cur: psycopg.Cursor,
    *,
    run_id: UUID,
    step_index: int,
    model_input: dict[str, Any],
    model_output: dict[str, Any],
    tool_name: str | None = None,
    tool_input: Any = None,
    tool_result: Any = None,
) -> AgentRunStep | None:
    """Cursor-level checkpoint insert, no commit — composable inside a caller-managed
    transaction. Used directly by `agent/persist.py::persist_step` so a step's checkpoint,
    event writes, and state change commit atomically (PLAN.md §4.1). Standalone callers
    should use `insert_run_step` instead, which owns its own transaction via `run_in_txn`.

    `tool_input`/`tool_result` accept any JSON-serializable value (a dict for a single tool
    call, or a list when a turn made multiple tool calls — PLAN.md §4.1 assumes one tool per
    step for the common case, but the column is JSONB so this stays correct either way).
    """
    cur.execute(
        f"""
        INSERT INTO dejaview.agent_run_steps
            (run_id, step_index, model_input, model_output, tool_name, tool_input, tool_result)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (run_id, step_index) DO NOTHING
        RETURNING {_SELECT_COLUMNS}
        """,
        (
            run_id,
            step_index,
            Jsonb(model_input),
            Jsonb(model_output),
            tool_name,
            Jsonb(tool_input) if tool_input is not None else None,
            Jsonb(tool_result) if tool_result is not None else None,
        ),
    )
    row = cur.fetchone()
    return _row_to_step(row) if row else None


def insert_run_step(
    conn: psycopg.Connection,
    *,
    run_id: UUID,
    step_index: int,
    model_input: dict[str, Any],
    model_output: dict[str, Any],
    tool_name: str | None = None,
    tool_input: Any = None,
    tool_result: Any = None,
    max_retries: int | None = None,
) -> AgentRunStep | None:
    """Checkpoint one loop step (FR-7), in its own transaction. Idempotent: a duplicate
    `(run_id, step_index)` insert is a no-op and returns `None` (checkpoint replay after a
    crash-before-commit).
    """

    def _txn(cur: psycopg.Cursor) -> AgentRunStep | None:
        return insert_run_step_cur(
            cur,
            run_id=run_id,
            step_index=step_index,
            model_input=model_input,
            model_output=model_output,
            tool_name=tool_name,
            tool_input=tool_input,
            tool_result=tool_result,
        )

    kwargs = {} if max_retries is None else {"max_retries": max_retries}
    step = run_in_txn(conn, _txn, **kwargs)
    logger.info(
        "run_step_checkpointed",
        run_id=str(run_id),
        step_index=step_index,
        deduped=step is None,
    )
    return step


def get_run_steps(conn: psycopg.Connection, run_id: UUID) -> Sequence[AgentRunStep]:
    """Return a run's checkpointed steps in order (used to deterministically rebuild the
    Converse message list on resume, PLAN.md §4.3).
    """

    def _read(cur: psycopg.Cursor) -> list[tuple[Any, ...]]:
        cur.execute(
            f"""
            SELECT {_SELECT_COLUMNS} FROM dejaview.agent_run_steps
            WHERE run_id = %s ORDER BY step_index ASC
            """,
            (run_id,),
        )
        return cur.fetchall()

    rows = run_read(conn, _read, row_factory=tuple_row)
    return [_row_to_step(row) for row in rows]


__all__ = ["get_run_steps", "insert_run_step", "insert_run_step_cur"]
