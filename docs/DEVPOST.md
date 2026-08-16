# DejaView — Devpost Submission Draft

Answers structured against the CockroachDB x AWS "Build with Agentic Memory" hackathon
submission form. Repo URL / live demo URL / video URL are left as placeholders for the user
to fill in after publishing — not filled in here.

- **Repo URL:** https://github.com/SebAustin/dejaview
- **Live demo URL:** `https://dyiwxvgdxjec3.cloudfront.net` — the dashboard in demo mode (in-memory fixtures, visible DEMO badge, no backend). The full stack is prepared but not deployed; see "What's next".
- **Video URL:** (paste after uploading launch/dejaview-demo-narrated.mp4 to YouTube/Vimeo)

---

## Project name

**DejaView**

## Elevator pitch

An on-call triage copilot that answers "have we seen this before, and what fixed it?" — with
evidence. CockroachDB isn't a logging sink bolted on after the fact; it's the substrate the
agent reasons over (a real distributed vector index over past incidents) *and* the substrate
that makes the agent itself resumable — a killed triage run picks up exactly where it left
off, from CockroachDB, not from scratch.

## The problem

Incident knowledge is tribal and ephemeral. The same class of incident — a connection pool
exhausted, a cert expiring, a memory leak — recurs across weeks or months, but the fix that
worked last time lives in someone's memory, a Slack thread, or a stale postmortem, not in a
system the on-call engineer can query at 3am. Responders re-derive diagnoses a teammate
already solved.

## The solution

When a new incident fires, DejaView embeds it (AWS Bedrock Titan Embed v2), runs a
**distributed cosine-similarity vector search over CockroachDB** for the most similar past
incidents and resolutions, and proposes a diagnosis and remediation that **explicitly cites**
the prior incident and its similarity score — never a bare assertion. If a human confirms or
resolves the incident, that resolution is immediately embedded and written back into the same
memory table, so the very next similar incident can recall it. The loop closes: every
resolution makes the next triage smarter.

Separately, the agent's own execution is durable in the same database: every step of its
tool-use loop (Bedrock Converse) commits a checkpoint atomically — model input/output, tool
call, tool result, any resulting event or state change — keyed by `(run_id, step_index)`. If
the process dies mid-triage, the next invocation rebuilds the exact conversation from
CockroachDB and continues, guarded by a run lease so an at-least-once redelivery can't double
the work or double the Bedrock spend.

## How it works

1. **Ingest** (`POST /incidents`) validates the incident, creates it in state `open`, and
   asynchronously kicks off the agent loop.
