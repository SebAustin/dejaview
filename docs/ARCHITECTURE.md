# DejaView — Architecture

Source of truth for scope and rationale is `PLAN.md`; this document is the tighter,
code-verified summary. Where this doc and `PLAN.md` disagree on what's actually built, this
doc wins (`PLAN.md` is the original design plan, not a changelog).

## 1. Components

| Component | Runtime | Responsibility |
|---|---|---|
| `api/` | Lambda-shaped handler (`api/app.py`), also runnable locally (`api/local_server.py`) | Routes ingest/read/human-action requests (`api/router.py`); auth, validation, the daily-invocation ceiling, and kicking off the agent loop async. Never calls Bedrock itself except one embed on human `resolve`. |
| `agent/` | Lambda-shaped handler (`agent/handler.py`) | The step-checkpointed Bedrock Converse tool-use loop (`agent/loop.py`). Embeds the incident, recalls memory, proposes diagnosis/remediation, drives the incident state machine. |
| `memory/` | Shared Python package, imported by both `api/` and `agent/` | The *only* code that touches SQL: connection/retry helpers, `schema.sql`, per-table store modules, the vector store (embed + recall). |
| `web/` | Static React + Vite + TypeScript SPA | Incident board + detail view with the reasoning timeline and the recalled-memories panel with scores. Polls the API (no websockets — see §4). |
| `chaos/` | Local Python CLI | 6 incident scenario classes, a seed script for a believable history, and the scripted SC-1 "resolve A → fire similar B → agent cites A" demo sequence. |
| `infra/` | AWS SAM template + a SQL grants script | Prepared (validated with `sam validate --lint`), **not yet deployed** — see the [runbook](runbook.md). |

## 2. Data flow

```mermaid
sequenceDiagram
    participant C as chaos/ CLI or dashboard
    participant API as api/ (ingest+read)
    participant AG as agent/ (triage loop)
    participant DB as CockroachDB (dejaview.*)
    participant BR as Bedrock (Titan / Claude)

    C->>API: POST /incidents
    API->>DB: INSERT incidents(state=open), agent_runs, incident_events(ingest)
    API-->>C: 201 {incident_id, run_id}
    API->>AG: async invoke(run_id)

    AG->>DB: claim_lease(run_id)
    AG->>DB: incidents.state open -> diagnosing
    loop up to MAX_STEPS Converse round-trips
        AG->>BR: Converse (tools: search_memory, get_incident, ...)
        BR-->>AG: tool_use(search_memory, query_text)
        AG->>BR: Titan embed(query_text)
        AG->>DB: recall: ORDER BY embedding <=> $1 LIMIT k (vector index scan)
        DB-->>AG: matches + cosine similarity
        AG->>DB: persist_step() -- one txn: agent_run_steps + incident_events + state, atomic
    end
    AG->>DB: mark_state -> awaiting_human (terminal for this run)

    C->>API: GET /incidents/{id}
    API->>DB: SELECT incident, events, latest run + steps
    API-->>C: incident + memory_matches + diagnosis + recall_latency_ms

    C->>API: POST /incidents/{id}/resolve (human)
    API->>BR: Titan embed(resolution_text)
    API->>DB: INSERT memories(kind=procedural), resolutions, incidents.state=resolved
    Note over DB: This resolution is now immediately recallable by future incidents.
```

**Why this is a closed loop, not just a pipeline:** the last step (`resolve`) writes back into
the same `memories` table the first step (`search_memory`) reads from. Every resolved incident
makes the next triage smarter — that's the "agentic memory" claim made concrete, not just a
tagline.

## 3. Component diagram

