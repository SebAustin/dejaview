"""Atomic per-step checkpoint commit (PLAN.md §4.1, §4.3 — the resumability substrate).

`persist_step` is the ONLY place the agent loop writes to CockroachDB. It composes the
cursor-level store functions (`memory/*_cur`) inside a single `run_in_txn`, so a step's
`agent_run_steps` row, any `incident_events` writes, and any `incidents.state` update commit
together, keyed `(run_id, step_index)`. Either the whole step is durable or none of it is —
there is no partial-write window a crash can land in.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg

from agent.tools import WriteDescriptor
from memory.event_store import append_event_cur
from memory.incident_store import update_incident_state_cur
from memory.models import AgentRun, AgentRunStep, IncidentEvent
from memory.retry import run_in_txn
from memory.run_step_store import insert_run_step_cur
from memory.run_store import advance_step_cur


class PersistStepIntegrityError(RuntimeError):
    """Raised when an event write silently no-oped on a FRESH step commit (H3,
    docs/COCKROACHDB_REVIEW.md robustness review).

    A no-op `ON CONFLICT DO NOTHING` insert is only legitimate when it's a REPLAY of an
    already-committed step (`insert_run_step_cur` also returns `None` in that case, since
    `agent_run_steps` and its events always commit together). If the step's checkpoint row
    is brand new (`step is not None`) but one of its event writes still no-ops, that event
    was silently dropped for a real reason — most likely two descriptors in this step
    computed the same `(event_type, ordinal)` idempotency key — and must not pass silently.
    """


@dataclass(frozen=True, slots=True)
class PersistedStep:
    """What actually got written for one step (checkpoint replay may mean `step is None`)."""

    step: AgentRunStep | None
    events: list[IncidentEvent]
    run: AgentRun


def persist_step(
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
) -> PersistedStep:
    """Commit one loop step's checkpoint + write-descriptors atomically.

    Args:
        conn: An open psycopg connection.
        run_id: The agent run this step belongs to.
        incident_id: The incident under triage.
        step_index: This step's index (the PK component that makes replay idempotent).
        holder: The lease holder identity committing this step (e.g. the Lambda request id
            that called `run_store.claim_lease`). Threaded into `advance_step_cur`'s final
            `UPDATE` so the run's `step_index`/`status` advance is fenced to the SAME lease
            ownership check, inside the SAME transaction that commits the checkpoint
            (docs/COCKROACHDB_REVIEW.md §5) — closes the race where a lease expires and is
            reclaimed by another container mid-step, letting both eventually commit.
        model_input: What was sent to Converse this turn (persisted verbatim for audit +
            deterministic message-rebuild on resume).
        model_output: The raw Converse response content blocks for this turn.
        tool_name: Comma-joined tool name(s) called this turn, or None for an `end_turn`.
        tool_input: The tool input(s) — a dict for one call, a list for several, or None.
        tool_result: The tool result(s) the model saw — same shape rule as `tool_input`.
        descriptors: Write-descriptors returned by `execute_tool` for each tool call this
            turn (PLAN.md §4.1); applied in order inside this same transaction.
        next_status: The `agent_runs.status` to advance to (e.g. `"running"` mid-loop,
            `"awaiting_human"`/`"completed"`/`"failed"` on a terminal step).

    Returns:
        A `PersistedStep` reflecting what was actually written (idempotent replay of an
        already-committed step yields `step=None` and no new events, but still returns the
        current `run` row).

    Raises:
        run_store.LeaseLostError: `holder` no longer holds an unexpired lease on `run_id` at
            commit time — the whole transaction is rolled back, so nothing from this step
            becomes durable; the caller (`agent/loop.py`) must abandon the step rather than
            treat it as completed.
        PersistStepIntegrityError: an event write silently no-oped on a step that was NOT a
            checkpoint replay (H3) — the whole transaction is rolled back.
        memory.state_transitions.InvalidTransitionError: a `state_change` descriptor's
            target isn't reachable from the incident's CURRENT state (e.g. a human already
            moved it) — the whole transaction is rolled back; `agent/loop.py` treats this as
            a benign finalization, not a hard failure (C1c).
    """

    def _txn(cur: psycopg.Cursor) -> PersistedStep:
        step = insert_run_step_cur(
            cur,
            run_id=run_id,
            step_index=step_index,
            model_input=model_input,
            model_output=model_output,
            tool_name=tool_name,
            tool_input=tool_input,
            tool_result=tool_result,
        )
        # H3: `ordinal` = this descriptor's position within the step, so two same-`event_type`
        # descriptors in one step (e.g. propose_diagnosis + propose_remediation, both
        # "agent_message") get distinct idempotency keys instead of colliding.
        fresh_commit = step is not None
        applied_events: list[IncidentEvent] = []
        for ordinal, descriptor in enumerate(descriptors):
            if descriptor.kind == "event":
                event = append_event_cur(
                    cur,
                    incident_id=incident_id,
                    event_type=descriptor.event_type,
                    payload=descriptor.payload,
                    run_id=run_id,
                    step_index=step_index,
                    ordinal=ordinal,
                )
                if event is not None:
                    applied_events.append(event)
                elif fresh_commit:
                    # Not a legitimate checkpoint replay (the step row itself is brand new) —
                    # this event was silently dropped for a real reason. Raise rather than
                    # continue so the caller sees a loud failure instead of a null
                    # remediation_text on the dashboard.
                    raise PersistStepIntegrityError(
                        f"event write no-oped on a fresh step commit: run_id={run_id} "
                        f"step_index={step_index} ordinal={ordinal} "
                        f"event_type={descriptor.event_type!r}"
                    )
            elif descriptor.kind == "state_change":
                update_incident_state_cur(cur, incident_id, descriptor.target_state)
        updated_run = advance_step_cur(
            cur, run_id, step_index=step_index + 1, status=next_status, holder=holder
        )
        return PersistedStep(step=step, events=applied_events, run=updated_run)

    return run_in_txn(conn, _txn)


__all__ = ["PersistStepIntegrityError", "PersistedStep", "persist_step"]
