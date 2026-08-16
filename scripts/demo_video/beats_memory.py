"""Pure evidence-collection for B1 (memory before) and B2 (the vector index is real).

No printing, no sleeping — `scripts/demo_video/runner.py` handles pacing/output;
`tests/integration/test_demo_video_beats.py` exercises these directly against a real local
CockroachDB.
"""

from __future__ import annotations

import psycopg

from agent.fake_client import fake_embed
from chaos.seed import DEFAULT_CORPUS_SIZE, DEFAULT_SEED, SeededSummary, seed_database
from memory import resolution_store, vector_store
from scripts.demo_video.evidence import ExampleResolution, MemoryBeforeEvidence, VectorIndexEvidence

#: How many example past resolutions B1 prints — the anchor plus this many others, capped by
#: however many non-anchor incidents were actually seeded.
_EXAMPLE_COUNT = 3


def _count(conn: psycopg.Connection, sql: str) -> int:
    with conn.cursor() as cur:
        cur.execute(sql)
        return cur.fetchone()[0]


def _example_for(conn: psycopg.Connection, summary: SeededSummary) -> ExampleResolution:
    resolutions = resolution_store.get_resolutions_for_incident(conn, summary.incident_id)
    resolution_text = resolutions[-1].resolution_text if resolutions else "(no resolution on file)"
    return ExampleResolution(
        incident_id=summary.incident_id,
        service=summary.service,
        title=summary.title,
        resolution_text=resolution_text,
        days_ago=summary.days_ago,
        is_anchor=summary.is_anchor,
    )


def collect_memory_before(
    conn: psycopg.Connection,
    *,
    seed: int = DEFAULT_SEED,
    corpus_size: int = DEFAULT_CORPUS_SIZE,
    live_embeddings: bool = False,
) -> MemoryBeforeEvidence:
    """B1: seed a believable incident corpus (idempotent — safe to re-run against the same
    database) and report back what's now there: how many incidents/memories exist, how many
    are already resolved, and a handful of real example past resolutions.
    """
    summaries = seed_database(
        conn, seed=seed, corpus_size=corpus_size, live_embeddings=live_embeddings
    )
    anchor = next(s for s in summaries if s.is_anchor)
    others = [s for s in summaries if not s.is_anchor][: _EXAMPLE_COUNT - 1]
    examples = [_example_for(conn, anchor), *(_example_for(conn, s) for s in others)]

    return MemoryBeforeEvidence(
        seed=seed,
        total_incidents=_count(conn, "SELECT count(*) FROM dejaview.incidents"),
        total_memories=_count(conn, "SELECT count(*) FROM dejaview.memories"),
        resolved_incidents=_count(
            conn, "SELECT count(*) FROM dejaview.incidents WHERE state = 'resolved'"
        ),
        anchor_incident_id=anchor.incident_id,
        examples=examples,
    )


def collect_vector_index_proof(conn: psycopg.Connection, *, query_text: str) -> VectorIndexEvidence:
    """B2: run the EXACT recall query prefixed with `EXPLAIN` and check the plan uses the
    `memories_embedding_cos_idx` vector index rather than a full scan (SC-2) — the single
    most important proof for judges, made unmissable rather than asserted in prose.
    """
    embedding = fake_embed(query_text)
    plan = vector_store.explain_recall(conn, query_embedding=embedding, top_k=5)
    return VectorIndexEvidence(
        query_text=query_text,
        explain_plan=plan,
        uses_vector_index=("vector search" in plan and "memories_embedding_cos_idx" in plan),
        is_full_scan=("full scan" in plan.lower()),
    )


__all__ = ["collect_memory_before", "collect_vector_index_proof"]
