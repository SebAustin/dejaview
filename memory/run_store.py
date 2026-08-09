"""Transactional store operations for `dejaview.agent_runs` (FR-7), including the
concurrency lease (PLAN.md §4.3, SC-6).

`claim_lease` is the mechanism that makes at-least-once Lambda event delivery safe: it's an
atomic `UPDATE ... WHERE locked_until IS NULL OR locked_until < now() RETURNING ...`. Exactly
one concurrent caller gets a row back; everyone else gets `None` and must exit without
calling Bedrock again (`tests/integration/test_run_lease.py`).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import tuple_row

from memory.logging_config import get_logger
from memory.models import AgentRun
from memory.retry import run_in_txn, run_read

logger = get_logger(__name__)

VALID_STATUSES = frozenset({"running", "awaiting_human", "completed", "failed"})
DEFAULT_LEASE_SECONDS = 90

_SELECT_COLUMNS = (
    "id, incident_id, status, step_index, locked_by, locked_until, created_at, updated_at"
)


class ValidationError(ValueError):
    """Raised when agent-run input fails app-layer validation before hitting SQL."""


class LeaseLostError(RuntimeError):
    """Raised by `advance_step_cur` when `holder` no longer holds an unexpired lease on
    `run_id` at the moment the step tries to commit (docs/COCKROACHDB_REVIEW.md §5 — the
    lease-fencing gap: two containers racing a lease-expiry window could otherwise both
    commit conflicting state for the same step).

    The caller must treat this as "abandon this step, don't advance" — since it's raised
    from inside `agent/persist.py::persist_step`'s `run_in_txn` body, the whole transaction
    (checkpoint row, events, state change) is rolled back, so nothing from this step becomes
    durable. `agent/loop.py` catches this and returns `LoopOutcome(status="lease_lost")`,
    the same signal already used when `renew_lease` fails mid-loop.
    """

    def __init__(self, run_id: UUID, holder: str) -> None:
        super().__init__(f"agent run {run_id}: lease no longer held by {holder!r}")
        self.run_id = run_id
        self.holder = holder


def _row_to_run(row: tuple[Any, ...]) -> AgentRun:
    (id_, incident_id, status, step_index, locked_by, locked_until, created_at, updated_at) = row
    return AgentRun(
        id=id_,
        incident_id=incident_id,
        status=status,
        step_index=step_index,
        locked_by=locked_by,
        locked_until=locked_until,
        created_at=created_at,
        updated_at=updated_at,
    )


def create_run(
    conn: psycopg.Connection,
    *,
    incident_id: UUID,
    max_retries: int | None = None,
) -> AgentRun:
    """Create a new agent-run header in status `running`, step 0, no lease held."""

    def _txn(cur: psycopg.Cursor) -> AgentRun:
        cur.execute(
            f"""
            INSERT INTO dejaview.agent_runs (incident_id)
            VALUES (%s)
            RETURNING {_SELECT_COLUMNS}
            """,
            (incident_id,),
        )
        return _row_to_run(cur.fetchone())

    kwargs = {} if max_retries is None else {"max_retries": max_retries}
    run = run_in_txn(conn, _txn, **kwargs)
    logger.info("agent_run_created", run_id=str(run.id), incident_id=str(incident_id))
    return run


def get_run(conn: psycopg.Connection, run_id: UUID) -> AgentRun | None:
    """Fetch one agent run by id, or None if it doesn't exist (read-only)."""

    def _read(cur: psycopg.Cursor) -> tuple[Any, ...] | None:
        cur.execute(f"SELECT {_SELECT_COLUMNS} FROM dejaview.agent_runs WHERE id = %s", (run_id,))
        return cur.fetchone()

    row = run_read(conn, _read, row_factory=tuple_row)
    return _row_to_run(row) if row else None


