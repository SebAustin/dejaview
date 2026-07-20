# DejaView — System Design & Build Plan

> Incident-response agent whose value is inseparable from its durable memory.
> CockroachDB is the **sole** persistent substrate: it holds the agent's semantic memory
> (vector recall) **and** the agent's own execution state (resumable loop).
> Source of truth for scope: `REQUIREMENTS.md`, `ASSUMPTIONS.md`, and the approved plan at
> `~/.claude/plans/cockroachdb-aws-swift-reddy.md`. This plan does not re-litigate locked choices.

---

## 1. Overview & Goals (tied to judging criteria)

DejaView is an on-call triage copilot. A new incident fires → the agent embeds it, runs a
**distributed vector search over CockroachDB** for similar past incidents, and proposes a
diagnosis + remediation **citing prior incidents with similarity scores**. Every step is
written transactionally; the resolution becomes new memory; a killed Lambda resumes from
CockroachDB checkpoint state.

| Judging criterion (equal weight) | How this design targets it |
|---|---|
| **Agentic memory design** | Two memory kinds (episodic incidents, procedural resolutions) in a `VECTOR(1024)` index; recall scores are first-class and surfaced, never hidden (FR-3). Memory compounds: every resolution is embedded and immediately recallable (FR-6). |
| **Technical implementation** | Real vector index (EXPLAIN-verified index scan, SC-2), SERIALIZABLE retry handling (NFR-5), step-checkpointed resumable agent loop (FR-7/SC-6), Bedrock Converse tool-use loop. |
| **Real-world impact** | Answers "have we seen this before, and what fixed it?" at 3am with evidence — the exact JTBD on-call engineers face. Baseline comparison (§12) quantifies the lift over a no-memory agent. |
| **Production readiness** | Least-privilege SQL user (NFR-2), SSM secrets (NFR-1), input validation (NFR-3), structured logging (NFR-4), CI with coverage gate (NFR-6), cost controls (NFR-7), documented multi-region path (NFR-8). |
| **Creativity** | The agent literally "resumes from memory after death" — the hackathon theme ("agents need memory that never goes down") is demonstrated *on the agent itself*, not just on its knowledge. |

**Non-goals** (from REQUIREMENTS §4): no auto-remediation of real infra, no video recording,
no Devpost form submission, no multi-region provisioning, no full auth, no real alerting-tool
integrations, no native clients. These are honestly disclosed in the write-up.

---

## 2. Architecture

### 2.1 Components & responsibilities

| Component | Runtime | Responsibility |
|---|---|---|
| **Ingest + read API** (`api/`) | Lambda `python3.13`, **Function URL** | `POST /incidents` (validate, create `open` row, async-invoke agent, return id); `GET /incidents`, `GET /incidents/{id}`, `POST /incidents/{id}/resolve` (manual resolution → FR-12/FR-6). API-key auth + per-key daily invocation ceiling. |
| **Agent loop** (`agent/`) | Lambda `python3.13`, async-invoked | Step-checkpointed Bedrock Converse tool-use loop; embeds incident, recalls memory, proposes diagnosis/remediation, drives state machine. Leased per `run_id`; self-re-invokes to continue past a checkpoint (FR-7). |
| **Memory layer** (`memory/`) | Shared Python package (in both Lambdas) | Connection management, retry helper, DDL/migrations, vector store (embed + recall), transactional incident/event/run stores. Repository pattern; the only module that touches SQL. |
| **Dashboard** (`web/`) | React+Vite+TS static build on S3+CloudFront | Incident list (FR-8) + detail with reasoning timeline and recalled-memories panel with scores (FR-9). Polls the API. |
| **Chaos simulator** (`chaos/`) | Local Python CLI | Generates ≥5 incident classes and the scripted "resolve A → fire similar B" demo sequence (FR-10); seed script (FR-11). |

### 2.2 Data-flow diagram

```mermaid
flowchart TB
  subgraph Public["Public internet (untrusted)"]
    Judge[Judge / browser]
    Chaos[chaos/ simulator CLI]
  end

  subgraph Edge["AWS edge (public)"]
    CF[CloudFront + S3<br/>static React dashboard]
  end

  subgraph AWStrust["AWS account <AWS_ACCOUNT_ID> · us-east-1 (trusted, IAM)"]
    APIL[api Lambda<br/>Function URL + API key]
    AGL[agent Lambda<br/>Converse tool-use loop]
    SSM[(SSM Parameter Store<br/>CRDB conn str, config)]
    BR[Bedrock<br/>Sonnet 4.6 + Titan Embed v2]
  end

  subgraph CRDB["CockroachDB Cloud free tier · us-east-1 (trusted, TLS + SQL user)"]
    DB[(incidents · incident_events<br/>memories VECTOR(1024) + index<br/>resolutions · agent_runs · agent_run_steps)]
  end

  Judge -->|HTTPS GET| CF
  Judge -->|"HTTPS + x-api-key (GET/POST)"| APIL
  Chaos -->|"HTTPS + x-api-key POST /incidents"| APIL
  APIL -->|"async Invoke(run_id)"| AGL
  APIL <-->|TLS SQL, retry-on-40001| DB
  AGL <-->|TLS SQL, checkpoint each step| DB
  AGL -->|InvokeModel| BR
  APIL -.reads secret at cold start.-> SSM
  AGL -.reads secret at cold start.-> SSM
  AGL -->|"async self-Invoke to continue"| AGL
```

### 2.3 Trust boundaries

1. **Public → Edge/API.** CloudFront serves only static assets. Every API call crosses a
   boundary: a single shared `x-api-key` header (NFR-10/A-5), Pydantic validation (NFR-3),
   CORS locked to the CloudFront origin, and a per-key daily invocation ceiling (§9). No SQL or
   LLM prompt ever sees unvalidated input.
2. **API Lambda → Agent Lambda.** Async `Invoke` (event) so ingest returns fast; the agent
   runs out-of-band. Only `run_id`/`incident_id` cross this boundary (opaque UUIDs). Event
   invokes are **at-least-once** → the agent guards against double delivery with a run lease (§4.3).