```mermaid
flowchart TB
  subgraph Client["Client (browser or chaos/ CLI)"]
    Judge[Dashboard / curl]
  end

  subgraph Compute["api/ + agent/ (Lambda-shaped; run locally via api/local_server.py today)"]
    API[api/ ingest + read + actions]
    AGENT[agent/ triage loop]
  end

  subgraph Mem["memory/ (the only code that touches SQL)"]
    STORES[incident_store, event_store, run_store,\nrun_step_store, resolution_store, vector_store]
  end

  subgraph DB["CockroachDB — schema dejaview"]
    T1[(incidents)]
    T2[(incident_events)]
    T3[(memories — VECTOR 1024\n+ vector_cosine_ops index)]
    T4[(resolutions)]
    T5[(agent_runs)]
    T6[(agent_run_steps)]
    T7[(api_usage)]
  end

  BR[[AWS Bedrock\nTitan Embed v2 + Claude Sonnet 4.6]]

  Judge -->|HTTP + x-api-key| API
  API -->|async invoke run_id| AGENT
  API --> STORES
  AGENT --> STORES
  AGENT -->|InvokeModel / Converse| BR
  STORES --> T1 & T2 & T3 & T4 & T5 & T6 & T7
```

## 4. Key design decisions

Full ADRs for the top decisions live in [`docs/adr/`](adr/); this is the condensed index.

- **CockroachDB as the sole datastore** ([ADR-0001](adr/0001-cockroachdb-sole-datastore.md)).
  No cache, no queue, no separate vector DB. One `VECTOR(1024)` column carries semantic
  memory; `agent_run_steps` carries the agent's own execution memory. Trade-off: no
  sub-millisecond cache tier, but for a hackathon-scale incident volume the vector index scan
  (~3ms observed locally, see below) is already fast enough, and a second datastore would
  split the "memory" story across two systems.

- **Step-checkpointed, self-re-invoking agent loop** ([ADR-0002](adr/0002-checkpointed-resumable-agent-loop.md)).
  Every tool-call step commits atomically (`agent_run_steps` row + any event insert + any
  state transition, one transaction, keyed `(run_id, step_index)`). On resume, the loop
  rebuilds its Converse message history *from CockroachDB*, never from in-memory state. A run
  lease (`agent_runs.locked_by`/`locked_until`) guards against Lambda's at-least-once async
  delivery double-invoking Bedrock. Trade-off: every step pays a round-trip write instead of
  batching; accepted because resumability is the literal point of the exercise.

- **Lambda Function URL over API Gateway** ([ADR-0003](adr/0003-lambda-function-url-over-api-gateway.md)).
  One public HTTPS endpoint, auth and CORS enforced in code (a single shared `x-api-key`),
  no usage-plan/authorizer machinery a demo doesn't need. Trade-off: no built-in request
  throttling — mitigated with reserved concurrency, the per-key daily ceiling
  (`api_usage` table + 429-before-Bedrock), and an AWS Budgets alarm.

- **`vector_cosine_ops` opclass, not the plain default** ([ADR-0004](adr/0004-vector-cosine-ops-opclass.md)).
  A genuine CockroachDB-specific gotcha, worth flagging for other builders: `CREATE VECTOR
  INDEX idx ON t (embedding)` with no opclass silently builds an **L2** index. Querying it
  with cosine distance (`<=>`) still returns *correct* results but the planner can't use the
  index for that query shape — it falls back to a full scan. You only find this by reading
  `EXPLAIN`, not by checking correctness. The fix is one word:
  `CREATE VECTOR INDEX idx ON t (embedding vector_cosine_ops)`.

- **No in-process connection pool.** A Lambda container handles one invocation at a time, so
  pooling inside it just wastes connections against CockroachDB serverless's free-tier
  connection limit. `memory/connection.py` keeps one module-global `psycopg.Connection` per
  warm container, does a cheap `SELECT 1` liveness check before reuse, and reconnects on
  failure. Reserved concurrency (planned: 5 on `api`, 3 on `agent`) bounds the worst-case
  connection count.

- **`psycopg[binary]` v3** over `psycopg2` or `pg8000`. Modern async-capable API, a
  `manylinux2014_x86_64` binary wheel that bundles `libpq` (so nothing extra is needed in a
  Lambda image), and clean server-side parameter binding for the `VECTOR` literal.

## 5. Data model

Full DDL: [`memory/schema.sql`](../memory/schema.sql). All objects live in schema `dejaview`.