def find_orphaned_runs(conn: psycopg.Connection, *, limit: int = 100) -> list[AgentRun]:
    """Read-only: every run whose lease expired while `status` was still `running`
    (`agent/sweeper.py`'s residual-risk backstop — the one orphaning mode
    `agent/loop.py`'s own try/except guards CANNOT catch, since it covers Python
    exceptions and this covers the whole container dying with none raised: OOM-killed,
    SIGKILL, a mid-invocation deploy).

    Deliberately excludes a run that was created but never yet claimed
    (`locked_until IS NULL`) — that's the ordinary "about to start" state, not an orphan.
    A run with a live, unexpired lease is never selected, so this can never race a
    container that's genuinely still working; `claim_lease`'s own fence is what makes it
    safe to hand any result straight to a fresh invocation without further coordination.

    Args:
        conn: An open psycopg connection.
        limit: Cap on rows returned per sweep, so one pass can't unboundedly fan out
            re-invocations.
    """

    def _read(cur: psycopg.Cursor) -> list[tuple[Any, ...]]:
        cur.execute(
            f"""
            SELECT {_SELECT_COLUMNS} FROM dejaview.agent_runs
            WHERE status = 'running' AND locked_until IS NOT NULL AND locked_until < now()
            ORDER BY locked_until ASC
            LIMIT %s
            """,
            (limit,),
        )
        return cur.fetchall()

    rows = run_read(conn, _read, row_factory=tuple_row)
    return [_row_to_run(row) for row in rows]


def get_latest_run_for_incident(conn: psycopg.Connection, incident_id: UUID) -> AgentRun | None:
    """Fetch the most recently created agent run for an incident (FR-9 detail view),
    or None if the incident has no runs yet (read-only)."""

    def _read(cur: psycopg.Cursor) -> tuple[Any, ...] | None:
        cur.execute(
            f"""
            SELECT {_SELECT_COLUMNS} FROM dejaview.agent_runs
            WHERE incident_id = %s ORDER BY created_at DESC LIMIT 1
            """,
            (incident_id,),
        )
        return cur.fetchone()

    row = run_read(conn, _read, row_factory=tuple_row)
    return _row_to_run(row) if row else None


def claim_lease(
    conn: psycopg.Connection,
    run_id: UUID,
    holder: str,
    *,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    max_retries: int | None = None,
) -> AgentRun | None:
    """Atomically claim the run lease if it's free or expired (PLAN.md §4.3).

    Args:
        conn: An open psycopg connection.
        run_id: The agent run to claim.
        holder: An opaque identifier for this invocation/container (e.g. Lambda request id).
        lease_seconds: How long the claimed lease is valid before it can be reclaimed.
        max_retries: Optional override for the 40001 retry budget.

    Returns:
        The claimed `AgentRun` if this call won the lease; `None` if the run doesn't exist
        or another holder currently owns an unexpired lease (concurrent double-delivery).
    """
    if not holder:
        raise ValidationError("holder must be a non-empty string")

    def _txn(cur: psycopg.Cursor) -> AgentRun | None:
        cur.execute(
            f"""
            UPDATE dejaview.agent_runs
            SET locked_by = %s,
                locked_until = now() + (%s * INTERVAL '1 second'),
                updated_at = now()
            WHERE id = %s AND (locked_until IS NULL OR locked_until < now())
            RETURNING {_SELECT_COLUMNS}
            """,
            (holder, lease_seconds, run_id),
        )
        row = cur.fetchone()
        return _row_to_run(row) if row else None

    kwargs = {} if max_retries is None else {"max_retries": max_retries}
    run = run_in_txn(conn, _txn, **kwargs)
    logger.info("lease_claim_attempted", run_id=str(run_id), holder=holder, claimed=run is not None)
    return run


def renew_lease(
    conn: psycopg.Connection,
    run_id: UUID,
    holder: str,
    *,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    max_retries: int | None = None,
) -> bool:
    """Extend the lease `holder` currently owns. Returns False if it no longer owns it.

    H2 (SECURITY.md §8 robustness review): the `WHERE` clause requires
    `locked_until > now()`, matching `advance_step_cur`'s fence exactly — an
    expired-but-unreclaimed lease is "lost", not silently renewable, just like it isn't
    silently writable. Without this, a holder whose lease expired (but that no other
    container ever claimed) could keep renewing forever, masking the fact that the fence in
    `advance_step_cur` would independently reject its next commit.
    """

    def _txn(cur: psycopg.Cursor) -> bool:
        cur.execute(
            """
            UPDATE dejaview.agent_runs
            SET locked_until = now() + (%s * INTERVAL '1 second'), updated_at = now()
            WHERE id = %s AND locked_by = %s AND locked_until > now()
            RETURNING id
            """,
            (lease_seconds, run_id, holder),
        )
        return cur.fetchone() is not None

    kwargs = {} if max_retries is None else {"max_retries": max_retries}
    return run_in_txn(conn, _txn, **kwargs)