3. **Lambda → Bedrock.** IAM `bedrock:InvokeModel` scoped to the model + inference-profile ARNs.
4. **Lambda → CockroachDB Cloud.** TLS `verify-full`; least-privilege SQL user (SELECT/INSERT/
   UPDATE on the app schema only). Admin/provisioning identity (`ccloud`) never enters a Lambda.
5. **Secrets.** Connection string + config in SSM `/dejaview/*`; Lambda exec role has
   `ssm:GetParameter` only (no Put/Delete). `.env` (git-ignored) locally.

### 2.4 AWS wiring decisions

- **Lambda Function URL, not API Gateway.** *Chosen* because the demo needs one public HTTPS
  endpoint with a single shared key — which we enforce in-code — not per-route authorizers,
  usage plans, or WAF. Function URLs are free, support CORS natively, and cut a moving part.
  *Rejected:* API Gateway (REST/HTTP) — adds cost, a deploy surface, and features (Cognito,
  throttling tiers) explicitly out of scope. *Trade-off accepted:* no built-in request
  throttling → mitigated by Lambda **reserved concurrency** (§10), the API key, a per-key daily
  ceiling, and an AWS Budgets alarm (§9).
- **S3 + CloudFront** for the dashboard: static build, OAC-restricted bucket (no public bucket),
  HTTPS via the default CloudFront cert, matches A-8. `CreateInvalidation` used on redeploy.
- **IAM roles** (least privilege, one per function): `dejaview-api-role`
  (`ssm:GetParameter` on `/dejaview/*`, `lambda:InvokeFunction` on the agent function ARN,
  CloudWatch Logs write); `dejaview-agent-role` (`ssm:GetParameter` on `/dejaview/*`,
  `bedrock:InvokeModel` on the Sonnet + Titan ARNs and the `us.` inference-profile ARN,
  `lambda:InvokeFunction` on itself for continuation, CloudWatch Logs write). Deploy identity is
  separate (SAM/CloudFormation).
- **IaC: AWS SAM.** *Chosen* (matches milestone M6): first-class Lambda + Function URL + role
  synthesis, `sam local invoke` for local testing, `--no-execute-changeset` dry-run for the
  credential preflight (ASSUMPTIONS credential table). *Rejected:* raw Terraform — heavier for
  a pure-serverless surface; CDK — extra build step and language runtime. S3/CloudFront can be
  in the same SAM template or a thin companion template.

### 2.5 CockroachDB Cloud connection strategy (serverless + Lambda)

The sharp edge: **serverless CRDB + Lambda connection lifecycle**.

- **One connection per warm container, reused across invocations.** Create a module-level
  (global, outside the handler) `psycopg.Connection` lazily on first use; subsequent warm
  invocations reuse it. A Lambda container serves one request at a time, so one connection per
  container is correct — **no in-process pool** (a pool inside a single-concurrency runtime
  wastes connections against the free-tier limit).
- **Liveness + reconnect:** before reuse, cheap `SELECT 1`; on `OperationalError`/closed
  connection, discard and reconnect. Wrap in the retry helper.
- **Bound total connections** with Lambda **reserved concurrency** (e.g., 5 on api, 3 on agent)
  so peak connections stay well under the serverless cluster's limit even under a chaos burst.
- **TLS:** `sslmode=verify-full` with the CockroachDB Cloud CA bundle shipped in the Lambda
  package (`memory/certs/`), `application_name=dejaview` for observability in the CRDB console.
- **Driver: `psycopg` v3 with the `[binary]` extra.** *Chosen:* modern API, clean
  server-side parameter binding, `pgvector`-style adapters registerable for the `VECTOR` type,
  and the `binary` wheel bundles libpq (manylinux2014 x86_64) so a Lambda layer built with
  `pip install "psycopg[binary]" --platform manylinux2014_x86_64 --only-binary=:all: -t layer/`
  works with no system libpq on the Lambda image. *Rejected:* `psycopg2-binary` — also works and
  is battle-tested in Lambda, kept as the documented fallback if a v3 wheel issue appears on
  `python3.13`; pure-python `pg8000` — avoids native wheels but slower and no maintained
  `VECTOR` adapter. **Probe (M1):** confirm the chosen wheel imports in a `python3.13` Lambda
  zip before committing (§11 Live facts).

---

## 3. Data Model

CRDB conventions: UUID PKs via `gen_random_uuid()`; `TIMESTAMPTZ DEFAULT now()`; SERIALIZABLE
isolation (default) with a shared 40001 retry helper; FKs kept where write volume is low and
referential integrity aids correctness, dropped where they would serialize hot paths or block
standalone seed data (justified inline).

