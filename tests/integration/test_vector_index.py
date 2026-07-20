"""Integration: the vector index is genuinely used for recall, not a full scan (SC-2).

Verifies PLAN.md §3.1/§3.2 against a real local CockroachDB: `EXPLAIN` on the exact recall
query must show a `vector search` step against `memories@memories_embedding_cos_idx`, and
recall must return correct cosine similarity scores (FR-3).
"""

from __future__ import annotations

import math

import psycopg
import pytest

from memory import vector_store
from tests.helpers import unit_vector

pytestmark = pytest.mark.integration


def test_explain_shows_vector_index_scan_not_full_scan(db_conn: psycopg.Connection) -> None:
    query_embedding = unit_vector(seed=100)
    vector_store.insert_memory(
        db_conn, kind="episodic", content="seed memory for EXPLAIN", embedding=query_embedding
    )

    plan = vector_store.explain_recall(db_conn, query_embedding=query_embedding, top_k=5)

    assert "vector search" in plan, plan
    assert "memories_embedding_cos_idx" in plan, plan
    assert "full scan" not in plan.lower(), plan


def test_recall_returns_matches_ordered_by_descending_similarity(
    db_conn: psycopg.Connection,
) -> None:
    close = unit_vector(seed=1)
    far = unit_vector(seed=999)

    vector_store.insert_memory(db_conn, kind="episodic", content="close match", embedding=close)
    vector_store.insert_memory(db_conn, kind="episodic", content="far match", embedding=far)

    matches = vector_store.recall(db_conn, query_embedding=close, top_k=2)

    assert len(matches) == 2
    assert matches[0].content == "close match"
    assert math.isclose(matches[0].similarity, 1.0, abs_tol=1e-6)
    assert matches[0].similarity > matches[1].similarity


def test_recall_similarity_is_never_hidden_and_is_a_probability_like_score(
    db_conn: psycopg.Connection,
) -> None:
    embedding = unit_vector(seed=42)
    vector_store.insert_memory(db_conn, kind="procedural", content="a fix", embedding=embedding)

    matches = vector_store.recall(db_conn, query_embedding=embedding, top_k=1)

    assert len(matches) == 1
    assert hasattr(matches[0], "similarity")
    assert -1.0 <= matches[0].similarity <= 1.0 + 1e-9


def test_recall_respects_top_k(db_conn: psycopg.Connection) -> None:
    for seed in range(5):
        vector_store.insert_memory(
            db_conn, kind="episodic", content=f"memory {seed}", embedding=unit_vector(seed)
        )

    matches = vector_store.recall(db_conn, query_embedding=unit_vector(0), top_k=2)

    assert len(matches) == 2