2. **Triage loop** (`agent/loop.py`) transitions the incident to `diagnosing`, then runs a
   bounded Bedrock Converse tool-use loop: `search_memory` (embed the incident, vector-recall
   the top-K similar memories with cosine similarity scores), `propose_diagnosis`,
   `propose_remediation` (both required to cite the memory ids they're grounded in), and
   `mark_state` (transitions to `awaiting_human`, `mitigated`, or `failed` — never directly
   to `resolved`; the agent proposes, it does not auto-remediate).
3. **Dashboard** (`web/`) polls the API and shows the incident board plus, per incident, the
   reasoning timeline and a "Recalled Memories" panel with similarity scores — the evidence
   is always visible, never hidden behind a bare claim.
4. **Human resolution** (`POST /incidents/{id}/resolve`) records the fix and embeds it as a
   new procedural memory, closing the loop for the next incident.

## Does memory actually help? A real, automated baseline

Rather than just asserting that citing memory produces a better diagnosis, we built a harness
that measures it: `chaos/baseline.py` (`make baseline`) runs the **exact same incident**
through the real agent loop twice against the **same** seeded CockroachDB — once with
`search_memory` offered, once with it genuinely withheld from the model's Converse
`toolConfig`. The withholding is real, not cosmetic: `agent.loop.run_agent_loop` takes a
`tool_names` parameter that narrows the tool schemas actually sent to the model, so the
no-memory arm's model literally cannot see that the tool exists — as defense in depth,
`agent.tools.execute_tool` also rejects a withheld tool the model calls anyway with an error
result rather than a crash.

A real, captured local run (deterministic fake LLM clients — no AWS cost):

| | memory arm | no-memory arm |
|---|---|---|
| cited a prior incident | **yes** | no |
| top similarity | **0.9683** | n/a |
| `search_memory` called | yes | no |
| steps taken | 4 | 3 |
| tokens (in/out) | 400/200 | 300/150 |
| final incident state | `awaiting_human` | `awaiting_human` |

The memory arm's remediation quotes the historical fix almost verbatim ("Apply the same fix
as before: raised max_connections from 100 to 400 ... added a circuit breaker..."); the
no-memory arm falls back to a generic triage playbook with no citation, because it genuinely
has nothing to cite. `tests/e2e/test_baseline_comparison.py` asserts this qualitatively as
part of the CI-gated test suite (including that repeated runs against the same,
idempotently-reseeded database stay stable) — this isn't a one-off demo number, it's a
regression-tested claim.

## Which CockroachDB tools we used, and how

Honest accounting — **2 of the 4 targeted tools made it into the shipped system**:

- **Distributed Vector Indexing — genuinely used, in the production path, verified.**
  `memory/schema.sql` defines `CREATE VECTOR INDEX memories_embedding_cos_idx ON
  dejaview.memories (embedding vector_cosine_ops)`; every triage's `search_memory` tool call
  runs a single `ORDER BY` on the cosine-distance operator with a `LIMIT` against it. We verified with `EXPLAIN` (not just
  correctness) that the planner actually uses the index — a genuine gotcha we hit along the
  way: a plain `CREATE VECTOR INDEX` with no opclass silently defaults to an L2 index and
  **full-scans** a cosine query even though the returned similarity values are still correct.
  See "Challenges" below and `docs/adr/0004-vector-cosine-ops-opclass.md`. A verified local
  demo run recalled a seeded precedent at **96.83% cosine similarity** in **3.089ms**
  (`recall_latency_ms`, wall-clock around the recall query).
- **Agent Skills Repo — genuinely used, substantive.** We used the `cockroachdb-developer`
  Agent Skill to review our real `memory/schema.sql`, `memory/retry.py`,
  `memory/connection.py`, `memory/vector_store.py`, and `agent/persist.py` — not a rubber
  stamp: the review spun up a local cluster, applied our actual schema, and reproduced 6
  findings with live `EXPLAIN` output (a missing index causing a full scan on the unfiltered
  incident list, a lease-fencing gap under concurrent Lambda invocation, a filtered-recall
  index-usage gotcha, plus 3 lower-priority items — none CRITICAL/HIGH). Full writeup:
  `docs/COCKROACHDB_REVIEW.md`.
- **`ccloud` CLI — not used.** `ccloud` was installed locally but never authenticated during
  this build; no CockroachDB Cloud cluster was ever provisioned or connected to. All
  verification (schema, index, recall, resumability, the 348-test suite) ran against a local
  single-node `cockroach` binary. Cloud provisioning is prepared as SQL
  (`infra/grants.sql`, a least-privilege-grants script meant to be run once a cluster exists)
  but pending the account access needed to actually create one.
- **Managed MCP Server — not used.** No MCP configuration exists in this repo; we did not use
  a CockroachDB MCP server for schema inspection during development.

We'd rather report 2-of-4 honestly than pad the count — both we claim are real, checkable, and
independently reproducible (`EXPLAIN` on the recall query; the review's own reproduced output).

## Which AWS services we used, and how

- **Bedrock — Titan Embed Text v2** (`amazon.titan-embed-text-v2:0`): live-verified, embeds
  every incident description and every resolution into 1024-dim normalized vectors. Worked
  throughout the build with no access blocker.
- **Bedrock — Claude Sonnet 4.6 (Converse, tool use)**: fully built and wired
  (`agent/bedrock_client.py`, using the required `us.` cross-region inference-profile prefix
  — the bare model id fails with "on-demand throughput isn't supported"), but **Anthropic
  model access on our AWS account was blocked pending an AWS "use case details" form for the
  duration of this build.** Every test, and every `make demo-local` run, instead uses a
  deterministic fake client with the identical tool-calling contract — same code path, no
  network calls, fully reproducible, zero cost. `scripts/smoke_bedrock.py` distinguishes this
  specific pending-access condition from a real failure and reports it plainly rather than
  masking it.
- **Lambda** (prepared, not deployed): two functions defined in `infra/template.yaml` — a
  public ingest+read API behind a Function URL, and an async, self-re-invoking triage agent.
  Template validated with `sam validate --lint`.
- **S3 + CloudFront** (prepared, not deployed): OAC-restricted bucket (no public bucket
  policy), CloudFront with a locked-down CSP and security headers, for the static dashboard.
- **SSM Parameter Store** (prepared, not deployed): DSN and API key resolved via
  CloudFormation `resolve:ssm-secure` dynamic references — never literal in the template.
- **AWS Budgets** (prepared, not deployed): a monthly cost alarm at $10 with actual/forecasted
  notifications.

## Tech stack

Python 3.13, `psycopg[binary]` 3, `boto3`, Pydantic, `aws-lambda-powertools`, `uv`;
CockroachDB (local single-node for dev/CI); AWS Bedrock (Titan Embed v2, Claude Sonnet 4.6);
React 19 + Vite + TypeScript (`web/`); `pytest`/`pytest-cov` + `vitest`; GitHub Actions CI;
AWS SAM for the (not-yet-deployed) infrastructure.

## Challenges we faced

1. **The `vector_cosine_ops` opclass trap.** `CREATE VECTOR INDEX` with no opclass silently
   builds an L2 index; cosine queries against it still return correct values but full-scan
   instead of using the index — invisible unless you check `EXPLAIN`. Caught this in M1 by
   probing locally *before* trusting the DDL, not by assuming the naive form was fine. See
   `docs/adr/0004-vector-cosine-ops-opclass.md`.
2. **The Bedrock `us.` inference-profile prefix.** `anthropic.claude-sonnet-4-6` (bare model
   id) fails with "on-demand throughput isn't supported" — the working id is
   `us.anthropic.claude-sonnet-4-6` (a cross-region inference profile). Non-obvious, and easy
   to burn a debugging session on if you assume the model catalog listing is the invocable id.
3. **Anthropic model access blocked mid-build.** Our AWS account's Claude access sat pending
   an AWS "use case details" form review for the whole build. Rather than block on that, we
   ordered the build so every milestone through the full test suite runs on a deterministic
   fake LLM client with the identical tool-calling contract as the real one — meaning the
   agent loop, resumability, concurrency, and vector recall are all independently verified
   without ever depending on Claude access being live. Titan (embeddings) was unaffected
   throughout.
4. **Resumability design complexity.** Getting "kill the process mid-loop, resume correctly,
   and never double-call the model on redelivery" right required three things working
   together, not one: an atomic per-step checkpoint transaction, idempotency keys on every
   write a replayed step could re-issue, and a run lease independent of the checkpoint
   mechanism (a crash *before* a checkpoint commits looks different from a duplicate
   *invocation* of an already-checkpointed step, and conflating the two either loses work or
   double-spends). Verified directly by `tests/integration/test_resumability.py` and
   `tests/integration/test_concurrent_delivery.py`, not just asserted in prose.
5. **The "wedged run" bug class.** The first version of the loop only handled *lease-lost*
   failures gracefully — anything else (a genuine Bedrock/DB error, a malformed model
   response) propagated as a bare exception. That left the run in `status='running'` forever:
   the lease was still held, so nothing could reclaim it, and Lambda's async-invoke retry
   would faithfully replay the *identical deterministic crash* up to 3 times before giving up
   silently. Fixing it required guarding the whole per-step body, committing a terminal
   `failed` checkpoint on any non-lease exception, and pairing that with a Lambda-side fix
   (`MaximumRetryAttempts: 1` + a DLQ + an EventBridge-scheduled orphan sweeper) so a genuinely
   unrecoverable failure surfaces as a CloudWatch alarm instead of vanishing, and a container
   that dies with no exception at all — an OOM kill, a hard timeout — still gets reclaimed. The human-facing side of the same fix is
   `POST /incidents/{id}/abandon` — an escape hatch for the residual case where a person, not
   the system, needs to close out a triage nobody is finishing.
6. **A parallel-tool-use event collision.** The model can request more than one tool call in a
   single turn. `incident_events`'s idempotency key was `(run_id, step_index, event_type)` —
   correct for "one event per type per step" but silently wrong for "two tool calls of the
   *same* type in one step": the second insert hit `ON CONFLICT DO NOTHING` and was dropped.
   Concretely, a run that legitimately produced a remediation could have that event vanish,
   leaving the dashboard's "Apply Suggested Fix" button 409ing forever with no record of why.
   The fix was a per-step `ordinal` column added to the key — small in diff size, but the kind
   of bug that's invisible in single-tool-call testing and only shows up under real
   parallel-tool-use load.
7. **Fix text doesn't rank on symptom similarity — a genuine retrieval insight, not just a
   bug.** `search_memory`'s highest-similarity match is very often an *episodic* memory (what
   an incident looked like) rather than a *procedural* one (what actually fixed it) — a
   chaos-fired incident routinely comes back a near-exact symptom-text twin of its own seeded
   episodic anchor (similarity ~1.00), even when the real fix is sitting right next to it in
   the same result window. Grounding a remediation on the top match's raw content produced a
   "fix" that just restated the symptom back at the user. The retrieval system was working
   correctly — cosine similarity on incident *descriptions* naturally favors other incident
   *descriptions*, not their linked fixes. The resolution wasn't a smarter query; it was a
   selection policy layered on top of an honest recall (`agent/memory_selection.py::
   best_procedural_fix`): given the matches `search_memory` already returned, find the
   procedural memory sharing the top match's `source_incident_id`, and refuse to fall back to
   quoting the episodic match as if it were a fix. Both `agent/fake_client.py`'s demo autopilot
   and `chaos/baseline.py`'s memory-arm client share this one selection policy so it can't drift
   between the demo path and the measured baseline. Compounding this, `chaos.seed.seed_database`
   originally wasn't idempotent, so repeated runs against an already-seeded database could
   accumulate near-duplicate anchor incidents and push the real fix's memory row out of the
   top-`k` recall window entirely — fixed by making re-seeding replace the corpus 1:1 instead of
   appending to it.

## What's next / what we'd build with more time

- Finish cloud provisioning: a real CockroachDB Cloud cluster, `infra/grants.sql` applied for
  the least-privilege runtime SQL user, and `sam deploy` executed end-to-end — the SAM
  template is prepared and validated, this is execution, not design work.
- Get Anthropic model access approved and re-run `make smoke-bedrock` / the full demo against
  live Claude, to replace the deterministic fake client on stage.
- Actually use the `ccloud` CLI and a CockroachDB MCP server for schema inspection during a
  follow-up iteration — planned in `PLAN.md` §6 but honestly not reached in this build (the
  Agent Skills Repo, the other planned CockroachDB tool, *was* used — see above).
- Apply the 3 remaining actionable findings from `docs/COCKROACHDB_REVIEW.md`'s LOW tier (no FK
  on `resolutions.memory_id`, SQLSTATE 40003 not retried, no efficient metadata-filtered vector
  path) — the 3 higher-priority ones from that review (the missing `(created_at DESC)` index, a
  `statement_timeout`/`idle_in_transaction_session_timeout`, and the lease-fencing gap in
  `agent/persist.py`) are already applied and verified, as is the entire separate robustness
  review (1 Critical + 4 High + 4 Medium + 1 Low — see `SECURITY.md` §8).
- Bound `metadata` size on ingest (`SECURITY.md` F6) and tighten `CORS_ALLOWED_ORIGIN`'s local
  dev default away from `*` (F4, already resolved automatically at deploy time via the SAM
  template).
- Apply the least-privilege CockroachDB SQL user (`infra/grants.sql`, F2) to a live cluster —
  the one remaining deploy-gate MUST-DO; prepared and scripted, blocked on cloud provisioning.