```sql
-- memory/schema.sql  (all objects in schema `dejaview`)

CREATE TABLE incidents (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  service     STRING NOT NULL,
  severity    STRING NOT NULL CHECK (severity IN ('sev1','sev2','sev3','sev4')),
  title       STRING NOT NULL,
  description STRING NOT NULL,
  state       STRING NOT NULL DEFAULT 'open'
              CHECK (state IN ('open','diagnosing','awaiting_human','mitigated','resolved','failed','stale')),
  metadata    JSONB NOT NULL DEFAULT '{}',
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX incidents_state_created_idx ON incidents (state, created_at DESC);

-- Append-only audit timeline (FR-5). Monotonic per-incident seq.
-- run_id/step_index carry the agent-loop provenance and make agent-originated writes
-- idempotent under checkpoint replay (FR-7); NULL for human/ingest events (no loop step).
CREATE TABLE incident_events (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  incident_id UUID NOT NULL REFERENCES incidents(id),   -- FK kept: low write volume, integrity matters
  run_id      UUID NULL,          -- agent_runs.id when the event was emitted by a loop step
  step_index  INT8 NULL,          -- the loop step that emitted it (NULL for human/ingest events)
  seq         INT8 NOT NULL,
  event_type  STRING NOT NULL,   -- state_change | tool_call | agent_message | human_action | ingest
  payload     JSONB NOT NULL DEFAULT '{}',
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (incident_id, seq),      -- seq computed inside the same txn as the write
  -- Idempotency key for replayed agent writes: re-running step k re-inserts the same
  -- (run_id, step_index, event_type) → ON CONFLICT DO NOTHING makes replay a no-op.
  -- Partial unique so the many rows with NULL run_id (human/ingest) don't collide.
  UNIQUE (run_id, step_index, event_type) WHERE run_id IS NOT NULL
);

-- Semantic memory (FR-3/FR-6). kind = episodic (incident summary) | procedural (what fixed it).
CREATE TABLE memories (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  kind        STRING NOT NULL CHECK (kind IN ('episodic','procedural')),
  source_incident_id UUID NULL,   -- NO hard FK on purpose: seed memories (FR-11) exist with no
                                  -- ingested incident row; and recall must never be blocked by
                                  -- incident-row lifecycle. Integrity enforced in app layer.
  content     STRING NOT NULL,
  embedding   VECTOR(1024) NOT NULL,             -- Titan Embed v2 native 1024-dim, normalize=true
  metadata    JSONB NOT NULL DEFAULT '{}',        -- service, severity, tags, resolution_id
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Procedural memory detail (FR-6). One row per confirmed resolution.
CREATE TABLE resolutions (
  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  incident_id  UUID NOT NULL REFERENCES incidents(id),
  resolution_text STRING NOT NULL,
  resolved_by  STRING NOT NULL CHECK (resolved_by IN ('agent','human')),
  memory_id    UUID NULL,          -- the memories row embedded from this resolution
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Agent-run header (FR-7): one per triage invocation. Also the concurrency lease (§4.3).
CREATE TABLE agent_runs (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  incident_id UUID NOT NULL REFERENCES incidents(id),
  status      STRING NOT NULL DEFAULT 'running'
              CHECK (status IN ('running','awaiting_human','completed','failed')),
  step_index  INT8 NOT NULL DEFAULT 0,   -- highest committed step
  locked_by   STRING NULL,               -- invocation/container id currently holding the lease
  locked_until TIMESTAMPTZ NULL,         -- lease expiry; a stale lease can be reclaimed
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Append-only checkpoint of each loop step (FR-7). This IS the resumability substrate.
CREATE TABLE agent_run_steps (
  run_id      UUID NOT NULL REFERENCES agent_runs(id),
  step_index  INT8 NOT NULL,
  model_input JSONB NOT NULL,     -- messages/tool state sent to Converse (summary, not full history dup)
  model_output JSONB NOT NULL,    -- assistant content blocks incl. tool_use
  tool_name   STRING NULL,
  tool_input  JSONB NULL,
  tool_result JSONB NULL,         -- persisted BEFORE the next model call → crash-safe
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (run_id, step_index)   -- replay in order; idempotent re-write guarded by PK
);

-- Per-API-key daily invocation ceiling (§9). Counter in CRDB — fits the memory-layer story.
CREATE TABLE api_usage (
  api_key_hash STRING NOT NULL,
  day          DATE NOT NULL,
  count        INT8 NOT NULL DEFAULT 0,
  PRIMARY KEY (api_key_hash, day)
);
```

### 3.1 Vector index DDL (verified) + build fence

```sql
-- VERIFIED on local cockroach v26.2.3. The opclass is REQUIRED: a plain
--   CREATE VECTOR INDEX idx ON memories (embedding);
-- defaults to L2 and makes a cosine (<=>) recall FULL-SCAN (confirmed via EXPLAIN even
-- with 205 rows + fresh stats). The cosine opclass is what makes the index usable for recall:
CREATE VECTOR INDEX memories_embedding_cos_idx
  ON dejaview.memories (embedding vector_cosine_ops);
```

> **Probe result (DONE — orchestrator, local cockroach v26.2.3).** No cluster setting is
> required: `VECTOR(1024)` columns, `CREATE VECTOR INDEX ... vector_cosine_ops`, and the `<=>`
> cosine operator all work out of the box. A **plain** `CREATE VECTOR INDEX` (no opclass)
> defaults to **L2** and makes a cosine recall FULL-SCAN — EXPLAIN-confirmed even with 205 rows
> and fresh stats. With the `vector_cosine_ops` opclass, `EXPLAIN` on the §3.2 recall shows
> `vector search / table: memories@memories_embedding_cos_idx / target count: k` under a lookup
> join — a true index scan (SC-2). **Migration fence:** `CREATE VECTOR INDEX` emits
> `NOTICE: waiting for job(s)` and builds the index as a **background job**; the migration runner
> **polls `SHOW JOBS` / `crdb_internal.jobs` until the index-build job is `succeeded`** before
> asserting EXPLAIN or relying on recall (a fresh, still-building index can still full-scan).
> This exact form is re-verified against the serverless prod cluster in the M0.5 provision gate.

### 3.2 Recall query (cosine distance + similarity score, verified verbatim)

```sql
-- $1 = query embedding (VECTOR(1024)), $2 = top_k. Verified returning similarity floats.
SELECT
  m.id,
  m.kind,
  m.source_incident_id,
  m.content,
  m.metadata,
  1 - (m.embedding <=> $1) AS similarity          -- cosine similarity in [0,1] for unit vectors
FROM dejaview.memories AS m
ORDER BY m.embedding <=> $1                        -- ORDER BY distance + LIMIT ⇒ vector index scan
LIMIT $2;
```

- **Similarity = `1 - cosine_distance`**, surfaced in API + dashboard (FR-3) and in the agent's
  tool result. The demo threshold (default `0.75`, configurable) gates "we've seen this before".
- **SC-2 (index used, not full scan):** `EXPLAIN <recall>` must show
  `vector search / memories@memories_embedding_cos_idx`, asserted in
  `tests/integration/test_vector_index.py` and captured in `docs/ARCHITECTURE.md`.

### 3.3 Transaction & retry conventions

- All multi-statement writes go through one helper `run_in_txn(fn)` that: opens a txn, runs
  `fn`, commits; on `SQLSTATE 40001` (`SerializationFailure`) retries with exponential backoff
  + jitter up to `MAX_RETRIES` (default 5), then surfaces a typed error. Used by **both** the
  memory layer and the state-machine layer (NFR-5) — no ad-hoc retry loops.
