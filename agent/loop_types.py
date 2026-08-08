"""`LoopOutcome`, split into its own module so both `agent/loop.py` and
`agent/loop_recovery.py` can depend on it without a circular import.

`agent/loop.py` re-exports `LoopOutcome` (`from agent.loop import LoopOutcome` keeps
working) — this is purely an internal file split, not a public interface change.
"""

from __future__ import annotations

from dataclasses import dataclass

from memory.models import AgentRun


@dataclass(frozen=True, slots=True)
class LoopOutcome:
    """What happened during one `run_agent_loop` invocation."""

    # lease_not_acquired | already_terminal | finalized | continued | lease_lost | failed
    status: str
    # "lease_lost" covers two distinct detections of the same underlying condition
    # (docs/COCKROACHDB_REVIEW.md §5/H2): `renew_lease` returning False *after* the Converse
    # call returns, and `persist.LeaseLostError` raised by the fenced `advance_step_cur`
    # UPDATE *while* committing a step whose lease expired mid-flight. "failed" (C1) is a
    # DIFFERENT condition — a non-lease exception during a step, always checkpointed with a
    # `failed` run status and the lease released before this is returned.
    run: AgentRun | None = None
    final_incident_state: str | None = None


__all__ = ["LoopOutcome"]
