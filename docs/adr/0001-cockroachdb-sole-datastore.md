# ADR-0001: CockroachDB as the sole persistent datastore

## Context

DejaView needs two kinds of durable state: (1) semantic memory — past incidents and their
resolutions, queried by similarity — and (2) the agent's own execution state, so a killed
Lambda invocation can resume triage instead of restarting. The hackathon theme is "agentic
memory," and the judging criteria weight "agentic memory design" and "technical
implementation" of CockroachDB specifically. A conventional design would reach for a vector
DB (Pinecone, pgvector-on-RDS) for (1) and a cache/queue (Redis, DynamoDB, SQS) for (2).

## Decision

Use CockroachDB for both. `memories.embedding VECTOR(1024)` with a `vector_cosine_ops` index
serves semantic recall; `agent_runs` + `agent_run_steps` serve as the checkpoint substrate
for the resumable loop. No auxiliary cache, queue, or second database exists anywhere in the
system — `memory/` is the only package that touches SQL, and it's the only stateful
dependency `api/` and `agent/` have.

## Consequences

**Positive:**
- One system to reason about, back up, and secure — no cross-store consistency problem
  between "what the agent knows" and "what the agent has done."
- The resumability guarantee is exactly as strong as CockroachDB's own durability guarantee
  (SERIALIZABLE transactions, `40001`-retry helper shared by every write path) — not
  weakened by a separate at-least-once queue with its own failure modes.
- Directly demonstrates the hackathon's stated theme on the agent's own execution, not just
  its knowledge: "agents need memory that never goes down," shown by killing and resuming a
  triage run against the same database that also serves the vector recall.

**Negative / accepted trade-offs:**
- No sub-millisecond in-memory cache tier for hot recall queries. Acceptable at the
  hackathon's incident volume (a few hundred memories) — the verified local recall latency is
  single-digit milliseconds (~3ms observed), well within budget for a synchronous tool call
  inside an agent loop step.
- No message queue for the *primary* async agent invocation — Lambda's native async `Invoke`
  (event) plays that role, with CockroachDB providing the idempotency/lease layer
  (`agent_runs.locked_by`) that a queue's visibility-timeout mechanism would otherwise
  provide. (A later robustness pass did add one small, deliberately narrow SQS queue — not for
  the primary invocation path, but as `AgentFunction`'s async-invoke *failure destination*
  (`infra/template.yaml`'s `AgentFunctionDlq`, ADR-0005) — an observability/forensics backstop
  for unrecoverable failures, not a replacement for CockroachDB's own idempotency mechanism.)
- CockroachDB serverless free-tier connection limits become the binding constraint under
  load; mitigated by one connection per warm Lambda container (no pool) plus reserved
  concurrency caps (see `docs/ARCHITECTURE.md` §4).