- **Seq/step monotonicity** is computed inside the same txn as the insert
  (`SELECT coalesce(max(seq),0)+1 ...` then insert, guarded by the `UNIQUE`/PK), so a
  serialization retry re-derives a correct value rather than duplicating.
- **State transitions** validated against an explicit allowed-transition map in app code
  (`open→diagnosing→{awaiting_human,mitigated}→resolved`, plus `→failed/→stale`); invalid
  transitions raise before any write (FR-4). A transition whose target **equals the current
  state is an idempotent no-op** (not an error) so checkpoint replay of `mark_state` is safe (§4.3).

---

## 4. Agent Loop Design (FR-7 — highest risk)

**Engine:** Bedrock **Converse API** with `toolConfig` (tool use). **Model:**
`us.anthropic.claude-sonnet-4-6` for triage reasoning — **the `us.` cross-region
inference-profile prefix is REQUIRED**; the bare `anthropic.claude-sonnet-4-6` fails with
"on-demand throughput isn't supported" (verified from this machine, see §11). Bounded loop
(`MAX_STEPS`, default 8), structured final output.

### 4.1 Tools exposed to the model

| Tool | Input | Effect (as a write-descriptor) | Idempotency |
|---|---|---|---|
| `search_memory` | `{query_text, top_k, service?}` | Pure read: embeds text (Titan), runs §3.2 recall, returns matches + similarity. | Pure read. |
| `get_incident` | `{incident_id}` | Pure read: returns incident row + recent events. | Pure read. |
| `append_event` | `{event_type, payload}` | Emits an event write-descriptor. | Keyed `(run_id, step_index, event_type)` → ON CONFLICT DO NOTHING. |
| `propose_diagnosis` | `{text, cited_memory_ids, confidence}` | Emits a `diagnosis` event descriptor. | Same key → replay no-op. |
| `propose_remediation` | `{text, cited_memory_ids}` | Emits a `remediation` event descriptor. | Same key → replay no-op. |
| `mark_state` | `{new_state, reason}` | Emits a validated state-transition descriptor (FR-4). Terminal states end the loop. | Target == current ⇒ no-op (§3.3). |

`mark_state → awaiting_human` (needs human confirm to resolve) and `mark_state → mitigated/failed`
are **terminal** for the run. Actual `resolved` + new-memory creation (FR-6) happens on the human
`POST /resolve` path, keeping the agent non-remediating (Non-goal) and honest.

**Pure-function tool contract (commit-point clarity).** `execute_tool` performs **only reads**
and returns a **write-descriptor** (the intended event insert / state change) plus the tool
result the model sees. It performs **no writes itself**. All DB effects for a step — the
`agent_run_steps` row, any `incident_events` insert, and any `incidents.state` update — are
committed **together** in a single `run_in_txn(persist_step)` keyed by `(run_id, step_index)`.
Either the whole step is durable or none of it is; there is no partial-write window.

### 4.2 Loop (per invocation)

```
run = claim_lease(run_id)                # §4.3 — returns None if another invocation holds it
if run is None: return                   # concurrent double-delivery → exit early
if run.status terminal: return           # idempotent re-invocation
steps = agent_run_steps[run_id] ordered
messages = rebuild_converse_messages(incident, steps)   # deterministic from checkpoints
while run.step_index < MAX_STEPS and time_left > SAFETY_MARGIN:
    renew_lease(run_id)                  # extend locked_until each iteration
    resp = bedrock.converse(model="us.anthropic.claude-sonnet-4-6", messages,
                            toolConfig=TOOLS, inferenceConfig={maxTokens, temperature=0})
    if resp.stopReason == 'tool_use':
        descriptors = []
        for each tool_use block:
            result, write_descriptor = execute_tool(...)   # READS ONLY; returns descriptor
            descriptors.append(write_descriptor)
        # ---- CHECKPOINT: ONE txn, atomic on (run_id, step_index) ----
        #   INSERT agent_run_steps(run_id, step_index, model_input, model_output, tool_*)
        #   apply each descriptor: INSERT incident_events(... run_id, step_index ...) ON CONFLICT DO NOTHING
        #                          / UPDATE incidents.state (no-op if already target)
        #   UPDATE agent_runs.step_index = step_index+1
        run_in_txn(persist_step)
        messages += [assistant(resp), toolResult(result)]
        if descriptor was terminal mark_state: finalize(run); return
    else:   # end_turn without terminal tool → finalize with model's text
        run_in_txn(lambda: finalize(run, resp.text)); return
# ran out of steps/time but not terminal:
if not terminal:
    run_in_txn(checkpoint_only); release_lease(run_id)
    async_self_invoke(run_id)      # continue in a fresh container → survives 15-min cap & demonstrates FR-7
```

### 4.3 Resumability & concurrency guarantees (SC-6)

- **Checkpoint-before-advance, single atomic txn.** A step's `agent_run_steps` row, its event
  writes, and the `step_index` bump commit together, keyed by `(run_id, step_index)`. A crash
  before that commit re-executes the step on resume (reads only, so safe); a crash after it
  resumes at the next step. Replayed event inserts hit
  `UNIQUE (run_id, step_index, event_type) → DO NOTHING`; a replayed `mark_state` whose target
  equals the current state is a no-op — never a duplicate, never an error.
- **Run lease (at-least-once event invokes).** `claim_lease` runs
  `UPDATE agent_runs SET locked_by=$me, locked_until=now()+INTERVAL '90s'
   WHERE id=$run AND (locked_until IS NULL OR locked_until < now()) RETURNING ...` inside a txn.
  If it returns a row, this invocation owns the run; a **concurrent second delivery** of the same
  `run_id` finds the lease held and **exits early** — so double-delivery cannot double-call
  Bedrock. The lease is renewed each iteration and released at finalize/continuation; a crashed
  holder's lease expires and a later invocation reclaims it (works with checkpoint replay).
- **Deterministic message rebuild.** On cold start the loop reconstructs the exact Converse
  message list from `agent_run_steps` — no in-memory state is authoritative. CockroachDB is the
  single source of truth for agent state (the theme, demonstrated literally).
- **Continuation via self-invoke.** If the loop hits `MAX_STEPS` or the timeout safety margin,
  it checkpoints, releases the lease, and async-invokes itself with the same `run_id`.
