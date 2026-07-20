"""M3 verification (PLAN.md §7): recall of a known seeded incident returns similarity above
the configured threshold — a pass/fail assertion (exit 0/1 via pytest), not observational.

Uses `agent.fake_client.fake_embed` (deterministic, no live AWS — Bedrock is always mocked
in CI per PLAN.md §8) in place of a real Titan Embed v2 call. This is the same recall path
(`memory.vector_store.recall`, the cosine-index query) real embeddings would exercise; only
the embedding SOURCE is faked, matching PLAN.md R5's "deterministic seed data... so recall
is stable offline" mitigation.
"""

from __future__ import annotations

import psycopg
import pytest

from agent.config import SIMILARITY_THRESHOLD
from agent.fake_client import fake_embed
from memory import vector_store

pytestmark = pytest.mark.integration

# A known prior incident (what "we've seen this before" means) and a new, similarly-worded
# incident that should recall it — deliberately high word overlap, matching PLAN.md R5's
# determinism mitigation (this is the same fixture pairing validated in
# tests/unit/test_fake_client.py::test_fake_embed_similar_texts_are_more_similar...).
_SEEDED_INCIDENT_TEXT = (
    "Database connection pool exhausted on checkout-api: max_connections limit reached, "
    "requests timing out, latency spiking"
)
_NEW_INCIDENT_QUERY_TEXT = (
    "checkout-api database connection pool exhausted again: max_connections limit reached, "
    "requests timing out, latency spiking"
)
_KNOWN_RESOLUTION_TEXT = "raised max_connections from 100 to 400 and added a circuit breaker"


def test_recall_of_a_known_seeded_incident_meets_the_similarity_threshold(
    db_conn: psycopg.Connection,
) -> None:
    """The SC-1/M3 money-shot assertion: a new incident's recall query must surface the
    seeded precedent with `similarity >= SIMILARITY_THRESHOLD` — pass/fail, not eyeballed.
    """
    seed_embedding = fake_embed(_SEEDED_INCIDENT_TEXT)
    seed_memory_id = vector_store.insert_memory(
        db_conn,
        kind="episodic",
        content=_SEEDED_INCIDENT_TEXT,
        embedding=seed_embedding,
        metadata={"service": "checkout-api", "severity": "sev2"},
    )
    # A resolution for that same precedent, also recallable (FR-6).
    resolution_embedding = fake_embed(_KNOWN_RESOLUTION_TEXT)
    vector_store.insert_memory(
        db_conn,
        kind="procedural",
        content=_KNOWN_RESOLUTION_TEXT,
        embedding=resolution_embedding,
        metadata={"service": "checkout-api"},
    )

    query_embedding = fake_embed(_NEW_INCIDENT_QUERY_TEXT)
    matches = vector_store.recall(db_conn, query_embedding=query_embedding, top_k=5)

    assert matches, "expected at least one recall match"
    top_match = matches[0]

    assert top_match.id == seed_memory_id, (
        f"expected the seeded incident ({seed_memory_id}) to be the top recall match, "
        f"got {top_match.id} (similarity={top_match.similarity})"
    )
    assert top_match.similarity >= SIMILARITY_THRESHOLD, (
        f"recall similarity {top_match.similarity} did not clear the configured threshold "
        f"{SIMILARITY_THRESHOLD} — the agent could not honestly say 'we've seen this before'"
    )
    print(
        f"PASS: recalled memory {top_match.id} with similarity {top_match.similarity:.4f} "
        f">= threshold {SIMILARITY_THRESHOLD}"
    )


def test_recall_below_threshold_is_an_honest_no_precedent_signal(
    db_conn: psycopg.Connection,
) -> None:
    """The flip side of the same contract (PLAN.md prompt rule §4/agent/prompts.py): an
    unrelated seeded memory must NOT clear the threshold for an unrelated query — the agent
    must be able to honestly say "first time we've seen this".
    """
    vector_store.insert_memory(
        db_conn,
        kind="episodic",
        content=_SEEDED_INCIDENT_TEXT,
        embedding=fake_embed(_SEEDED_INCIDENT_TEXT),
    )
    unrelated_query = "TLS certificate expired on the payments gateway causing handshake failures"

    matches = vector_store.recall(db_conn, query_embedding=fake_embed(unrelated_query), top_k=1)

    assert matches[0].similarity < SIMILARITY_THRESHOLD
