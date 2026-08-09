-- memory/schema.sql
-- DejaView data model (PLAN.md §3). All application objects live in schema `dejaview`.
-- Statements are idempotent (IF NOT EXISTS) so `memory/migrate.py` can be re-run safely.
--
-- CRDB conventions: UUID PKs via gen_random_uuid(); TIMESTAMPTZ DEFAULT now(); SERIALIZABLE
-- isolation (CRDB default) with a shared 40001 retry helper (memory/retry.py). FKs kept where
-- write volume is low and referential integrity aids correctness, dropped where they would
-- serialize hot paths or block standalone seed data (justified inline, per statement).

CREATE SCHEMA IF NOT EXISTS dejaview;

-- Incident header (FR-1/FR-4). `state` is validated against memory/state_transitions.py
-- BEFORE any write reaches SQL; the CHECK constraint is a defense-in-depth backstop.
CREATE TABLE IF NOT EXISTS dejaview.incidents (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  service     STRING NOT NULL,
  severity    STRING NOT NULL CHECK (severity IN ('sev1', 'sev2', 'sev3', 'sev4')),
  title       STRING NOT NULL,
  description STRING NOT NULL,
  state       STRING NOT NULL DEFAULT 'open'
              CHECK (state IN ('open', 'diagnosing', 'awaiting_human', 'mitigated', 'resolved', 'failed', 'stale')),
  metadata    JSONB NOT NULL DEFAULT '{}',
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS incidents_state_created_idx ON dejaview.incidents (state, created_at DESC);
-- The unfiltered "list all incidents" path (list_incidents(state=None), FR-8 default
-- dashboard view) has no `state` predicate to drive the index above, so it fell back to a
-- full table scan + sort (docs/COCKROACHDB_REVIEW.md §1, VERIFIED live: `spans: FULL SCAN`
-- against `incidents@incidents_pkey`, with CRDB's own optimizer recommending this exact
-- index). `created_at DESC` alone covers the unfiltered `ORDER BY created_at DESC LIMIT`
-- shape without needing the `state` leading column.
CREATE INDEX IF NOT EXISTS incidents_created_idx ON dejaview.incidents (created_at DESC);

-- Append-only audit timeline (FR-5). Monotonic per-incident seq computed inside the same
-- txn as the insert (memory/event_store.py). run_id/step_index carry agent-loop provenance
-- and make agent-originated writes idempotent under checkpoint replay (FR-7); NULL for
-- human/ingest events (no loop step).
CREATE TABLE IF NOT EXISTS dejaview.incident_events (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  incident_id UUID NOT NULL REFERENCES dejaview.incidents(id),  -- FK kept: low write volume, integrity matters
  run_id      UUID NULL,          -- dejaview.agent_runs.id when emitted by a loop step
  step_index  INT8 NULL,          -- the loop step that emitted it (NULL for human/ingest events)
  -- H3 (SECURITY.md §8 robustness review): disambiguates multiple events of the
  -- SAME event_type emitted within one step (e.g. propose_diagnosis + propose_remediation
  -- both write event_type='agent_message' in a single turn when Claude does parallel tool
  -- use). Assigned by agent/persist.py as the event descriptor's position within the step.
  ordinal     INT8 NOT NULL DEFAULT 0,
  seq         INT8 NOT NULL,
  event_type  STRING NOT NULL,    -- state_change | tool_call | agent_message | human_action | ingest
  payload     JSONB NOT NULL DEFAULT '{}',
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT incident_events_incident_seq_unique UNIQUE (incident_id, seq),
  -- Idempotency key for replayed agent writes: re-running step k re-inserts the same
  -- (run_id, step_index, event_type, ordinal) -> ON CONFLICT DO NOTHING makes replay a
  -- no-op. Partial unique so the many rows with NULL run_id (human/ingest) don't collide.
  CONSTRAINT incident_events_run_step_type_unique UNIQUE (run_id, step_index, event_type, ordinal) WHERE run_id IS NOT NULL
);

-- Forward-only upgrade guard for the H3 fix above (VERIFIED gap: `CREATE TABLE IF NOT
-- EXISTS` is a no-op against a table that already exists, so a cluster migrated BEFORE
-- commit 7000e62 added `ordinal` would keep the pre-ordinal shape forever — a fresh cluster
-- created from this file already has the column, so these statements are then no-ops
-- against it, not just against a re-run). Idempotent: `ADD COLUMN IF NOT EXISTS` and
-- `DROP CONSTRAINT IF EXISTS` + `CREATE UNIQUE INDEX IF NOT EXISTS` are all safe to
-- re-execute any number of times, in any order relative to the CREATE TABLE above.
ALTER TABLE dejaview.incident_events ADD COLUMN IF NOT EXISTS ordinal INT8 NOT NULL DEFAULT 0;
ALTER TABLE dejaview.incident_events DROP CONSTRAINT IF EXISTS incident_events_run_step_type_unique;
CREATE UNIQUE INDEX IF NOT EXISTS incident_events_run_step_type_unique
  ON dejaview.incident_events (run_id, step_index, event_type, ordinal) WHERE run_id IS NOT NULL;

-- Semantic memory (FR-3/FR-6). kind = episodic (incident summary) | procedural (what fixed it).
CREATE TABLE IF NOT EXISTS dejaview.memories (
  id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  kind               STRING NOT NULL CHECK (kind IN ('episodic', 'procedural')),
  -- NO hard FK on purpose: seed memories (FR-11) exist with no ingested incident row, and
  -- recall must never be blocked by incident-row lifecycle. Integrity enforced in app layer.
  source_incident_id UUID NULL,
  content            STRING NOT NULL,
  embedding          VECTOR(1024) NOT NULL,  -- Titan Embed v2 native 1024-dim, normalize=true
  metadata           JSONB NOT NULL DEFAULT '{}',  -- service, severity, tags, resolution_id
  created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Procedural memory detail (FR-6). One row per confirmed resolution.
CREATE TABLE IF NOT EXISTS dejaview.resolutions (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  incident_id     UUID NOT NULL REFERENCES dejaview.incidents(id),
  resolution_text STRING NOT NULL,
  resolved_by     STRING NOT NULL CHECK (resolved_by IN ('agent', 'human')),
  memory_id       UUID NULL,  -- the dejaview.memories row embedded from this resolution
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Agent-run header (FR-7): one per triage invocation. Also the concurrency lease (§4.3).
CREATE TABLE IF NOT EXISTS dejaview.agent_runs (
  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  incident_id  UUID NOT NULL REFERENCES dejaview.incidents(id),
  status       STRING NOT NULL DEFAULT 'running'
               CHECK (status IN ('running', 'awaiting_human', 'completed', 'failed')),
  step_index   INT8 NOT NULL DEFAULT 0,  -- highest committed step
  locked_by    STRING NULL,              -- invocation/container id currently holding the lease
  locked_until TIMESTAMPTZ NULL,         -- lease expiry; a stale lease can be reclaimed
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Append-only checkpoint of each loop step (FR-7). This IS the resumability substrate.
CREATE TABLE IF NOT EXISTS dejaview.agent_run_steps (
  run_id       UUID NOT NULL REFERENCES dejaview.agent_runs(id),
  step_index   INT8 NOT NULL,
  model_input  JSONB NOT NULL,  -- messages/tool state sent to Converse (summary, not full history dup)
  model_output JSONB NOT NULL,  -- assistant content blocks incl. tool_use
  tool_name    STRING NULL,
  tool_input   JSONB NULL,
  tool_result  JSONB NULL,      -- persisted BEFORE the next model call -> crash-safe
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (run_id, step_index)  -- replay in order; idempotent re-write guarded by PK
);

-- Per-API-key daily invocation ceiling (§9). Counter in CRDB — fits the memory-layer story.
CREATE TABLE IF NOT EXISTS dejaview.api_usage (
  api_key_hash STRING NOT NULL,
  day          DATE NOT NULL,
  count        INT8 NOT NULL DEFAULT 0,
  PRIMARY KEY (api_key_hash, day)
);

-- Vector index (§3.1, VERIFIED on local cockroach v26.2.3). The opclass is REQUIRED: a plain
--   CREATE VECTOR INDEX idx ON memories (embedding);
-- defaults to L2 and makes a cosine (<=>) recall a FULL SCAN (confirmed via EXPLAIN even with
-- 205 rows + fresh stats). The cosine opclass is what makes the index usable for recall.
-- CREATE VECTOR INDEX builds as a background job (NOTICE: waiting for job(s)); memory/migrate.py
-- polls SHOW JOBS until the build succeeds before any caller relies on EXPLAIN/recall.
CREATE VECTOR INDEX IF NOT EXISTS memories_embedding_cos_idx
  ON dejaview.memories (embedding vector_cosine_ops);