- **Tests:** `tests/integration/test_resumability.py` injects a fault after step *k*, asserts
  `0..k-1` persisted, then re-invokes and asserts (a) no duplicate events for `0..k-1`, (b) the
  run completes, (c) no repeated model calls for `0..k-1` (SC-6).
  `tests/integration/test_concurrent_delivery.py` fires two invocations for the same `run_id`
  simultaneously and asserts exactly one acquires the lease and **the Bedrock client is called
  the expected number of times, not doubled**.

---

## 5. Repository Layout

```
dejaview/
├── agent/            # triage loop, Bedrock Converse client, tool implementations, prompts
├── memory/           # schema.sql, migrations, connection.py, retry.py, vector_store.py,
│                     #   incident_store.py, event_store.py, run_store.py, certs/
├── api/              # Lambda handlers: ingest, incidents_read, resolve; pydantic models
├── web/              # React + Vite + TypeScript dashboard (list, detail, memory panel)
├── infra/            # SAM template(s), ccloud provisioning scripts, deploy + invalidate scripts
├── chaos/            # incident generators (≥5 classes), demo sequence, seed_memories.py
├── tests/            # unit/ integration/ e2e/  (+ conftest fixtures for local CRDB)
├── docs/             # ARCHITECTURE.md (+ diagram), DEVPOST.md, VIDEO_SCRIPT.md, ACCEPTANCE.md, SECURITY.md
├── README.md, LICENSE (MIT), .env.example, ASSUMPTIONS.md, pyproject.toml, uv.lock
```

- **Python packaging: `uv`.** *Chosen:* fast, single-tool venv+lock, reproducible `uv.lock`,
  trivial CI install, and clean Lambda-layer builds via `uv pip install --python-platform`.
  *Rejected:* pip-tools — more moving parts (separate `pip-compile`/`pip-sync`), slower CI.
- **Frontend: React + Vite + TypeScript, no heavy UI framework.** Hand-built components +
  design tokens (per web coding-style rules), one chart at most. *Justify polling, no
  websockets:* Lambda Function URLs don't do websockets; adding API Gateway WebSocket API is
  out-of-scope infra for a demo. A **3–5s poll** on the list and detail views is more than
  adequate at demo scale, is trivially cache-friendly, and has no reconnect logic to fail on
  stage. URL holds shareable state (selected incident id) per web patterns rules.

---

## 6. CockroachDB Tool Integration Plan (target all 4; SC-3)

| Tool | Genuine use | Evidence |
|---|---|---|
| **1. Distributed Vector Index** | Core recall path — `memories.embedding VECTOR(1024)` + `memories_embedding_cos_idx`, queried every triage (§3.2). Not a bolt-on. | `memory/schema.sql`; `tests/integration/test_vector_index.py` asserts EXPLAIN index scan (SC-2); `docs/ARCHITECTURE.md` captures the EXPLAIN output. |
| **2. `ccloud` CLI** | Scripted provisioning: create free-tier cluster, create least-priv SQL user, print/store connection string to SSM. | `infra/ccloud_provision.sh`, `infra/ccloud_create_sql_user.sh`; run recorded in `docs/ACCEPTANCE.md`. Auth preflight in ASSUMPTIONS credential table. |
| **3. Managed MCP Server** | Connected to Claude Code during dev for live schema inspection + statement profiling while building the memory layer. | Config snippet in `README.md`; usage note + a profiled query paste in `docs/ARCHITECTURE.md`. |
| **4. Agent Skills Repo** | Consulted for schema-design review and statement-fingerprint profiling of the recall + retry paths. | Citations (specific guidance applied) in `docs/DEVPOST.md` and inline `-- rationale:` comments in `schema.sql`. |

Minimum bar for the hackathon is 2; tools 1 and 2 are in the production path and independently
verifiable, so the submission is safe even if 3/4 are only dev-time aids.

---

## 7. Milestones (vertical slices, each independently verifiable)

Thinnest runnable slice first: a working memory layer against a **local** single-node CRDB —
no AWS, no Bedrock — proves the riskiest primitive (vector index) on day one.

| M | Deliverable | Verification command |
|---|---|---|
| **M0** | Repo scaffold, `uv` env, `ruff`, `pytest`, CI skeleton, LICENSE, `.env.example`. | `uv run ruff check .` and `uv run pytest -q` (empty green); `test -f LICENSE`. |
| **M0.5 (provision gate)** | **Before any further cloud build:** connect to the real serverless prod cluster (creds/CA provided; host pending — see §11), apply `schema.sql` incl. the cosine-opclass vector index, wait for the index-build job, and run the SC-2 EXPLAIN + a recall against real data. Provision the AWS Budgets alarm (§9). | `python infra/verify_prod_vector_index.py` exits 0 iff EXPLAIN shows `memories@memories_embedding_cos_idx` **on the prod cluster**; on failure it escalates per the contingency (§10 R2b). `aws budgets describe-budgets` shows the alarm. |
| **M1** | Memory layer + `schema.sql` + retry helper + migration job-fence, run against local `cockroach start-single-node`. Confirm chosen driver imports in a `python3.13` layer. | `cockroach sql --insecure < memory/schema.sql` succeeds; `uv run pytest tests/integration/test_vector_index.py` asserts EXPLAIN shows `memories_embedding_cos_idx`; `python -c "import psycopg"` inside the built layer. |
| **M2** | Agent loop with **mocked** Bedrock (recorded Converse responses) + checkpointing + resumability + concurrency lease. | `uv run pytest tests/unit/test_agent_loop.py tests/integration/test_resumability.py tests/integration/test_concurrent_delivery.py` (SC-6 + concurrency). |
| **M3** | Live Bedrock (Titan embed + Sonnet Converse) wired; ingest+read+resolve API runnable via `sam local`. | `uv run pytest tests/integration/test_m3_recall.py` **asserts** recall of a known seeded incident returns similarity **≥ threshold** (exit 0/1, not observational); one real InvokeModel smoke test per model runs first (cost logged). |
| **M4** | Dashboard: list + detail + memory panel, polling, against local API. | `pnpm --dir web build` + `pnpm --dir web test`; manual: list renders, detail shows timeline + scores. |
| **M5** | Chaos simulator (≥5 classes) + seed script + E2E demo scenario (resolve A → fire similar B → agent cites A). | `uv run pytest tests/e2e/test_demo_scenario.py` (SC-1) prints the cited similarity ≥ threshold. |
| **M6** | Deploy via SAM (Lambdas + Function URL + roles) + S3/CloudFront; live E2E. | `sam deploy`; `curl -I https://<cloudfront>` → 200 (SC-4); E2E against live URL. |
| **M7** | Docs + submission artifacts (README tool checklist, ARCHITECTURE, DEVPOST, VIDEO_SCRIPT, ACCEPTANCE), CI green on main. | GitHub Actions green (SC-7); `docs/ACCEPTANCE.md` checklist complete (SC-3/SC-9). |