def release_lease(
    conn: psycopg.Connection,
    run_id: UUID,
    holder: str,
    *,
    max_retries: int | None = None,
) -> bool:
    """Release the lease `holder` currently owns. Returns False if it no longer owns it."""

    def _txn(cur: psycopg.Cursor) -> bool:
        cur.execute(
            """
            UPDATE dejaview.agent_runs
            SET locked_by = NULL, locked_until = NULL, updated_at = now()
            WHERE id = %s AND locked_by = %s
            RETURNING id
            """,
            (run_id, holder),
        )
        return cur.fetchone() is not None

    kwargs = {} if max_retries is None else {"max_retries": max_retries}
    return run_in_txn(conn, _txn, **kwargs)


def advance_step_cur(
    cur: psycopg.Cursor,
    run_id: UUID,
    *,
    step_index: int,
    status: str | None = None,
    holder: str | None = None,
) -> AgentRun:
    """Cursor-level `step_index`/`status` bump, no commit — composable inside a
    caller-managed transaction. Used directly by `agent/persist.py::persist_step` so the
    run's progress commits atomically together with its checkpoint and event writes
    (PLAN.md §4.1). Standalone callers should use `advance_step` instead.

    Args:
        cur: An open cursor inside a caller-managed transaction.
        run_id: The agent run to advance.
        step_index: The new `step_index` to write.
        status: The new `status`, or `None` to leave it unchanged.
        holder: When given, fences the write to the caller's own lease — the `UPDATE`'s
            `WHERE` clause additionally requires `locked_by = holder AND locked_until >
            now()`, evaluated in the SAME transaction that commits the step
            (docs/COCKROACHDB_REVIEW.md §5). This turns the write into a genuine
            compare-and-swap on lease ownership: a lease that expired and was reclaimed by
            another holder mid-step makes this UPDATE affect zero rows instead of silently
            overwriting `step_index`/`status` with a stale view. `None` (the default)
            preserves the unfenced write for standalone callers that don't hold/track a
            lease at all.

    Raises:
        ValidationError: `status` is not None and not one of `VALID_STATUSES`, or (when
            `holder` is `None`) the run doesn't exist.
        LeaseLostError: `holder` is given and no longer holds an unexpired lease on `run_id`.
    """
    if status is not None and status not in VALID_STATUSES:
        raise ValidationError(f"status must be one of {sorted(VALID_STATUSES)}, got {status!r}")

    if status is None:
        sql = "UPDATE dejaview.agent_runs SET step_index = %s, updated_at = now() WHERE id = %s"
        params: tuple[object, ...] = (step_index, run_id)
    else:
        sql = (
            "UPDATE dejaview.agent_runs SET step_index = %s, status = %s, updated_at = now() "
            "WHERE id = %s"
        )
        params = (step_index, status, run_id)

    if holder is not None:
        sql += " AND locked_by = %s AND locked_until > now()"
        params = (*params, holder)

    cur.execute(f"{sql} RETURNING {_SELECT_COLUMNS}", params)
    row = cur.fetchone()
    if row is None:
        if holder is not None:
            raise LeaseLostError(run_id, holder)
        raise ValidationError(f"agent run {run_id} does not exist")
    return _row_to_run(row)


def advance_step(
    conn: psycopg.Connection,
    run_id: UUID,
    *,
    step_index: int,
    status: str | None = None,
    holder: str | None = None,
    max_retries: int | None = None,
) -> AgentRun:
    """Bump `agent_runs.step_index` (and optionally `status`) after a step commits, in its
    own transaction.

    Args:
        holder: See `advance_step_cur` — when given, fences the write to this lease holder.

    Raises:
        ValidationError: `status` is not None and not one of `VALID_STATUSES`, or (when
            `holder` is `None`) the run doesn't exist.
        LeaseLostError: `holder` is given and no longer holds an unexpired lease on `run_id`.
    """
    # Fail fast, before touching the connection (NFR-3) — advance_step_cur re-checks this
    # too since it's also called directly by agent/persist.py without this pre-check.
    if status is not None and status not in VALID_STATUSES:
        raise ValidationError(f"status must be one of {sorted(VALID_STATUSES)}, got {status!r}")

    kwargs = {} if max_retries is None else {"max_retries": max_retries}
    return run_in_txn(
        conn,
        lambda cur: advance_step_cur(
            cur, run_id, step_index=step_index, status=status, holder=holder
        ),
        **kwargs,
    )


__all__ = [
    "DEFAULT_LEASE_SECONDS",
    "VALID_STATUSES",
    "LeaseLostError",
    "ValidationError",
    "advance_step",
    "advance_step_cur",
    "claim_lease",
    "create_run",
    "get_latest_run_for_incident",
    "get_run",
    "release_lease",
    "renew_lease",
]
