# ADR-0005: Non-lease step failures commit a terminal checkpoint (Lambda retries once)

> **Superseded in part — read the [Amendment](#amendment-2026-08-10--retries-0--1-and-the-sweeper-now-exists) at the bottom before acting on this ADR.**
> The core decision (a non-lease failure commits a *terminal* checkpoint rather than replaying
> forever) still stands. Two details below are historical and no longer describe the system:
> the Decision's `MaximumRetryAttempts: 0` is now **`1`**, and the Context's "no sweeper exists"
> is no longer true (`agent/sweeper.py` + a scheduled `SweeperFunction` now exist). The original
> title claimed "the Lambda never retries"; that is why it has been retitled.

## Context

`agent/loop.py`'s original failure handling only had a real answer for one failure mode: a
*lost lease* (a slow Bedrock call, a competing invocation). Any other exception during a step
— a genuine Bedrock/DB error, or a malformed model response that slipped past validation —
simply propagated out of `run_agent_loop` uncaught. That left `agent_runs.status='running'`
with the lease still held: nothing could reclaim it (no sweeper exists for
`status='running' AND locked_until < now()`), and because `AgentFunction` had no
`EventInvokeConfig`, it inherited Lambda's async-invoke default of 2 retries with no DLQ —
so a *deterministic* crash (the same bad model response, the same DB error) replayed up to 3
times, burning real Bedrock spend on a run that was never going to succeed, then vanished
into a CloudWatch log line with no operator signal at all.

## Decision

Two changes, applied together (a robustness review pass — `SECURITY.md` §8, findings
C1/H2/H4):

1. **The per-step body is exception-guarded end to end** (`agent/loop.py`,
   `agent/loop_recovery.py`). A non-lease exception commits a terminal `failed` checkpoint
   describing the error and releases the lease (`abandon_run_on_error`) — the run always comes
   out of a failed step either `failed` (checkpointed) or lease-free (if even the failure
   checkpoint didn't land), never silently `running`. A lease-lost detection (a failed
   `renew_lease`, or a `LeaseLostError` from the commit fence) always calls
   `invoke_continuation`, so a fresh invocation reclaims or exits cleanly instead of orphaning
   the run.
2. **The Lambda stops retrying a checkpointed failure.** `AgentFunction`'s
   `EventInvokeConfig.MaximumRetryAttempts: 0`, paired with an SQS dead-letter queue and a
   CloudWatch depth alarm (→ SNS) on the failure destination. A checkpointed `failed` run
   gains nothing from a blind async retry — the failure is already terminal, not transient —
   so the retry budget is better spent as zero, with every failure surfacing as a queue
   message an operator can inspect instead of a silent, repeated, cost-incurring replay.

## Consequences

**Positive:**
- A run can no longer get permanently stuck in `running` from a non-lease failure — verified
  at the loop level (`tests/integration/test_agent_loop_robustness.py`,
  `tests/unit/test_agent_loop_robustness` surface covered by `a0b2f20`).
- Cost is bounded on a third axis (alongside `MAX_STEPS` and the time-budget continuation):
  a deterministic crash costs exactly 1 Bedrock call, not up to 3.
- Every unrecoverable failure is now observable (DLQ + alarm) instead of silent — closing a
  real operational blind spot for a system with no other dashboarding (`REQUIREMENTS.md`
  Non-goals correctly scope out a full observability stack, but "totally silent failure" was
  never an intended trade-off of that scoping decision).
- `POST /incidents/{id}/abandon` (H5) is the deliberate human-facing complement: even with
  all of the above, there remains one residual case only a person can resolve — a triage
  nobody is finishing, not a system failure at all. See [runbook.md](../runbook.md) §4.1.

**Negative / accepted trade-offs:**
- Zero retries means a *transient* infrastructure blip (a momentary Bedrock throttle, a
  fleeting DB connectivity issue) also fails the run on the first occurrence rather than
  self-healing via Lambda's retry — accepted because `agent/bedrock_client.py` already has its
  own small bounded retry budget at the HTTP-client layer (M8) for exactly that class of
  blip, so what reaches `run_agent_loop` as an exception is already past that filter.
- A message landing in the DLQ requires a human to look at it — there is no automated
  remediation. Acceptable for a hackathon-scale demo; a production system might add a
  scheduled re-driver for a specific, known-safe subset of DLQ failures.

---

## Amendment (2026-08-10) — retries `0` → `1`, and the sweeper now exists

Two premises of the decision above have since changed. The core decision (a non-lease failure
commits a *terminal* checkpoint rather than replaying forever) stands; these two details do not.

1. **`MaximumRetryAttempts` is now `1`, not `0`.** The original rationale — "a checkpointed
   `failed` run gains nothing from a blind async retry" — is right about the *common* case but
   wrong about the double-failure case: if the failure-checkpoint commit itself doesn't land
   (CockroachDB transiently unreachable), retries `0` leaves the run `running` with no second
   chance. One retry is close to free, because `run_agent_loop` exits on a terminal run status
   *before* calling Bedrock — so retrying an already-checkpointed run costs one invocation and
   **zero model spend**, while genuinely rescuing the case where the checkpoint was lost.
   The "a deterministic crash costs exactly 1 Bedrock call" consequence above still holds.

2. **"No sweeper exists" is no longer true.** The Context cites the absence of a sweeper for
   `status='running' AND locked_until < now()` as part of why the in-process guard had to carry
   the whole burden. `agent/sweeper.py` + `SweeperFunction` (EventBridge-scheduled) now close
   the one gap no in-process guard can cover: a container dying with *no Python exception at
   all* — an OOM kill, a hard Lambda timeout, a deploy interrupt. It only ever hands an
   already-lease-expired `run_id` to the ordinary continuation/`claim_lease` path, so it cannot
   race a live container.

Net: the system now has three layers — in-process terminal checkpointing (this ADR), one cheap
Lambda-level retry, and a scheduled sweeper for exception-less deaths.