Dependency order: M0→M0.5→M1→M2→M3→{M4}→M5→M6→M7 (M4 can proceed in parallel after M3's API shape).
M0.5 is a **hard gate**: no further cloud build proceeds until the prod vector index is verified
or the R2b contingency is chosen with the user.

---

## 8. Testing Strategy

- **Unit (mocked Bedrock + DB):** retry helper (inject 40001, assert backoff + eventual commit),
  state-transition map (valid/invalid transitions + idempotent no-op), tool write-descriptor
  purity, message-rebuild determinism, pydantic validation, per-key ceiling logic. Coverage gate
  **≥80%** on `memory/`, retry, and agent decision/state code (NFR-6/SC-5), via `pytest --cov`.
- **Integration (local single-node CRDB binary, no Docker — Docker unavailable):** a session
  fixture runs `cockroach start-single-node --insecure`, applies `schema.sql`, **waits for the
  vector-index build job**, yields a DSN. Tests: vector index EXPLAIN assertion (SC-2), real
  recall + similarity math, transactional seq monotonicity under a simulated conflict,
  resumability (SC-6), concurrent double-delivery.
- **E2E (scripted demo):** `tests/e2e/test_demo_scenario.py` drives the full SC-1 story;
  runnable locally (mocked/real Bedrock via flag) and against the live URL in M6.
- **CI (GitHub Actions, on push/PR to `main`):**
  1. `lint` job: `ruff check .` + `ruff format --check` + web `eslint`/`tsc`.
  2. `unit` job: `pytest -m "not integration"` with coverage gate.
  3. `integration` job: install the `cockroach` v26.2.3 binary, `start-single-node`, run
     `pytest -m integration`.
  4. `web` job: `pnpm build`.
  Bedrock is always mocked in CI (no cloud creds, no cost). Green main = SC-7.

---

## 9. Security & Production Readiness

- **Secrets (NFR-1):** local `.env` (git-ignored; `.env.example` committed). Deployed: CRDB
  connection string + config in **SSM Parameter Store** (SecureString) under `/dejaview/*`;
  Lambda reads at cold start and caches in the warm container. *SSM over Secrets Manager:*
  simplest defensible — no per-secret monthly cost, adequate for a single connection string.
- **Least-privilege SQL user (NFR-2):** app user granted `SELECT, INSERT, UPDATE` on the
  `dejaview` schema tables only; no `CREATEDB`/`CREATEROLE`/admin. `SHOW GRANTS` captured in
  `docs/ACCEPTANCE.md`. Provisioning uses a separate `ccloud` admin identity, local only.
- **API auth (A-5/NFR-10):** single shared `x-api-key` header checked in every handler;
  constant-time compare; key stored in SSM, injected to the dashboard build at deploy.
- **Cost guardrails on the public pay-per-token endpoint:**
  (1) an **AWS Budgets** alarm at a low threshold (**$10**) provisioned in M0.5, notifying the
  user; (2) a **per-key daily invocation ceiling** enforced in the API handler via an atomic
  `INSERT ... ON CONFLICT DO UPDATE SET count=count+1 RETURNING count` on `api_usage` (§3) —
  over the ceiling returns 429 before any Bedrock call, so a leaked key can't run up spend;
  (3) Lambda **reserved concurrency** caps parallel loops. The counter living in CRDB also
  reinforces the memory-layer story.
- **Input validation (NFR-3):** every request body is a Pydantic model; reject malformed with
  422 + descriptive error; free text is parameter-bound into SQL (never concatenated) and
  passed to the LLM as tool input, never as raw prompt injection into system instructions.
- **Structured logging (NFR-4):** JSON logs (aws-lambda-powertools Logger) correlated by
  `incident_id`/`agent_run_id`; incident **description text is not logged at INFO** (only ids,
  states, similarity scores, token counts). No secrets logged.
- **Bedrock cost controls (NFR-7, §12):** `maxTokens` cap on Converse; `temperature=0`;
  `MAX_STEPS` bound; Titan embed batched where possible; **Haiku 4.5**
  (`us.anthropic.claude-haiku-4-5-20251001-v1:0`, same `us.` prefix rule) reserved for cheap
  auxiliary classification to keep Sonnet spend on reasoning only.
- **Observability:** per-step timing + token usage emitted as log fields; CloudWatch metric
  filters on `error`/`retry_exhausted`; the dashboard itself is the human-facing observability
  surface (timeline + scores).

---

## 10. Risks & Mitigations (top-ranked)

| # | Risk | Mitigation |
|---|---|---|
| R1 | **Lambda + serverless-CRDB connection churn** — cold-start reconnect storms, connection leaks against free-tier limits. | Module-global single connection per container, `SELECT 1` liveness + reconnect via retry helper; **reserved concurrency** (api 5 / agent 3) bounds peak connections; `application_name` visible in CRDB console. |
| R2 | **Vector index cosine correctness** — the default (L2) index full-scans a cosine query. | **VERIFIED (§3.1):** use the `vector_cosine_ops` opclass; SC-2 EXPLAIN test is the gate; migration runner **waits for the background index-build job** before asserting/recalling. |
| R2b | **Vector index unavailable on the serverless free-tier prod cluster** (local success ≠ cloud success). | **M0.5 provision gate** runs the DDL + SC-2 EXPLAIN against the real cluster *before* further cloud build. **Contingency:** if serverless gating blocks vector index, escalate to the user with options — a Standard-tier trial cluster, or documented degradation (brute-force `<=>` scan over a bounded seed set, clearly labelled) so the demo still runs. |
| R3 | **Bedrock throttling / transient 5xx**; **wrong model-ID form** (missing `us.` prefix). | Bounded retries with backoff on `ThrottlingException`/`ModelTimeout`; `temperature=0` + small `maxTokens`; loop checkpointing means a throttle mid-run just resumes. **Model IDs pinned WITH the `us.` inference-profile prefix** for Sonnet/Haiku (Titan uses none) — §4/§11. |
| R3b | **Bedrock Anthropic model access blocked account-wide** pending the AWS "use case details" form (user submitting). Titan embeddings are **unaffected**. | Mock-Bedrock-first milestone ordering (M1–M2, and CI always) means the whole build proceeds without live Anthropic access; only M3+ needs it. **Recovery check** once approved: `aws bedrock-runtime converse` smoke test against `us.anthropic.claude-sonnet-4-6`. Embedding + recall work throughout via Titan. |
| R4 | **Free-tier RU / storage limits** during chaos bursts or heavy embedding. | Small vectors (1024×4B), bounded seed set (~50–100 memories), reserved concurrency + per-key ceiling limit burst; monitor RU in the CRDB console during M5/M6; chaos default rate low/configurable. |
| R5 | **Demo-day non-determinism** — LLM variance breaks the "cites A" money shot. | Deterministic **seed data** (fixed texts + precomputed embeddings as fixtures so recall is stable offline); `temperature=0`; SC-1 asserts *cited similarity ≥ threshold*, not exact wording; recorded-Bedrock fallback lets E2E run without live calls. |
| R6 | **Resumability side-effect duplication / concurrent double-delivery** (FR-7 done wrong). | Single atomic checkpoint txn keyed `(run_id, step_index)` + `ON CONFLICT DO NOTHING` event key + idempotent `mark_state`; **run lease** blocks concurrent invocations (§4.3); tests SC-6 + `test_concurrent_delivery`. |
| R7 | **Public key extraction → Bedrock spend abuse** (key is shared, ships to the browser). | Per-key **daily invocation ceiling** in the handler (429 before Bedrock), **AWS Budgets $10 alarm**, reserved concurrency, `maxTokens`/`MAX_STEPS` caps — a leaked key has a bounded blast radius (§9). |
| R8 | **Credential-scope surprises at deploy** (IAM/ccloud). | ASSUMPTIONS credential verify-now steps in Provision: `sts get-caller-identity`, `sam deploy --no-execute-changeset` dry-run, `ccloud` create-permission check, `SHOW GRANTS` — all before first real deploy. |

---

## 11. Live-Environment Facts & Probes

**Confirmed (given / live-verified; not re-verified here):**
- AWS account **<AWS_ACCOUNT_ID>**, region **us-east-1**. Bedrock models, exact invocation IDs:
  - **Triage:** `us.anthropic.claude-sonnet-4-6` via **Converse**. The `us.` cross-region
    **inference-profile prefix is REQUIRED** — bare `anthropic.claude-sonnet-4-6` fails
    *"on-demand throughput isn't supported"*. **Anthropic access is currently BLOCKED
    account-wide pending the AWS "use case details" form (user submitting)** — see R3b; build
    proceeds on mocks until approved, recovery check `aws bedrock-runtime converse`.
  - **Cheap aux:** `us.anthropic.claude-haiku-4-5-20251001-v1:0` (same prefix + access note).
  - **Embeddings:** `amazon.titan-embed-text-v2:0` — **direct, no prefix, access UNAFFECTED**;
    live-verified returning **1024-dim normalized** vectors, body
    `{"inputText": ..., "dimensions": 1024, "normalize": true}`. Normalized ⇒ cosine == dot,
    matching the cosine-opclass index.
  - Pinned in `infra/`: `BEDROCK_MODEL_ID=us.anthropic.claude-sonnet-4-6`,
    `BEDROCK_HAIKU_MODEL_ID=us.anthropic.claude-haiku-4-5-20251001-v1:0`,
    `BEDROCK_EMBED_MODEL_ID=amazon.titan-embed-text-v2:0`. IAM allows `bedrock:InvokeModel` on
    both the foundation-model ARNs and the `us.` inference-profile ARNs.
- **CockroachDB vector index — VERIFIED on local `cockroach` v26.2.3 (orchestrator probe):**
  `VECTOR(1024)` works; a plain `CREATE VECTOR INDEX` defaults to **L2** and cosine recall
  **full-scans** (EXPLAIN-confirmed with 205 rows + fresh stats); the **required** form is
  `CREATE VECTOR INDEX ... (embedding vector_cosine_ops)`, after which EXPLAIN shows
  `vector search / memories@memories_embedding_cos_idx / target count: k` under a lookup join.
  **No cluster setting needed.** `CREATE VECTOR INDEX` runs the build as a **background job**
  (`NOTICE: waiting for job(s)`) — the migration runner waits for job completion before
  asserting EXPLAIN. Recall query in §3.2 verified verbatim returning similarity floats.
- **Prod cluster:** SQL creds + CA cert provided for cluster
  `<CRDB_CLUSTER_ID>`; **connection host still PENDING** → the M0.5 provision
  gate re-verifies the vector index on the real serverless cluster once the host is available
  (R2b contingency if it's gated).
- `ccloud` v0.8.23 installed, **not yet authenticated** (auth in Provision). Python 3.13,
  Node 26. **Docker NOT available** → integration tests use the raw binary, not Testcontainers.
- Lambda runtime **`python3.13`** (env note supersedes A-1's 3.12 default).

**Probes still to run before freezing (cheap, blocking) — recorded in `docs/ARCHITECTURE.md`:**
1. **Prod-cluster vector index (M0.5):** apply the DDL + wait for job + SC-2 EXPLAIN + recall on
   the real serverless cluster once the host lands (R2b).
2. **Driver in Lambda:** build the layer with `psycopg[binary]` for `manylinux2014_x86_64` /
   `python3.13`; confirm `import psycopg` + TLS connect to CRDB Cloud. Fallback `psycopg2-binary`.
3. **Bedrock (blocked pending access):** once approved, confirm Converse `toolConfig` round-trip
   and capture per-step token overhead for the cost estimate (Titan already verified).

---

## 12. Baselines for Comparative Success Criteria

The judged claim "the agent gets **measurably better** with memory" is comparative, so the
baseline is defined explicitly and fairly:

- **Baseline = "no-memory" DejaView.** The *same* agent loop, *same* Sonnet model, *same*
  prompt and tools — except `search_memory` is disabled (returns an empty result set). This is
  the honest naive alternative (an LLM triaging from the incident text alone), not a strawman.
- **Treatment = memory-enabled DejaView** (recall active over the seeded + accumulated memories).
- **Measurement (deterministic, in `tests/e2e/test_baseline_compare.py`):** run the SC-1 story
  under both configs. Metric = whether the response **cites the matching prior incident A with
  similarity ≥ threshold (0.75)** and reproduces its known-good remediation. The baseline
  structurally cannot cite A (no recall); the treatment must. Report both outcomes side-by-side
  in `docs/DEVPOST.md` so the comparison can't drift into self-flattery — the lift is "cites
  precedent with evidence" vs "re-derives from zero", measured on the identical scenario.
- **Cost baseline (NFR-7):** before the first live Bedrock call, `docs/ARCHITECTURE.md` records
  an estimate: ~8 Converse steps × (short prompt + capped `maxTokens`) + a handful of Titan
  embeds per incident ≈ low single-digit cents per triage; full build+demo cycle well under $10
  (A-6). Any single action projected over low-single-digit dollars is flagged before running.

---

## 13. Deliverables Checklist (mapped to submission requirements)

| Submission requirement | Deliverable | SC / FR |
|---|---|---|
| Agentic app using CockroachDB as memory | `memory/` vector recall + agent-run persistence | FR-3,6,7 |
| ≥2 CockroachDB tools | Vector index + ccloud (+ MCP + Skills) evidenced | SC-3 |
| ≥1 AWS service | Lambda + Bedrock + S3/CloudFront + SSM | §2 |
| Public demo URL | CloudFront dashboard, live | SC-4 |
| Working demo scenario | E2E "resolve A → fire B → cite A" | SC-1 |
| Resumability shown | Kill/resume + concurrent-delivery tests | SC-6 |
| Vector index really used | EXPLAIN index-scan assertion | SC-2 |
| Tests + lint + coverage | `pytest --cov` ≥80%, `ruff`, web lint | SC-5 |
| CI green on main | GitHub Actions | SC-7 |
| OSI license at root | `LICENSE` (MIT, A-7) | SC-8 |
| README tool/service checklist | `README.md` | SC-9 |
| Submission text / video script | `docs/DEVPOST.md`, `docs/VIDEO_SCRIPT.md` | Non-goal delivery |
| Acceptance mapping | `docs/ACCEPTANCE.md` | SC-3 |

---

## Revision Log

- **v1 (2026-07-20, architect):** Initial full design. Locked: Lambda Function URL; AWS SAM;
  `psycopg[binary]` v3; `uv`; React+Vite polling; Sonnet 4.6 + Titan Embed v2 (1024, cosine);
  SSM secrets; per-container single connection + reserved concurrency; step-checkpointed
  self-re-invoking agent loop for FR-7; no-FK on `memories.source_incident_id`; vector-index DDL
  flagged as a probe; no-memory baseline defined.
- **v1.1 (2026-07-20, architect):** Pinned exact Bedrock IDs with the required `us.`
  inference-profile prefix (bare Anthropic ID fails on-demand); Titan direct/1024-dim/normalized.
- **v1.2 (2026-07-20, architect) — plan-critic REVISE (78/100, 7 defects addressed):**
  - **D1 (Feasibility cap — vector DDL unprobed):** Replaced the guessed `WITH (metric='cosine')`
    DDL with the verified `vector_cosine_ops` opclass form; removed the hedge; recorded the
    orchestrator probe (default index = L2 = full-scan; opclass ⇒
    `memories@memories_embedding_cos_idx`; no cluster setting; background index-build **job
    fence**; recall verified verbatim) in §3.1/§3.2/§11 and risk R2.
  - **D2 (FR-7 idempotency key):** Added `run_id`/`step_index` to `incident_events` with partial
    `UNIQUE (run_id, step_index, event_type)`; event write folded into the same checkpoint txn
    (§3, §4.1–4.3).
  - **D3 (commit point):** `execute_tool` is now a **pure read** returning a write-descriptor;
    all DB effects commit together in one `run_in_txn(persist_step)` keyed `(run_id, step_index)`;
    `mark_state` replay of an applied transition is an idempotent no-op (§3.3, §4.1–4.3).
  - **D4 (concurrency):** Added a **run lease** (`locked_by`/`locked_until`) claimed
    transactionally at loop top; second concurrent invocation exits early; new
    `test_concurrent_delivery` asserts no doubled Bedrock calls (§3, §4.2–4.3, §7 M2, R6).
  - **D5 (prod vector index unverified):** Added the **M0.5 provision gate** (hard gate) — verify
    the vector index + SC-2 EXPLAIN on the real serverless cluster before further cloud build;
    contingency R2b (Standard-tier trial or documented brute-force degradation); noted provided
    creds/CA for cluster `<CRDB_CLUSTER_ID>-…`, host pending (§7, §10 R2b, §11).
  - **D6 (cost guardrail):** Added AWS Budgets $10 alarm (M0.5), a per-key **daily invocation
    ceiling** via `api_usage` counter in CRDB (429 before Bedrock), and risk R7 for public-key
    spend abuse (§2.4, §3, §9, §10).
  - **D7 (M3 assertion):** M3 verification is now a pass/fail test — recall of a known seeded
    incident must return similarity ≥ threshold, exit 0/1 (§7).
  - **Bedrock access:** Folded in the account-wide Anthropic-access block (Titan unaffected);
    mock-first ordering covers it; recovery check `aws bedrock-runtime converse` (R3b, §11).
