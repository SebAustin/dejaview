# ADR-0002: Step-checkpointed, self-re-invoking agent loop

## Context

The agent loop runs as an async-invoked Lambda calling Bedrock Converse in a bounded
tool-use loop. Lambda's async (`Event`) invocation is at-least-once, and any single
invocation is capped at 15 minutes. Two failure modes need a real answer, not a hand-wave:
(a) the container is killed mid-loop (crash, timeout, redeploy) — does triage restart from
scratch, burning tokens and losing partial reasoning? (b) the same invocation is delivered
twice — does the agent call Bedrock twice for the same run, silently duplicating diagnosis
events or double-charging?

## Decision

Every loop iteration commits **one atomic transaction** (`agent/persist.py::persist_step`)
containing: the `agent_run_steps` checkpoint row (exact model input/output, tool
name/input/result), any `incident_events` write the tool call implies, and any
`incidents.state` transition — keyed by `(run_id, step_index)`. On (re)start, the loop
**rebuilds its entire Converse message history from `agent_run_steps`**, never from
in-memory state (`agent/messages.py::rebuild_messages`). A **run lease**
(`agent_runs.locked_by` / `locked_until`, claimed via a conditional `UPDATE ... RETURNING`)
means a concurrent second delivery of the same `run_id` finds the lease held and exits
immediately — it never reaches Bedrock. If the loop runs out of its time budget before
finishing, it releases the lease and asks to be re-invoked (`invoke_continuation`) rather than
looping forever; running out of its *step* budget (`MAX_STEPS`) instead marks the run
`failed` — a cost-control safety valve, not a "keep retrying" signal (see the docstring in
`agent/loop.py`).

Event writes are additionally keyed `UNIQUE (run_id, step_index, event_type, ordinal)` with
`ON CONFLICT DO NOTHING`, and a `mark_state` transition whose target equals the current state
is defined as an idempotent no-op — so replaying step *k* after a crash never produces a
duplicate event or an invalid-transition error. (The `ordinal` column was added by a later
robustness pass — see `SECURITY.md` §8, finding H3 — after the original 3-column key was found
to silently drop the *second* same-type event emitted within one parallel-tool-use turn; the
idempotent-replay property this ADR describes was never wrong, just under-keyed for that one
case.)

## Consequences

**Positive:**
- Verified directly: `tests/integration/test_resumability.py` injects a fault mid-run and
  asserts steps `0..k-1` are untouched on resume, no duplicate events, no repeated model
  calls. `tests/integration/test_concurrent_delivery.py` fires two invocations for the same
  `run_id` simultaneously and asserts the Bedrock-equivalent client is called the expected
  number of times, not doubled.
- The agent's state is genuinely durable in the same sense a database transaction is —
  "either the whole step happened or none of it did" — not just "we log progress and hope."
- Cost is bounded on both axes independently: `MAX_STEPS` bounds token spend per run;
  the time-budget continuation path bounds wall-clock Lambda cost without bounding correctness
  (a slow run still finishes, just across more than one invocation).

**Negative / accepted trade-offs:**
- Every step pays a full transactional round-trip to CockroachDB before the loop can
  proceed — no batching of writes across steps. For `MAX_STEPS=8` this is a small, bounded
  cost; it would not scale to a much longer-running agent loop without rethinking the
  checkpoint granularity.
- Rebuilding message history from checkpoints on every cold start re-serializes/deserializes
  the full conversation so far, rather than keeping a warm in-memory cache — deliberate,
  since "CockroachDB is the only source of truth for agent state" is the property being
  demonstrated, not an implementation detail to optimize away.
- The lease has a fixed TTL (`LEASE_DURATION_SECONDS`, renewed each iteration); a holder that
  dies without releasing it blocks resumption until the lease expires. Acceptable for a
  demo-scale system; a production system might want an explicit "force-reclaim" operator path.
