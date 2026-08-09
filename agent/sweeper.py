"""Orphaned-run sweeper (residual-risk backstop flagged in the robustness review's H2
finding — "no sweeper exists for `status='running' AND locked_until < now()`").

`agent/loop.py`'s own try/except now guarantees a run is never left `running` after ANY
Python exception raised during a step (a Bedrock throttle, a DB error, a malformed model
response). The one failure mode that guard structurally cannot catch is the Lambda
container itself dying with no exception ever raised at all — OOM-killed, a hard timeout
past `Timeout: 900`, `kill -9` from a deployment interrupting an in-flight invocation. Such
a run keeps `status='running'` with a lease that will eventually expire and, unless
something else re-invokes that exact `run_id`, sits there forever: nothing else in this
codebase polls for it.

This module is deliberately a thin dispatcher, not a status-mutator: it finds every
`status='running'` row whose lease already expired
(`memory/run_store.py::find_orphaned_runs`) and hands each one to `invoke_continuation`
— the SAME resume path `agent/loop.py` already uses for a lost lease (H2) — so a fresh
Lambda invocation reclaims the lease via the ordinary `claim_lease` fence and either makes
forward progress or (its own step now failing) checkpoints `failed` through the
now-guarded `run_agent_loop`. Because `find_orphaned_runs` only selects rows whose lease
has ALREADY expired, this can never race a container that's genuinely still working.
"""

from __future__ import annotations

from collections.abc import Callable
from uuid import UUID

import psycopg

from memory import run_store
from memory.logging_config import get_logger

logger = get_logger(__name__)

#: Cap on rows reclaimed per sweep — bounds how many re-invocations one sweeper run can fan
#: out, matching `find_orphaned_runs`'s own default.
DEFAULT_SWEEP_LIMIT = 100


def sweep_orphaned_runs(
    conn: psycopg.Connection,
    *,
    invoke: Callable[[UUID], None],
    limit: int = DEFAULT_SWEEP_LIMIT,
) -> list[UUID]:
    """Find every orphaned run and hand each one to `invoke` for reclaim.

    Args:
        conn: An open psycopg connection.
        invoke: Called once per orphaned run id — e.g. `agent.lambda_invoke
            .make_lambda_continuation_invoker` targeting the agent Lambda, or (in tests) a
            list-recording stub.
        limit: Forwarded to `find_orphaned_runs`.

    Returns:
        The ids of every run this sweep reclaimed (dispatched to `invoke`), in the order
        found (oldest-expired-lease first).
    """
    orphaned = run_store.find_orphaned_runs(conn, limit=limit)
    for run in orphaned:
        logger.warning(
            "agent_sweeper_reclaiming_orphaned_run",
            run_id=str(run.id),
            previous_holder=run.locked_by,
            step_index=run.step_index,
        )
        invoke(run.id)
    logger.info("agent_sweeper_swept", reclaimed_count=len(orphaned))
    return [run.id for run in orphaned]


__all__ = ["DEFAULT_SWEEP_LIMIT", "sweep_orphaned_runs"]
