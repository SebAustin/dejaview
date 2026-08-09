"""The step-checkpointed agent loop (PLAN.md §4 — FR-7, the highest-risk requirement).

One call to `run_agent_loop` is one Lambda invocation's worth of work: claim the run lease,
rebuild state from CockroachDB (never from memory), take up to `max_steps` Converse
round-trips (each committed atomically via `agent/persist.py::persist_step`), and either
finalize the run or release the lease and ask to be continued.

**A note on the three ways the loop can stop without a clean model-driven finalize (PLAN.md
§4.2's "ran out of steps/time" branch, disambiguated here, plus the C1 hardening added by
docs/COCKROACHDB_REVIEW.md's robustness review):** running out of the per-run `max_steps`
BUDGET is a safety valve against a runaway/looping model (NFR-7 cost control) — the run is
marked `failed`, not silently re-invoked forever. Running out of the invocation's TIME
budget (`deadline`) is the FR-7 "survives the 15-minute Lambda cap" path — the lease is
released and `invoke_continuation` is called so a fresh container picks up exactly where
this one stopped. **A non-lease exception during a step** (C1) — a genuine infrastructure
failure (Bedrock/DB error, INCLUDING `llm_client.converse()` itself: a `ThrottlingException`,
a connect/read timeout, `agent/bedrock_client.py`'s own `BedrockResponseError` — a solution-
verifier live-reproduced this exact call being unguarded before this fix), or a malformed
model response that slipped past `agent/tools.py`'s own input validation — is caught,
checkpointed as a `failed` terminal step with the lease released, and returned as
`LoopOutcome(status="failed", ...)`. Every Bedrock/DB call this function makes — the pre-loop
setup (rebuilding checkpointed messages, the system prompt), each `converse()` call, tool
execution, and every `persist_step` commit — is inside a try/except that routes through
`agent/loop_recovery.py::abandon_run_on_error`. The one narrow exception is `agent_runs`
referencing an incident that no longer resolves (should be unreachable via this app's own
code paths — incidents are never deleted — and there is no valid incident to checkpoint an
`incident_events` row against, so it marks `agent_runs.status='failed'` directly instead of
going through `persist_step`). A run is NEVER left in `running` by anything a Python
exception inside this function can raise. The one thing this function's own guard CANNOT
catch is the Lambda container itself dying with no exception ever raised (OOM-killed, a hard
kill past `Timeout: 900`, a deploy interrupting an in-flight invocation) — `agent/sweeper.py`
is the backstop for that: a scheduled sweep for `status='running' AND locked_until < now()`
that hands each orphan to the ordinary resume path. `agent/handler.py`'s own thin try/except,
and Lambda's own async-invoke retry (`infra/template.yaml`'s `EventInvokeConfig`,
`MaximumRetryAttempts: 1`), cover what's OUTSIDE this function's own boundary — e.g.
`invoke_continuation` itself raising after the lease was already released.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection
from uuid import UUID

import psycopg

from agent import config
from agent.llm_client import LLMClient
from agent.loop_recovery import (
    abandon_run_on_error,
    lease_lost_outcome,
    persist_step_or_state_conflict,
)
from agent.loop_types import LoopOutcome
from agent.messages import assistant_message, rebuild_messages, tool_result_message
from agent.persist import persist_step
from agent.prompts import build_system_prompt
from agent.tools import TOOL_SPECS, WriteDescriptor, execute_tool
from memory import incident_store, run_step_store, run_store
from memory.logging_config import get_logger

logger = get_logger(__name__)

#: Every `agent_runs.status` other than `running` means the loop's work is done — a
#: duplicate/late invocation for such a run must exit without calling Bedrock again.
TERMINAL_RUN_STATUSES = run_store.VALID_STATUSES - {"running"}

#: Every tool name `TOOL_SPECS` defines — the universe `tool_names` is validated against.
_ALL_TOOL_NAMES = frozenset(spec["toolSpec"]["name"] for spec in TOOL_SPECS)


def _resolve_offered_tools(
    tool_names: Collection[str] | None,
) -> tuple[list[dict], frozenset[str]]:
    """Narrow `TOOL_SPECS` to the subset `tool_names` selects (`None` = every tool, the
    default and every pre-existing call site's behavior — full backward compatibility).

    This is what makes a "no-memory" comparison arm (`chaos/baseline.py`) a REAL experimental
    control rather than a structural one: the restricted tool list is what's actually handed
    to `llm_client.converse()`'s `tools` argument below, so `search_memory`'s schema is
    genuinely absent from `toolConfig` — not just "the fake client chooses not to call it."

    Raises:
        ValueError: `tool_names` names a tool outside `TOOL_SPECS` (fail fast at the
            boundary, before any lease is claimed).
    """
    if tool_names is None:
        return TOOL_SPECS, _ALL_TOOL_NAMES
    requested = frozenset(tool_names)
    unknown = requested - _ALL_TOOL_NAMES
    if unknown:
        raise ValueError(f"unknown tool_names: {sorted(unknown)}")
    offered = [spec for spec in TOOL_SPECS if spec["toolSpec"]["name"] in requested]
    return offered, requested


def _next_status_for(descriptor: WriteDescriptor) -> str:
    if descriptor.target_state == "awaiting_human":
        return "awaiting_human"
    if descriptor.target_state == "failed":
        return "failed"
    return "completed"  # mitigated (and any other non-awaiting_human/failed) -> run done


def run_agent_loop(
    conn: psycopg.Connection,
    run_id: UUID,
    *,
    llm_client: LLMClient,
    holder: str,
    max_steps: int = config.MAX_STEPS,
    lease_seconds: int = config.LEASE_DURATION_SECONDS,
    similarity_threshold: float = config.SIMILARITY_THRESHOLD,
    max_tokens: int = config.MAX_TOKENS,
    temperature: float = config.TEMPERATURE,
    deadline: float | None = None,
    invoke_continuation: Callable[[UUID], None] | None = None,
    tool_names: Collection[str] | None = None,
) -> LoopOutcome:
    """Run (or resume) one agent triage loop for `run_id` (PLAN.md §4.2).

    Args:
        conn: An open psycopg connection.
        run_id: The `agent_runs` row to drive.
        llm_client: A real or fake `LLMClient` (never imported directly — see
            `agent/llm_client.py`).
        holder: An opaque identifier for this invocation (e.g. a Lambda request id or a
            test-generated token), used as the lease owner.
        max_steps: Hard cap on total steps for this run (NFR-7 cost control).
        lease_seconds: Lease TTL, renewed every iteration.
        similarity_threshold: The "seen this before" cosine similarity floor.
        max_tokens: Converse `maxTokens` cap.
        temperature: Converse `temperature` (0 for determinism, per NFR-7).
        deadline: `time.monotonic()` value the invocation must stop before (e.g. derived
            from a Lambda's remaining time). `None` means no time bound — only `max_steps`
            applies (the default for tests and local dev).
        invoke_continuation: Called with `run_id` when the loop stops due to the TIME
            budget, or a lost lease (H2), without finalizing, so a fresh invocation can
            resume. `None` (the default) means "don't self-invoke" — the caller (e.g. a
            test) checks `LoopOutcome.status` and drives the next invocation itself.
        tool_names: Which `agent.tools.TOOL_SPECS` tool names to actually offer the model
            this run — genuinely narrows the `toolConfig` handed to `llm_client.converse()`,
            not just a hint. `None` (the default, and every pre-existing caller's behavior)
            offers every tool. A restricted set is what lets `chaos/baseline.py`'s no-memory
            comparison arm withhold `search_memory` for real, instead of relying on a fake
            client's own good behavior; `agent/tools.py::execute_tool` also refuses a
            withheld tool the model calls anyway (defense in depth).

    Returns:
        A `LoopOutcome` describing what happened.

    Raises:
        ValueError: `tool_names` names a tool outside `agent.tools.TOOL_SPECS`.
    """
    offered_tools, offered_tool_names = _resolve_offered_tools(tool_names)
    run = run_store.claim_lease(conn, run_id, holder, lease_seconds=lease_seconds)
    if run is None:
        logger.info("agent_loop_lease_not_acquired", run_id=str(run_id), holder=holder)
        return LoopOutcome(status="lease_not_acquired")

    if run.status in TERMINAL_RUN_STATUSES:
        run_store.release_lease(conn, run_id, holder)
        logger.info("agent_loop_already_terminal", run_id=str(run_id), status=run.status)
        return LoopOutcome(status="already_terminal", run=run)

    incident = incident_store.get_incident(conn, run.incident_id)
    if incident is None:
        # A run whose `agent_runs.incident_id` FK target no longer resolves should be
        # unreachable in practice (incidents are never deleted), but this is a data-integrity
        # boundary, not a Bedrock/tool failure — there is no valid incident to checkpoint an
        # `incident_events` row against (the FK would reject it), so this cannot go through
        # the normal `persist_step`-based failure path. It must still never leave the run
        # `running`: best-effort mark it `failed` directly on `agent_runs` (no incident FK
        # involved) and release the lease before returning, exactly like every other
        # unrecoverable-step outcome below — never raise past this function (that would
        # leave `status='running'` with a released lease, ready to repeat the identical
        # crash on the very next invocation).
        logger.error(
            "agent_loop_missing_incident", run_id=str(run_id), incident_id=str(run.incident_id)
        )
        failed_run = run
        try:
            failed_run = run_store.advance_step(
                conn, run_id, step_index=run.step_index, status="failed"
            )
        except Exception:
            logger.exception("agent_loop_missing_incident_mark_failed_failed", run_id=str(run_id))
        run_store.release_lease(conn, run_id, holder)
        return LoopOutcome(status="failed", run=failed_run, final_incident_state=None)

    step_index = run.step_index
    try:
        # FR-2: "On ingestion, an agent process transitions the incident to diagnosing."
        # This is a one-time bootstrap transition on the run's first-ever step, done
        # directly (not via a model tool call, so it happens deterministically) — safe to
        # repeat across resumed invocations since a same-state transition is an idempotent
        # no-op (PLAN.md §3.3).
        if incident.state == "open":
            incident, _changed = incident_store.update_incident_state(
                conn, incident.id, "diagnosing"
            )

        steps = run_step_store.get_run_steps(conn, run_id)
        messages = rebuild_messages(steps, incident)
        system_prompt = build_system_prompt(
            incident, similarity_threshold=similarity_threshold, max_steps=max_steps
        )
    except Exception as exc:  # C1a — genuine infra failure before the loop's first Converse
        return abandon_run_on_error(
            conn,
            run_id=run_id,
            incident_id=incident.id,
            step_index=step_index,
            holder=holder,
            model_input={},
            model_output={},
            exc=exc,
        )

    while step_index < max_steps:
        if deadline is not None and time.monotonic() >= deadline - config.SAFETY_MARGIN_SECONDS:
            logger.info(
                "agent_loop_time_budget_exhausted", run_id=str(run_id), step_index=step_index
            )
            run_store.release_lease(conn, run_id, holder)
            if invoke_continuation is not None:
                invoke_continuation(run_id)
            return LoopOutcome(status="continued", run=run)

        model_input = {"messages": messages}
        try:
            resp = llm_client.converse(
                messages=messages,
                tools=offered_tools,
                system=system_prompt,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        except Exception as exc:  # C1a — the single most likely failure surface in
            # production: a Bedrock `ThrottlingException`, a connect/read timeout, or M8's
            # own `BedrockResponseError` all raise exactly here. Previously UNGUARDED — this
            # is the CRITICAL defect a live repro caught: the exception escaped
            # `run_agent_loop` entirely, leaving the run `status='running'` with its lease
            # already renewed, wedged with no recovery path (no sweeper existed for
            # `status='running' AND locked_until < now()`; see `agent/sweeper.py`, added
            # alongside this fix, for the one orphaning mode this try/except still can't
            # catch — the whole container dying with no Python exception at all).
            return abandon_run_on_error(
                conn,
                run_id=run_id,
                incident_id=incident.id,
                step_index=step_index,
                holder=holder,
                model_input=model_input,
                model_output={},
                exc=exc,
            )
        model_output = {"content": resp.content, "stop_reason": resp.stop_reason}

        # H2 (SECURITY.md §8 robustness review): renew the lease AFTER Converse
        # returns and BEFORE persist_step, not before the (potentially slow) Converse call —
        # renewing before Converse meant a slow call could eat most/all of the lease budget,
        # leaving persist_step's fence to reject a step NO OTHER holder ever contested. This
        # also relies on `renew_lease` now sharing the fence's exact expiry semantics (an
        # expired lease is lost, not silently renewable — see `memory/run_store.py`).
        if not run_store.renew_lease(conn, run_id, holder, lease_seconds=lease_seconds):
            return lease_lost_outcome(
                run=run,
                run_id=run_id,
                step_index=step_index,
                invoke_continuation=invoke_continuation,
            )

        if not resp.tool_uses:
            # end_turn without a terminal tool call -> finalize with the model's own text.
            descriptor = WriteDescriptor(
                kind="event",
                event_type="agent_message",
                payload={"kind": "final_text", "text": resp.text},
            )
            try:
                persisted = persist_step(
                    conn,
                    run_id=run_id,
                    incident_id=incident.id,
                    step_index=step_index,
                    holder=holder,
                    model_input=model_input,
                    model_output=model_output,
                    tool_name=None,
                    tool_input=None,
                    tool_result=None,
                    descriptors=[descriptor],
                    next_status="completed",
                )
            except run_store.LeaseLostError:
                return lease_lost_outcome(
                    run=run,
                    run_id=run_id,
                    step_index=step_index,
                    invoke_continuation=invoke_continuation,
                )
            except Exception as exc:  # C1a — genuine infra failure committing this step
                return abandon_run_on_error(
                    conn,
                    run_id=run_id,
                    incident_id=incident.id,
                    step_index=step_index,
                    holder=holder,
                    model_input=model_input,
                    model_output=model_output,
                    exc=exc,
                )
            run_store.release_lease(conn, run_id, holder)
            logger.info("agent_loop_finalized_end_turn", run_id=str(run_id))
            return LoopOutcome(status="finalized", run=persisted.run, final_incident_state=None)

        try:
            executed = [
                (
                    block,
                    *execute_tool(
                        conn,
                        incident_id=incident.id,
                        tool_name=block.name,
                        tool_input=block.input,
                        llm_client=llm_client,
                        similarity_threshold=similarity_threshold,
                        allowed_tool_names=offered_tool_names,
                    ),
                )
                for block in resp.tool_uses
            ]
        except Exception as exc:  # C1a — e.g. a DB/embed failure inside execute_tool itself
            return abandon_run_on_error(
                conn,
                run_id=run_id,
                incident_id=incident.id,
                step_index=step_index,
                holder=holder,
                model_input=model_input,
                model_output=model_output,
                exc=exc,
            )

        tool_results = [result for _block, result, _descriptor in executed]
        descriptors = [descriptor for _block, _result, descriptor in executed]
        tool_name = ",".join(block.name for block, _r, _d in executed)
        tool_input_list = [block.input for block, _r, _d in executed]

        terminal_descriptor = next(
            (d for d in descriptors if d.kind == "state_change" and d.terminal), None
        )
        next_status = _next_status_for(terminal_descriptor) if terminal_descriptor else "running"

        try:
            persisted, state_conflict = persist_step_or_state_conflict(
                conn,
                run_id=run_id,
                incident_id=incident.id,
                step_index=step_index,
                holder=holder,
                model_input=model_input,
                model_output=model_output,
                tool_name=tool_name,
                tool_input=tool_input_list,
                tool_result=tool_results,
                descriptors=descriptors,
                next_status=next_status,
            )
        except run_store.LeaseLostError:
            return lease_lost_outcome(
                run=run,
                run_id=run_id,
                step_index=step_index,
                invoke_continuation=invoke_continuation,
            )
        except Exception as exc:  # C1a — genuine infra failure committing this step
            return abandon_run_on_error(
                conn,
                run_id=run_id,
                incident_id=incident.id,
                step_index=step_index,
                holder=holder,
                model_input=model_input,
                model_output=model_output,
                exc=exc,
            )
        run = persisted.run
        messages = [
            *messages,
            assistant_message(resp),
            tool_result_message(resp.content, tool_results),
        ]

        if state_conflict:
            # C1c: the model's proposed transition lost to a concurrent human action — the
            # run is done (gracefully), but NOT via the model's own attempted target state.
            run_store.release_lease(conn, run_id, holder)
            final_incident = incident_store.get_incident(conn, incident.id)
            logger.info(
                "agent_loop_finalized_state_conflict", run_id=str(run_id), step_index=step_index
            )
            return LoopOutcome(
                status="finalized",
                run=run,
                final_incident_state=final_incident.state if final_incident else None,
            )

        if terminal_descriptor:
            run_store.release_lease(conn, run_id, holder)
            logger.info(
                "agent_loop_finalized",
                run_id=str(run_id),
                status=next_status,
                target_state=terminal_descriptor.target_state,
            )
            return LoopOutcome(
                status="finalized", run=run, final_incident_state=terminal_descriptor.target_state
            )
        step_index += 1

    # Total step budget exhausted without a terminal tool call — a cost-control safety
    # valve (NFR-7), not a "keep self-invoking forever" signal (see module docstring).
    exhaustion_descriptor = WriteDescriptor(
        kind="event",
        event_type="agent_message",
        payload={"kind": "max_steps_exceeded", "max_steps": max_steps},
    )
    try:
        persisted = persist_step(
            conn,
            run_id=run_id,
            incident_id=incident.id,
            step_index=step_index,
            holder=holder,
            model_input={"messages": messages},
            model_output={"content": [], "stop_reason": "max_steps_exceeded"},
            tool_name=None,
            tool_input=None,
            tool_result=None,
            descriptors=[exhaustion_descriptor],
            next_status="failed",
        )
    except run_store.LeaseLostError:
        return lease_lost_outcome(
            run=run, run_id=run_id, step_index=step_index, invoke_continuation=invoke_continuation
        )
    except Exception as exc:  # C1a
        return abandon_run_on_error(
            conn,
            run_id=run_id,
            incident_id=incident.id,
            step_index=step_index,
            holder=holder,
            model_input={"messages": messages},
            model_output={"content": [], "stop_reason": "max_steps_exceeded"},
            exc=exc,
        )
    run_store.release_lease(conn, run_id, holder)
    logger.warning("agent_loop_max_steps_exceeded", run_id=str(run_id), max_steps=max_steps)
    return LoopOutcome(status="finalized", run=persisted.run, final_incident_state=None)


__all__ = ["TERMINAL_RUN_STATUSES", "LoopOutcome", "run_agent_loop"]
