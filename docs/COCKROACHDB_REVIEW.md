# CockroachDB Expert Review — DejaView Memory Layer

**Scope:** `memory/schema.sql`, `memory/retry.py`, `memory/connection.py`, `memory/vector_store.py`,
`agent/persist.py`, and the query patterns in `memory/incident_store.py`, `memory/event_store.py`,
`memory/run_store.py`, `memory/run_step_store.py`, `memory/resolution_store.py`, `memory/usage_store.py`.

**Method:** static review against CockroachDB idioms (distributed SQL schema design, SERIALIZABLE
retry semantics, psycopg driver patterns), cross-checked against current CockroachDB docs, and
**empirically verified** against a local single-node cluster (`cockroach v26.2.3`, matching the
version already pinned in the codebase's own schema comments) using `memory/schema.sql` applied
verbatim, seeded data, and `EXPLAIN`. Findings marked **[VERIFIED]** were reproduced live during
this review, not inferred from documentation alone.

**Overall assessment:** this is an unusually careful CockroachDB implementation for a hackathon
project — UUID PKs, a real client-side 40001 retry helper with full-jitter backoff, idempotent
checkpoint writes keyed to natural business identity, and a migration runner that polls background
schema-change jobs before declaring the vector index usable. The team clearly already tested several
of the trickiest CRDB-specific behaviors themselves (see the `schema.sql` comment on lines 105–110
about the vector index opclass, and `tests/integration/test_vector_index.py` /
`tests/integration/test_retry_real_conflict.py`, which hit a real cluster rather than mocking). The
findings below are the genuine gaps and risks found on top of that baseline — one MEDIUM (missing
index causing a full scan on an unfiltered dashboard query), one MEDIUM (vector search + metadata
filtering has no efficient path today), one MEDIUM (lease fencing gap in `agent/persist.py`), and a
handful of LOW/production-hardening items. Nothing CRITICAL or HIGH.

---

## 1. `memory/schema.sql`

### Confirmed correct / idiomatic

- **UUID PKs via `gen_random_uuid()`** on every table (`incidents`, `incident_events`, `memories`,
  `resolutions`, `agent_runs`) is exactly right for CRDB: UUIDv4 is uniformly random across the
  128-bit space, so inserts spread evenly across ranges instead of hammering the single
  right-most range a monotonic `SERIAL`/`BIGSERIAL` would create. No sequential-UUID (UUIDv7 /
  timestamp-prefixed) hotspot risk here — confirmed correct.
- **`agent_run_steps` composite PK `(run_id, step_index)`** is the right shape for "many small
  ordered groups": `run_id` (random UUID) is the leading column so writes distribute across
  ranges by run, while `step_index` only needs to be sequential *within* a single run's narrow
  key range, which is normal contention (one Lambda writing one run at a time under the lease),
  not a cluster-wide hotspot.
- **Partial unique index** `incident_events_run_step_type_unique UNIQUE (run_id, step_index,
  event_type) WHERE run_id IS NOT NULL` — CockroachDB supports partial indexes (incl. partial
  *unique* indexes) with full Postgres-equivalent semantics; this is not an accidentally-Postgres-
  only construct. Using it to exclude the many NULL-`run_id` human/ingest rows from the uniqueness
  check, while still giving agent-originated writes a real idempotency key, is a correct and
  idiomatic use of the feature.
- **Vector index opclass** — `CREATE VECTOR INDEX ... ON dejaview.memories (embedding
  vector_cosine_ops)`. The schema comment's claim ("a plain `CREATE VECTOR INDEX` defaults to L2
  and makes a cosine `<=>` recall a full scan") is accurate: CRDB vector indexes default to
  `vector_l2_ops`; the opclass must match the distance operator used at query time or the index
  can't be used for that operator's `ORDER BY`. **[VERIFIED]** — see §4 below, where `EXPLAIN` on
  the live schema shows the recall query hitting `vector search` against
  `memories@memories_embedding_cos_idx`, not a full scan.
- **`CREATE VECTOR INDEX` builds asynchronously** as a background job, and `memory/migrate.py`
  correctly polls `SHOW JOBS` (not `crdb_internal.jobs`, which is access-restricted on recent
  versions) until the job's `SCHEMA CHANGE`/`NEW SCHEMA CHANGE` types succeed before returning.
  **[VERIFIED]** — on the live cluster the vector index build showed up as job type `NEW SCHEMA
  CHANGE`, which is exactly the type `migrate.py`'s `_FENCED_JOB_TYPES` includes. This is a real,
  non-obvious correctness requirement (a freshly-created, still-building vector index will
  silently full-scan until the build completes) and the code handles it properly.
- **One DDL statement per implicit transaction** in `memory/migrate.py::apply_schema` — the
  connection is opened with `autocommit=True` specifically for the migration runner (per
  `connection.py`'s `connect(..., autocommit=...)` docstring), and each statement is executed
  individually rather than wrapped in an explicit `BEGIN...COMMIT` block. This is the correct CRDB
  pattern (DDL is not transactional the way Postgres's is; bundling multiple DDLs in one explicit
  transaction is a common Postgres-migration anti-pattern that doesn't port cleanly).
- **FK placement is deliberate and reasonable**: FKs from `incident_events`, `resolutions`, and
  `agent_runs` to `incidents(id)`, and `agent_run_steps` to `agent_runs(id)`, are all low-write-
  volume, non-hot-path relationships where referential integrity is worth the join-existence check
  on write. The one deliberately-dropped FK (`memories.source_incident_id`) is justified inline
  with a real reason (seed memories with no incident row must never be blocked) rather than
  dropped reflexively.
- **`INT8` for `seq`/`step_index`** — correct choice; CRDB's default `INT` is already 64-bit, and
  being explicit here is fine style, not a Postgres-ism that misbehaves.
- **JSONB for `metadata`/`payload`/`model_input`/`model_output`** — appropriate for
  variable-shape, mostly-write-once-read-whole blobs that aren't queried by individual key at
  scale; no complaint here.

### Findings

**[MEDIUM] `incidents_state_created_idx` doesn't cover the unfiltered "list all incidents"
query — it falls back to a full table scan. [VERIFIED]**

`memory/incident_store.py::list_incidents` has two shapes:

```sql
-- filtered (state is not None)
SELECT ... FROM dejaview.incidents WHERE state = %s ORDER BY created_at DESC LIMIT %s
-- unfiltered (state is None) -- e.g. the default incident-list/dashboard view (FR-8)
SELECT ... FROM dejaview.incidents ORDER BY created_at DESC LIMIT %s
```

The only non-PK index is `incidents_state_created_idx (state, created_at DESC)`. With `state`
as the leading column, that index gives an efficient scan **only when the query filters on
`state`**. The unfiltered call has no way to use it for the `ORDER BY created_at DESC` — CockroachDB
must scan the whole table and sort.

Reproduced against a live cluster (2,000 seeded rows, `ANALYZE`d):

```
=== FILTERED (state = 'open') ===
• index join
└── • scan
      table: incidents@incidents_state_created_idx
      spans: [/'open' - /'open']

=== UNFILTERED (no state predicate) ===
• top-k
│ order: -created_at, k: 50
└── • scan
      table: incidents@incidents_pkey
      spans: FULL SCAN                 <-- 100% of the table, every call
      estimated row count: 2,000

index recommendations: 1
  CREATE INDEX ON defaultdb.dejaview.incidents (created_at DESC)
    STORING (service, severity, title, description, state, metadata, updated_at);
```

CockroachDB's own optimizer flags this and recommends the fix, which is worth taking as-is (or a
lighter non-covering version if index-maintenance cost matters more than avoiding the lookup
join):

```sql
CREATE INDEX IF NOT EXISTS incidents_created_idx ON dejaview.incidents (created_at DESC);
```

At 2,000 rows this scan is cheap; it will not stay cheap as incident history accumulates over the
life of a real deployment (this table is designed to grow indefinitely — FR-11's seed corpus plus
every real incident ever triaged), and it runs on every hit to whatever endpoint backs the default
incident list view. Low effort, real fix — this is the single clearest "wrong index for the actual
query pattern" finding in the schema.

**[LOW] Two index-covering opportunities, lower priority than the above.**

- The filtered `list_incidents` path does an `index join` back to the primary index for
  `service, severity, title, description, metadata, updated_at` (everything not in the
  `state, created_at` index key). Bounded by `LIMIT 50`, so the extra lookups are cheap today;
  worth adding a `STORING (...)` clause to `incidents_state_created_idx` (as CRDB's own
  recommendation above already includes) only if this becomes a hot, high-QPS endpoint.
- `resolutions.memory_id` has no FK to `memories(id)`, unlike `incidents.id` FKs elsewhere in the
  schema. Given the two-phase write pattern (`create_resolution` then `link_memory` after the
  Bedrock embed call — see `memory/resolution_store.py`), the memory row already exists by the
  time `memory_id` is set, so an FK here would be safe to add and would close a small integrity
  gap. Not urgent — `link_memory` is the only writer of this column and it's application-code
  controlled.

**[INFO] No multi-region schema constructs (`REGIONAL BY ROW`, survival goals) — correctly out of
scope.** This is a single-region hackathon deployment; nothing here needs `REGIONAL BY ROW` today.
Flagging only so it's an explicit, deliberate non-decision if this project's schema is reused as a
multi-region starting point later — the current schema would need per-table locality decisions
first (see `cockroachdb:designing-multi-region-applications`).

---

## 2. `memory/retry.py`

### Confirmed correct

- **Retries the whole transaction body, not the last statement.** `run_in_txn`'s loop re-invokes
  `fn(cur)` from scratch inside a fresh `with conn.cursor()` block on every attempt, after an
  explicit `conn.rollback()`. This is the correct shape — CRDB's SERIALIZABLE isolation means a
  40001 can be raised on any statement in the transaction, and the only safe recovery is redoing
  the whole transaction against a fresh read snapshot, not resuming from where it failed.
- **No `SAVEPOINT cockroach_restart` usage.** The old pre-20.1 CRDB "advanced client-side retry"
  pattern (`SAVEPOINT cockroach_restart` / `RELEASE SAVEPOINT cockroach_restart`) is correctly
  absent. Plain `BEGIN`/`COMMIT`/`ROLLBACK` retry (what this code does) has been the recommended
  pattern for a long time now; using the old savepoint dance here would just be unnecessary
  complexity, not a correctness requirement.
- **Exponential backoff with full jitter**, capped: `random.uniform(0, min(2.0, 0.05 * 2**attempt))`.
  This is the textbook shape (`AWS re:Invent`/CRDB docs both converge on full-jitter over
  equal-jitter or no-jitter for exactly this reason — it avoids synchronized retry storms across
  concurrent callers). The base (50ms) and ceiling (2s) are sensibly small for a Lambda-backed API
  with a hard wall-clock budget, rather than the more generic "up to 15s" examples sometimes shown
  in generic CRDB retry-loop samples — appropriate tuning for this deployment shape, not a copy-paste
  default.
- **Correct SQLSTATE check.** `is_serialization_failure` checks `getattr(exc, "sqlstate", None) ==
  "40001"` against any `psycopg.Error`, not just `psycopg.errors.SerializationFailure` by class —
  robust to psycopg wrapping/version differences, and confirmed to actually fire under a **real**
  concurrent conflict, not just a mocked one: `tests/integration/test_retry_real_conflict.py` races
  8 threads on real connections against `usage_store.increment_and_get_usage` on the *same*
  `(api_key_hash, day)` row and asserts zero lost updates. That's the right way to test this —
  most retry helpers only get unit-tested against an injected exception.
- **Non-retryable errors propagate immediately** (`if not retryable: raise`), and retryable errors
  that exhaust the budget raise a distinct `RetryExhaustedError` wrapping the cause rather than
  silently swallowing or returning a sentinel. Good error-handling hygiene.

### Findings

**[LOW] 40003 (ambiguous / statement completion unknown) is not retried, and given how the app is
built, it safely could be.**

`run_in_txn` retries only on SQLSTATE `40001`. `40003` (transaction status unknown — e.g. the
gateway node lost contact with the client mid-commit) is rare but real in CRDB, and today it
propagates as a hard failure with no retry. That's a defensible conservative default in general
(you don't know if the write landed), but *every* write path that goes through `run_in_txn` in
this codebase is already keyed to be idempotent under blind retry:

- `agent_run_steps` insert: `ON CONFLICT (run_id, step_index) DO NOTHING`
- `incident_events` insert: `ON CONFLICT (run_id, step_index, event_type) WHERE run_id IS NOT NULL
  DO NOTHING`
- `incidents.state` transition: no-op if already at the target state
- `api_usage` increment: the one exception — a blind retry of an ambiguous `40003` here *could*
  double-count, since `count = count + 1` has no idempotency key

So retrying `40003` would be safe (and arguably strictly better — avoids surfacing a spurious 5xx
to the Lambda handler on a truly rare, often-transient condition) everywhere except
`usage_store.increment_and_get_usage`. Given that one exception, the pragmatic fix isn't "retry
40003 everywhere," it's either (a) leave it as-is and document that ambiguous failures are
intentionally treated as hard failures cluster-wide for simplicity, or (b) let call sites opt in
(e.g. an `idempotent: bool` flag on `run_in_txn`) if this ever shows up in production error rates.
Not urgent; noting it because the current behavior is a real, if minor, missed opportunity given
how carefully everything else here was made idempotent.

---

## 3. `memory/connection.py`

### Confirmed correct

- **One module-global connection per warm Lambda container, not a pool.** This is the right call
  for this deployment shape, and the docstring's reasoning is correct: a Lambda container
  processes one invocation at a time, so an in-process connection pool (HikariCP-style sizing,
  `4 * cores`, etc. — the generic JDBC guidance) would just hold idle connections against
  CockroachDB Serverless's per-cluster connection ceiling for no benefit. Total concurrent
  connections are bounded by Lambda reserved concurrency instead, which is the correct lever at
  this layer.
- **Liveness check before reuse** (`SELECT 1`, then `conn.rollback()` to close the implicit txn it
  opened) with transparent reconnect on a dead connection — correct pattern for a connection that
  might have gone stale between invocations (idle timeout server-side, node restart, etc.), which
  is a real risk for a connection held across separate Lambda invocations rather than opened fresh
  per-request.
- **`sslmode=verify-full`/`verify-ca` enforcement is the right choice and correctly fails
  closed.** `_assert_tls_enforced` allow-lists only `localhost`/`127.0.0.1`/`::1` for
  unverified/no TLS, and raises `InsecureConnectionError` for anything else unless the DSN
  explicitly requests certificate-verified TLS. `verify-full` (hostname + CA chain verification) is
  the correct mode for CockroachDB Cloud — `require`/`prefer` would encrypt the wire but not stop a
  MITM presenting an arbitrary cert, which is exactly the gap this code closes. This is meaningfully
  better than most sample code, which often stops at `sslmode=require`.
- **`application_name` tagging** (`_APP_NAME`, defaulting to `"dejaview"`) on every connection —
  good practice, makes the connection identifiable in the CockroachDB DB Console / `SHOW SESSIONS`
  when debugging.

### Findings

**[MEDIUM — production hardening] No `statement_timeout` or `idle_in_transaction_session_timeout`
set anywhere on the connection.**

Neither `connect()` nor the DSN examples this code expects set a statement timeout or an
idle-in-transaction timeout. For a Lambda-backed service this matters more than it would for a
long-lived server process:

- If a Lambda execution is killed mid-transaction (platform-enforced timeout, e.g. hitting the
  function's configured timeout while inside `run_in_txn`'s `fn(cur)`), the connection is simply
  abandoned — `conn.rollback()` in the `except` block never runs. The transaction's write intents
  linger until CRDB's own transaction-liveness/heartbeat mechanism notices the coordinator is gone
  and another transaction pushes it, which is bounded but not instant, and can add latency to
  concurrent writers touching the same rows (`agent_runs` lease row, the `incident_events`
  `next_seq` computation for the same incident, etc.) in the interim.
- A pathological or hung query (e.g. a bad connection pool interaction, a runaway retry loop with a
  bug) has nothing stopping it from running indefinitely against the connection.

Recommend setting both via the DSN or immediately after `connect()`, sized to comfortably fit
inside the Lambda function's configured timeout:

```sql
SET statement_timeout = '10s';
SET idle_in_transaction_session_timeout = '5s';
```

(or the equivalent `options=-c statement_timeout=10000` DSN query parameters). This is a genuine
gap relative to CRDB's own serverless/Lambda guidance, not a nitpick — it's the standard
"defense in depth" pairing with the lease's own `locked_until` expiry (`agent_runs.locked_until`,
`DEFAULT_LEASE_SECONDS = 90` in `memory/run_store.py`), which already assumes a stuck holder can be
reclaimed but currently relies entirely on the *lease* timing out, not the underlying SQL session.

**[LOW] `ConnectionManager` is thread-safe (`threading.Lock`) but Lambda containers are
single-threaded per invocation by design — this is defensive, not wrong.** Worth a one-line comment
noting it's there for safety against any future concurrent-invocation-within-one-container usage
(e.g. Lambda SnapStart, provisioned concurrency with async handlers) rather than a currently-live
requirement, so a future reader doesn't wonder if it's dead code.

---

## 4. `memory/vector_store.py`

### Confirmed correct

- **The recall query shape is exactly the idiomatic, index-friendly CRDB vector search pattern:**
  `ORDER BY embedding <=> $1 LIMIT k` with a matching `vector_cosine_ops` index. **[VERIFIED]** —
  reproduced against a live cluster with real 1024-dim normalized vectors:

  ```
  • top-k (k: 5)
  └── • render
      └── • lookup join (memories@memories_pkey)
          └── • vector search
                table: memories@memories_embedding_cos_idx
                target count: 5
  ```

  No full scan. This confirms both the schema's opclass choice (§1) and the query's `ORDER BY ...
  LIMIT` shape are working together correctly — either one wrong (`vector_l2_ops` opclass, or a
  `WHERE`/aggregate query shape instead of `ORDER BY ... LIMIT`) would silently degrade to a full
  scan, which is the real-world anti-pattern this design avoids.
- **`explain_recall` runs the literal same SQL text prefixed with `EXPLAIN`** rather than a
  hand-maintained duplicate query — this is the right way to keep a regression test
  (`tests/integration/test_vector_index.py::test_explain_shows_vector_index_scan_not_full_scan`)
  honest; a divergent "test query" vs. "real query" is a common way these assertions silently stop
  meaning anything over time.
- **Embeddings are bound as parameters, never string-concatenated**, despite CockroachDB's `VECTOR`
  type having no native psycopg adapter — `vector_to_literal` builds the `'[v1,v2,...]'` literal
  from a `Sequence[float]` that's already been dimension- and finiteness-validated
  (`ValidationError` on the wrong length or a non-finite component), then the whole literal is
  passed as an ordinary bound string parameter and cast server-side (`%s::VECTOR(1024)`). No SQL
  injection surface here even though the type lacks first-class driver support.
- **`1 - cosine_distance` similarity is always computed and returned**, never hidden behind a
  threshold filter — matches the stated FR-3 requirement and avoids a common RAG anti-pattern
  (silently dropping "low confidence" matches inside the query rather than letting the caller see
  and reason about the score).

### Findings

**[MEDIUM] Combining a metadata filter with vector search has no efficient path today, and if one
is added naively it will silently defeat the vector index. [VERIFIED]**

The current `recall()` has no filtering at all — it searches the entire `memories` table. That's
fine for today's scope, but the review explicitly asked about combining a metadata filter with
vector search, because this is exactly the kind of feature that gets bolted on later (e.g. "recall
only memories for this `service`" or "only `procedural` memories"). Reproduced the naive approach
against the live cluster — filtering on the existing `metadata` JSONB column:

```sql
SELECT m.id, 1 - (m.embedding <=> $1) AS similarity
FROM dejaview.memories AS m
WHERE m.metadata->>'service' = 'checkout'
ORDER BY m.embedding <=> $1
LIMIT 5;
```

```
• top-k
└── • render
    └── • filter: (metadata->>'service') = 'checkout'
        └── • scan
              table: memories@memories_pkey
              spans: FULL SCAN              <-- vector index not used at all
```

The vector index is dropped entirely — CRDB falls back to a full table scan, computes the distance
for every row, then filters. This is the "silently full-scan" anti-pattern the review was
specifically asked to check for, and it's real: nothing about this query looks wrong at a glance,
it just doesn't use the index once a non-indexed predicate sits between the scan and the
`ORDER BY`.

CockroachDB's answer to this is **prefix columns on the vector index** — an equality-filterable
column placed before the vector column in the index definition, e.g.:

```sql
CREATE VECTOR INDEX ON dejaview.memories (service, embedding vector_cosine_ops);
-- query must then filter with `WHERE service = 'checkout'` (equality or IN, not JSONB ->>)
-- for the prefix constraint to activate the index
```

Verified this actually restores index usage (separate test table, `service` as a real column
rather than buried in JSONB):

```
• top-k
└── • render
    └── • lookup join
        └── • vector search
              table: memories_prefix_test@..._service_embedding_idx
              target count: 5
              prefix spans: [/'checkout' - /'checkout']
```

**Recommendation, if/when filtered recall is built:** don't filter on `metadata->>'service'`
(JSONB) — promote the field(s) that will actually be filtered on (most likely `service`, possibly
`kind`) to real columns on `memories` and add them as prefix columns to a new vector index (or
recreate `memories_embedding_cos_idx` with the prefix). Prefix columns only activate the index when
constrained to a specific value (equality or `IN`), so this only helps point/small-set filters, not
range predicates — which matches the likely "recall for this service" use case well.

**[LOW] Search-quality tuning is available but unused — fine for current scale, worth knowing
about before scale-testing.** CockroachDB's vector index exposes a `vector_search_beam_size`
session setting (default 32) trading recall accuracy for latency/CPU, plus index-level
`min_partition_size`/`max_partition_size`. None are set here, which is the right default for a
205-row seed corpus (per the schema comment) — there's nothing to tune yet. Worth revisiting if the
corpus grows into the tens of thousands of memories and recall quality/latency needs measurement;
not a finding against the current code.

---

## 5. `agent/persist.py`

### Confirmed correct

- **Single `run_in_txn` wraps the entire checkpoint**: the `agent_run_steps` insert, every
  `incident_events` write from `descriptors`, any `incidents.state` update, and the
  `agent_runs.step_index`/`status` advance all happen against the *same cursor* inside one
  transaction. This is the right shape for "either the whole step is durable or none of it is" —
  there's no multi-statement/multi-transaction window where a crash could leave, say, the step
  checkpointed but the state change lost (or vice versa).
- **Idempotent under retry *and* under crash-replay, for the right reason.** Two different
  failure modes are both handled correctly, and by different mechanisms:
  - A CRDB `40001` mid-transaction: `run_in_txn` reruns `_txn` from scratch in a fresh transaction.
    Nothing has committed yet from the aborted attempt, so re-running `insert_run_step_cur`,
    `append_event_cur`, etc. behaves exactly as if this were the first attempt.
  - A crash *after* commit but before the caller learns about it (e.g. Lambda killed after the
    CRDB commit returns but before the response is processed), followed by an at-least-once
    redelivery that calls `persist_step` again for the *same* `(run_id, step_index)`: this time the
    transaction runs to completion, but `insert_run_step_cur`'s `ON CONFLICT (run_id, step_index)
    DO NOTHING` makes the checkpoint insert a no-op, and `append_event_cur`'s partial-unique
    `ON CONFLICT ... DO NOTHING` does the same for any events tied to that step — both correctly
    return `None`/no event rather than erroring or duplicating. `PersistedStep.step is None` on a
    deduped replay is a clean, checkable signal for the caller.
- **`update_incident_state_cur` takes a real row lock (`SELECT ... FOR UPDATE`) before deciding
  whether to write**, and treats "already at target state" as a no-op rather than an error. Under
  SERIALIZABLE isolation this is what actually protects the `incidents.state` column from two
  concurrent steps racing a transition — the `FOR UPDATE` forces a real conflict (and thus a
  40001-driven retry via `run_in_txn`) for two transactions trying to move the same incident's
  state concurrently, rather than relying on optimistic detection alone.

### Findings

**[MEDIUM] The run lease (`agent_runs.locked_by`/`locked_until`) is not re-verified inside the
same transaction that commits the step — a lease-expiry race can let two writers both commit for
the same `(run_id, step_index)`.**

`persist_step`'s transaction has no reference to which lease holder is calling it — `run_id` and
`step_index` are the only identity carried through. The lease itself (`claim_lease` /
`memory/run_store.py`) is claimed and checked in a *separate*, earlier transaction, not as part of
the same atomic unit as the checkpoint write. Concretely, this sequence is possible:

1. Container A claims the lease (`locked_until = now() + 90s`), starts processing step `k`
   (including a slow Bedrock call — the actual model turn happens *outside* the DB transaction, per
   the loop design, so it's not bounded by anything CRDB controls).
2. The lease expires (Bedrock is slow, a GC pause, a network blip) before A calls `persist_step`.
3. Container B (a Lambda retry, or a legitimately new invocation) calls `claim_lease`, succeeds
   (the `WHERE locked_until IS NULL OR locked_until < now()` predicate is now satisfied), and starts
   processing the *same* step `k` from scratch.
4. Both A and B eventually call `persist_step(run_id, step_index=k, ...)`.

Because `agent_run_steps`'s PK is `(run_id, step_index)` with `ON CONFLICT DO NOTHING`, only the
first committer's step row actually lands — that part is safe. But `insert_run_step_cur` returning
`None` for the loser doesn't stop the rest of `_txn`: `append_event_cur` and
`advance_step_cur` still run unconditionally for whichever of A/B's transaction commits second (as
long as it doesn't lose a *different* real conflict, e.g. via the `state_change` `FOR UPDATE` path
above). If A and B computed different `next_status`/event payloads (plausible — a zombie A that
hung on a slow Bedrock call may have produced a stale or different model turn than B's fresh one),
whichever commits last silently overwrites `agent_runs.step_index`/`status` with its own view,
regardless of whether it "won" the checkpoint race.

This is a lease-fencing gap, not a raw SQL bug — CRDB is doing exactly what it's told. The fix is to
make the lease ownership part of the same atomic write as the step commit (a proper fencing token),
e.g. thread the lease `holder` through `persist_step` and change `advance_step_cur`'s `UPDATE` to:

```sql
UPDATE dejaview.agent_runs
SET step_index = %s, status = %s, updated_at = now()
WHERE id = %s AND locked_by = %s AND locked_until > now()
RETURNING ...
```

...and treat a `0`-row result (lease no longer held) as "abandon this step, don't advance" rather
than the current unconditional `WHERE id = %s`. That turns the whole `_txn` into a genuine
compare-and-swap on lease ownership, entirely within the transaction CRDB already retries on
conflict — no new infrastructure needed, just a stricter `WHERE` clause on a statement that's
already there. Whether this is worth doing before the hackathon deadline depends on how likely
concurrent/duplicate Lambda invocations are in the demo path (at-least-once delivery + a
long-enough Bedrock call is the realistic trigger) — flagging it because it's the one place in the
reviewed code where "idempotent under retry" and "correct under concurrent execution" are not
quite the same guarantee, and the code comments elsewhere in this codebase are careful enough about
that distinction that it's worth calling out explicitly here.

---

## Summary Table

| # | File | Finding | Severity | Verified live? |
|---|------|---------|----------|-----------------|
| 1 | `memory/schema.sql` | `list_incidents(state=None)` full-scans; missing `(created_at DESC)` index | MEDIUM | Yes |
| 2 | `memory/schema.sql` | `resolutions.memory_id` has no FK (minor integrity gap) | LOW | No |
| 3 | `memory/retry.py` | 40003 not retried, though every write except `api_usage` counter is idempotent enough to allow it | LOW | No |
| 4 | `memory/connection.py` | No `statement_timeout`/`idle_in_transaction_session_timeout` | MEDIUM | No (design review) |
| 5 | `memory/vector_store.py` | Metadata-filtered recall has no efficient path; naive JSONB filter defeats the vector index | MEDIUM | Yes |
| 6 | `agent/persist.py` | Run lease not re-verified inside the checkpoint transaction (fencing gap under lease expiry + concurrent invocation) | MEDIUM | No (design review) |

**Confirmed correct / idiomatic (no action needed):** `gen_random_uuid()` PKs throughout;
`agent_run_steps` composite-key shape; partial unique index for idempotent event replay; vector
index opclass (`vector_cosine_ops`) and `ORDER BY ... LIMIT` query shape; async vector-index build
correctly fenced by `migrate.py`'s job polling; one-DDL-per-transaction migration pattern; FK
placement; whole-transaction 40001 retry with full-jitter backoff; no legacy `SAVEPOINT
cockroach_restart` pattern; real (not just mocked) concurrent-conflict test coverage; single
module-global connection per Lambda container instead of an in-process pool; `sslmode=verify-full`
enforcement with fail-closed behavior; parameterized `VECTOR` literals despite no native psycopg
adapter; atomic single-transaction checkpoint commit in `agent/persist.py`; row-level locking
(`SELECT ... FOR UPDATE`) for the one column (`incidents.state`) that genuinely needs it.

---

## Production Recommendations for CockroachDB Cloud Serverless

1. **Set `statement_timeout` and `idle_in_transaction_session_timeout`** on every connection (see
   §3) — the single highest-value addition given the Lambda deployment shape.
2. **Add the missing `(created_at DESC)` index** (§1) before incident volume grows past what a
   full scan comfortably tolerates; cheap to do now, more disruptive as a hotfix once the
   dashboard query is slow in front of a live demo/audience.
3. **Decide the filtered-recall story explicitly** (§4) before building it — promote whatever
   field(s) recall will filter on (`service` is the obvious first candidate) to a real column and
   use prefix columns on the vector index, rather than reaching for `metadata->>'field'` and
   discovering the full-scan regression later.
4. **Lease fencing** (§5) — low effort, closes a real (if narrow) correctness gap under Lambda
   at-least-once delivery combined with a slow upstream (Bedrock) call.
5. **Monitor via `SHOW STATISTICS`/`ANALYZE` cadence** — none of the tables here have huge
   cardinality yet, but `incidents` and `memories` are both designed to grow unboundedly
   (FR-11 seed corpus + every real triage). CockroachDB Cloud auto-collects stats by default; worth
   confirming that's still true for the target cluster tier rather than assuming it, since stale
   stats are what silently turns a correct query plan into a bad one over time.
6. **`vector_search_beam_size`** — no action needed today (§4), but worth a one-line runbook note
   for whoever operates this post-hackathon: if recall latency or quality complaints show up once
   the memory corpus is large, this session setting (default 32) is the first knob to reach for
   before considering index rebuild parameters.
7. **CockroachDB Cloud connection ceiling** — the "one connection per warm container" design (§3)
   is correct, but its safety depends entirely on Lambda reserved concurrency being configured to
   stay under the cluster's connection limit for the chosen Serverless tier. That's an infra
   setting outside the reviewed files; worth a cross-check against `infra/template.yaml` (SAM) at
   deploy time, not assumed from the application code alone.

---

*Review conducted using the CockroachDB Agent Skills Repo (schema/query design review workflow),
with live verification against a local `cockroach v26.2.3` single-node cluster running the
project's actual `memory/schema.sql`. All `EXPLAIN` output shown above is real, not illustrative.*
