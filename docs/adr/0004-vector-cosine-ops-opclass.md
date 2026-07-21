# ADR-0004: Require the `vector_cosine_ops` opclass on the vector index

## Context

`memories.embedding` is queried by cosine distance (`embedding <=> $1`, on Titan's normalized
1024-dim output — cosine similarity equals dot product for unit vectors). CockroachDB
supports `CREATE VECTOR INDEX` with an optional operator class controlling the distance
metric the index is built for.

During M1, the naive DDL —

```sql
CREATE VECTOR INDEX idx ON memories (embedding);
```

— was probed locally against `cockroach` v26.2.3 before being trusted. **It silently builds
an L2 (Euclidean) index by default.** Querying it with the cosine operator (`<=>`) still
returns *correct* similarity values — the math is right — but the query planner cannot use an
L2 index to satisfy an `ORDER BY embedding <=> $1` (cosine) query, so it falls back to a
**full table scan**. This was confirmed with `EXPLAIN`, not assumed: at 205 rows with fresh
table statistics, the plan showed a full scan, not a vector-search step. This is the kind of
bug that is invisible in a correctness test (matches and scores still look right) and only
shows up under `EXPLAIN` or at a table size large enough for the performance gap to matter —
exactly the trap a hackathon judge running `EXPLAIN` on the recall query would catch, and
exactly the trap SC-2 ("the vector index is actually used for recall, not a full table scan")
exists to prevent.

## Decision

Always specify the opclass explicitly:

```sql
CREATE VECTOR INDEX memories_embedding_cos_idx
  ON dejaview.memories (embedding vector_cosine_ops);
```

With the opclass, `EXPLAIN` on the exact recall query
(`memory/vector_store.py::recall`) shows a genuine `vector search` step against
`memories@memories_embedding_cos_idx` under a lookup join — asserted by
`tests/integration/test_vector_index.py::test_explain_shows_vector_index_scan_not_full_scan`
and re-verified manually while writing `docs/ARCHITECTURE.md`.

A second gotcha in the same area: `CREATE VECTOR INDEX` builds as a **background job**
(`NOTICE: waiting for job(s)`), not synchronously. `memory/migrate.py` polls `SHOW JOBS` /
`crdb_internal.jobs` until the build job reports `succeeded` before the migration is
considered complete — a fresh, still-building index can itself still full-scan a query issued
too early, which would otherwise look like an intermittent, hard-to-reproduce failure.

## Consequences

**Positive:**
- Recall stays index-backed as the memory table grows past the seeded ~20-row demo corpus —
  the property SC-2 exists to guarantee, not just an implementation detail.
- The failure mode this avoids (silently-correct-but-full-scanning recall) is exactly the
  kind of thing that would pass every functional test and only surface as "why is this slow /
  why does EXPLAIN not show my index" days later — worth documenting explicitly for anyone
  else building on CockroachDB's vector index feature.

**Negative / accepted trade-offs:**
- One more thing a schema author has to remember and get right — there's no compile-time or
  migration-time guard against writing the opclass-less form again in a future table; the
  test suite is the guard (`tests/integration/test_vector_index.py`), not the schema itself.
- The index-build job-polling adds a small amount of migration latency (waiting for
  `SHOW JOBS` to settle) versus a purely synchronous `CREATE INDEX`; accepted because relying
  on EXPLAIN/recall before the build job finishes is itself a source of flaky, hard-to-debug
  failures.