| Table | Purpose |
|---|---|
| `incidents` | The incident header: service, severity, title, description, lifecycle `state`. |
| `incident_events` | Append-only audit timeline — every state change, tool call, agent message, and human action, monotonically sequenced per incident. `run_id`/`step_index` tie agent-originated rows back to the loop step that emitted them, and make replay idempotent. |
| `memories` | Semantic memory: `kind` is `episodic` (an incident's symptom description) or `procedural` (what fixed it), each with a `VECTOR(1024)` embedding. This is what `search_memory` queries. |
| `resolutions` | One row per confirmed resolution (agent-proposed + human-confirmed, or direct human entry), optionally linked to the `memories` row it produced. |
| `agent_runs` | One header row per triage invocation: status, the highest committed `step_index`, and the concurrency lease (`locked_by`/`locked_until`). |
| `agent_run_steps` | The resumability substrate: one append-only row per loop step, storing the exact model input/output and tool call/result. Replaying a run rebuilds Converse message history from this table alone. |
| `api_usage` | Per-API-key daily invocation counter (atomic `INSERT ... ON CONFLICT DO UPDATE ... RETURNING count`), enforced *before* any Bedrock call — a cost guardrail that happens to live in CockroachDB too. |

## 6. The vector index, verified

```sql
-- memory/schema.sql — the opclass is required, see ADR-0004
CREATE VECTOR INDEX IF NOT EXISTS memories_embedding_cos_idx
  ON dejaview.memories (embedding vector_cosine_ops);
```

```sql
-- memory/vector_store.py::recall — the exact query the agent's search_memory tool runs
SELECT id, kind, source_incident_id, content, metadata,
       1 - (embedding <=> %s) AS similarity
FROM dejaview.memories
ORDER BY embedding <=> %s
LIMIT %s;
```

`EXPLAIN` on that query (re-run locally against a fresh single-node cluster while writing
this doc, confirming `tests/integration/test_vector_index.py`):

```
• top-k
│ estimated row count: 5
│ order: +column13
│ k: 5
│
└── • render
    └── • lookup join
        │ table: memories@memories_pkey
        │ equality: (id) = (id)
        │
        └── • vector search
              table: memories@memories_embedding_cos_idx
              target count: 5
```

A real `vector search` step against the named index — not a full scan. A full local
`make demo-local` run (deterministic fake embeddings, real CockroachDB) produced:

- **Cited similarity: `0.968325`** (the "checkout-api pool exhausted, again" incident correctly
  recalling its resolved precedent).
- **`recall_latency_ms`: `3.089`** — wall-clock time around the `vector_store.recall` call
  alone (`agent/tools.py`), as surfaced to the dashboard's latency chip.

These are real numbers from one local run, not fixed constants — expect them to vary slightly
run to run (embedding content, table size, hardware) but stay in this range for the seeded
demo corpus.

## 7. Multi-region path (documented, not built)

Out of scope for the hackathon build (NFR-8). If this went to production: CockroachDB
supports multi-region survival goals (`REGIONAL BY ROW` / `SURVIVE REGION FAILURE`) that would
let `memories`/`incidents` survive a region outage without an application-level failover;
Lambda would move to per-region deployments (or Lambda@Edge for the read path) behind
a global entrypoint (e.g. Route 53 latency routing), each pointing at the nearest CockroachDB
region. None of this is provisioned — `us-east-1` only, one CockroachDB Cloud serverless
cluster, by design for a hackathon-scoped demo.

## 8. Known gaps (see also `SECURITY.md` and the [runbook](runbook.md))

- Cloud deployment (Lambda, S3/CloudFront, a CockroachDB Cloud cluster) is prepared as code
  but not executed — see [runbook.md](runbook.md).
- The least-privilege CockroachDB SQL user (`infra/grants.sql`) has not been applied anywhere
  yet — local dev runs as `root` against a local insecure cluster. This is a deploy-gate
  precondition, not a local-dev concern (`SECURITY.md` F2).
- The web dashboard's own test suite (`vitest`, 34 tests) is not yet wired into CI —
  `.github/workflows/ci.yml` only runs the Python lint/unit/integration/audit jobs today.
