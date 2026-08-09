"""Failure-recovery helpers for `agent/loop.py` (C1/H2/C1c, docs/COCKROACHDB_REVIEW.md
robustness review) — split out so `run_agent_loop` itself stays readable.

These functions all share one job: make sure `run_agent_loop` NEVER lets an exception raised
from a Bedrock/DB call (INCLUDING `llm_client.converse()` itself, per the CRITICAL defect
fixed alongside this docstring — every call site in `agent/loop.py` now routes through
`abandon_run_on_error` below) leave a run stuck in `status='running'`, and never lets a lost
lease become a dead end. The one exception `run_agent_loop` still deliberately raises past
its own caller is `tool_names` validation (`ValueError`, BEFORE any lease is claimed — see
that function's own `Raises:` section) — nothing is left holding a lease or checkpointed
mid-write when that happens, so it needs none of this module's recovery machinery. What this
module's functions CANNOT cover: the Lambda container dying with no Python exception ever
raised at all (see `agent/sweeper.py` for that backstop).
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import Any
from uuid import UUID

import psycopg

from agent.loop_types import LoopOutcome
from agent.persist import PersistedStep, persist_step
from agent.tools import WriteDescriptor
from memory import incident_store, run_store
from memory.logging_config import get_logger
from memory.models import AgentRun
from memory.state_transitions import InvalidTransitionError, UnknownStateError

logger = get_logger(__name__)

#: How much of an error's `str()` to persist in the failure checkpoint's event payload —
#: enough to be useful in the dashboard/logs without risking an oversized JSONB write from a
#: pathological exception message.
_MAX_ERROR_MESSAGE_CHARS = 2000


def lease_lost_outcome(
    *,
    run: AgentRun | None,
    run_id: UUID,
    step_index: int,
    invoke_continuation: Callable[[UUID], None] | None,
) -> LoopOutcome:
    """H2 (SECURITY.md §8 robustness review): build the `LoopOutcome` for ANY
    lease-lost detection — whether a failed `renew_lease` or a `persist.LeaseLostError` from
    the fenced commit — and always call `invoke_continuation` first. This is safe even when
    no other container ever actually took the lease (the common case a slow Bedrock call
    causes): the continuation's own `claim_lease` either reclaims the now-expired lease and
    makes forward progress, or (a genuine competing holder) returns `None` and exits
    immediately. Previously this path returned without any hand-off at all; if
    `invoke_continuation` were also never called again by anything else, the run would have
    been orphaned — `agent/sweeper.py`'s scheduled sweep is now the backstop for exactly that
    "nothing else ever re-invokes this `run_id`" case (e.g. `invoke_continuation` is `None`,
    as it is for every test and for `api/agent_invoker.py::ThreadAgentInvoker`'s local-dev
    path), but the direct hand-off here is still what makes the common case (a genuinely idle
    lease, no real contention) resume immediately rather than waiting for the sweeper's next
    scheduled pass.
    """
    logger.warning("agent_loop_lease_lost", run_id=str(run_id), step_index=step_index)
    if invoke_continuation is not None:
        invoke_continuation(run_id)
    return LoopOutcome(status="lease_lost", run=run)


def abandon_run_on_error(
    conn: psycopg.Connection,
    *,
    run_id: UUID,
    incident_id: UUID,
    step_index: int,
    holder: str,
    model_input: dict[str, Any],
    model_output: dict[str, Any],
    exc: BaseException,
) -> LoopOutcome:
    """C1a: a non-lease exception during a step must never leave the run in `running`.

    Best-effort commits a terminal `failed` checkpoint describing the error, then releases
    the lease regardless of whether that checkpoint attempt itself succeeded — the run must
    come out of this function `failed` (or at worst un-checkpointed but lease-free, so a
    fresh invocation can still make progress), never silently `running` forever.
    """
    logger.exception(
        "agent_loop_step_failed",
        run_id=str(run_id),
        step_index=step_index,
        exception_type=type(exc).__name__,
    )
    with contextlib.suppress(Exception):
        conn.rollback()  # a failed statement may have left the connection mid-transaction

    failure_descriptor = WriteDescriptor(
        kind="event",
        event_type="agent_message",
        payload={
            "kind": "step_error",
            "exception_type": type(exc).__name__,
            "message": str(exc)[:_MAX_ERROR_MESSAGE_CHARS],
        },
    )
    run: AgentRun | None = None
    try:
        persisted = persist_step(
            conn,
            run_id=run_id,
            incident_id=incident_id,
            step_index=step_index,
            holder=holder,
            model_input=model_input,
            model_output=model_output,
            tool_name=None,
            tool_input=None,
            tool_result=None,
            descriptors=[failure_descriptor],
            next_status="failed",
        )
        run = persisted.run
    except Exception:
        # Even the failure checkpoint didn't land (e.g. the DB itself is unreachable) — still
        # fall through to release the lease so a later, healthier invocation isn't blocked.
        logger.exception(
            "agent_loop_failure_checkpoint_failed", run_id=str(run_id), step_index=step_index
        )
        with contextlib.suppress(Exception):
            conn.rollback()

    with contextlib.suppress(Exception):
        run_store.release_lease(conn, run_id, holder)
    return LoopOutcome(status="failed", run=run, final_incident_state=None)


def persist_step_or_state_conflict(
    conn: psycopg.Connection,
    *,
    run_id: UUID,
    incident_id: UUID,
    step_index: int,
    holder: str,
    model_input: dict[str, Any],
    model_output: dict[str, Any],
    tool_name: str | None,
    tool_input: Any,
    tool_result: Any,
    descriptors: list[WriteDescriptor],
    next_status: str,
) -> tuple[PersistedStep, bool]:
    """Commit a step's checkpoint; gracefully finalize on a state-transition conflict (C1c).

    If a `state_change` descriptor's target is no longer reachable from the incident's
    CURRENT state — most plausibly because a human concurrently moved it via the API (e.g.
    clicked "Apply Suggested Fix" -> `mitigated` while the agent was mid-turn, and the model
    then calls `mark_state("awaiting_human")`) — `persist_step` raises
    `InvalidTransitionError`/`UnknownStateError`. That is NOT a bug in the agent or a reason
    to fail the run: it's a benign race the model can't see coming. This retries the SAME
    step with the state-change descriptor dropped (replaced by a `state_conflict` audit
    event) and the run finalized as `completed`, so no exception escapes `run_agent_loop`.

    Returns:
        `(persisted_step, was_state_conflict)`.
    """
    try:
        persisted = persist_step(
            conn,
            run_id=run_id,
            incident_id=incident_id,
            step_index=step_index,
            holder=holder,
            model_input=model_input,
            model_output=model_output,
            tool_name=tool_name,
            tool_input=tool_input,
            tool_result=tool_result,
            descriptors=descriptors,
            next_status=next_status,
        )
        return persisted, False
    except (InvalidTransitionError, UnknownStateError) as exc:
        current = incident_store.get_incident(conn, incident_id)
        logger.info(
            "agent_loop_state_conflict_finalizing",
            run_id=str(run_id),
            step_index=step_index,
            reason=str(exc),
            current_state=current.state if current else None,
        )
        conflict_descriptor = WriteDescriptor(
            kind="event",
            event_type="agent_message",
            payload={
                "kind": "state_conflict",
                "attempted_transition": str(exc),
                "current_state": current.state if current else None,
            },
        )
        safe_descriptors = [d for d in descriptors if d.kind != "state_change"]
        safe_descriptors.append(conflict_descriptor)
        persisted = persist_step(
            conn,
            run_id=run_id,
            incident_id=incident_id,
            step_index=step_index,
            holder=holder,
            model_input=model_input,
            model_output=model_output,
            tool_name=tool_name,
            tool_input=tool_input,
            tool_result=tool_result,
            descriptors=safe_descriptors,
            next_status="completed",
        )
        return persisted, True


__all__ = ["abandon_run_on_error", "lease_lost_outcome", "persist_step_or_state_conflict"]
