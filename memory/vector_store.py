"""Vector memory store: `dejaview.memories` writes + cosine recall (FR-3, FR-6, PLAN.md §3.2).

Recall similarity is `1 - cosine_distance`, always surfaced alongside each match — never
hidden (FR-3). `explain_recall` runs the identical query prefixed with `EXPLAIN` so
`tests/integration/test_vector_index.py` can assert the plan uses the
`memories_embedding_cos_idx` vector index rather than a full scan (SC-2).

CockroachDB's VECTOR type has no registered psycopg adapter, so embeddings are formatted as
the `'[v1,v2,...]'::VECTOR(n)` literal CockroachDB expects and bound as an ordinary string
parameter — never string-concatenated with caller-controlled data.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import tuple_row
from psycopg.types.json import Jsonb

from memory.logging_config import get_logger
from memory.models import LinkedMemory, MemoryMatch
from memory.retry import run_in_txn, run_read

logger = get_logger(__name__)

EMBEDDING_DIM = 1024
VALID_KINDS = frozenset({"episodic", "procedural"})

_RECALL_SQL = """
SELECT
    m.id,
    m.kind,
    m.source_incident_id,
    m.content,
    m.metadata,
    1 - (m.embedding <=> %(query_vec)s::VECTOR(1024)) AS similarity,
    m.created_at
FROM dejaview.memories AS m
ORDER BY m.embedding <=> %(query_vec)s::VECTOR(1024)
LIMIT %(top_k)s
"""

#: Joins on `source_incident_id`, NOT a second vector search — this is the "find the fix
#: for the incidents we already recognized" half of recall (see
#: `agent.tools._search_memory`'s docstring for why symptom-similarity search alone can't
#: surface a procedural memory: fix text is semantically unlike symptom text, so it ranks
#: poorly against a symptom query no matter how large `top_k` is raised).
_PROCEDURAL_SIBLINGS_SQL = """
SELECT m.id, m.kind, m.source_incident_id, m.content, m.metadata, m.created_at
FROM dejaview.memories AS m
WHERE m.kind = 'procedural' AND m.source_incident_id = ANY(%(source_incident_ids)s)
"""


class ValidationError(ValueError):
    """Raised when memory/embedding input fails app-layer validation before hitting SQL."""


def vector_to_literal(embedding: Sequence[float]) -> str:
    """Format a Python float sequence as the CockroachDB `'[v1,v2,...]'` VECTOR literal.

    Raises:
        ValidationError: wrong dimensionality or a non-finite component.
    """
    if len(embedding) != EMBEDDING_DIM:
        raise ValidationError(
            f"embedding must have {EMBEDDING_DIM} dimensions, got {len(embedding)}"
        )
    for value in embedding:
        if not math.isfinite(value):
            raise ValidationError("embedding components must be finite floats")
    return "[" + ",".join(repr(float(value)) for value in embedding) + "]"


def _row_to_match(row: tuple[Any, ...]) -> MemoryMatch:
    (id_, kind, source_incident_id, content, metadata, similarity, created_at) = row
    return MemoryMatch(
        id=id_,
        kind=kind,
        source_incident_id=source_incident_id,
        content=content,
        metadata=metadata or {},
        similarity=float(similarity),
        created_at=created_at,
    )


def _row_to_linked_memory(row: tuple[Any, ...]) -> LinkedMemory:
    (id_, kind, source_incident_id, content, metadata, created_at) = row
    return LinkedMemory(
        id=id_,
        kind=kind,
        source_incident_id=source_incident_id,
        content=content,
        metadata=metadata or {},
        created_at=created_at,
    )


def insert_memory(
    conn: psycopg.Connection,
    *,
    kind: str,
    content: str,
    embedding: Sequence[float],
    source_incident_id: UUID | None = None,
    metadata: dict[str, Any] | None = None,
    max_retries: int | None = None,
) -> UUID:
    """Insert a new memory row (episodic incident summary or procedural resolution).

    Args:
        conn: An open psycopg connection.
        kind: `episodic` or `procedural`.
        content: The memory's text content (what gets embedded and recalled).
        embedding: A 1024-dim vector (Titan Embed v2, normalized).
        source_incident_id: The incident this memory originated from, or None for seed data
            (FR-11) — deliberately no DB-level FK; see `memory/schema.sql`.
        metadata: Optional structured metadata (service, severity, tags, resolution_id).
        max_retries: Optional override for the 40001 retry budget.

    Returns:
        The new memory row's id.

    Raises:
        ValidationError: `kind` is unknown, `content` is empty, or `embedding` is malformed.
    """
    if kind not in VALID_KINDS:
        raise ValidationError(f"kind must be one of {sorted(VALID_KINDS)}, got {kind!r}")
    if not content or not content.strip():
        raise ValidationError("content must be a non-empty string")
    vector_literal = vector_to_literal(embedding)

    def _txn(cur: psycopg.Cursor) -> UUID:
        cur.execute(
            """
            INSERT INTO dejaview.memories (kind, source_incident_id, content, embedding, metadata)
            VALUES (%s, %s, %s, %s::VECTOR(1024), %s)
            RETURNING id
            """,
            (kind, source_incident_id, content, vector_literal, Jsonb(metadata or {})),
        )
        return cur.fetchone()[0]

    kwargs = {} if max_retries is None else {"max_retries": max_retries}
    memory_id = run_in_txn(conn, _txn, **kwargs)
    logger.info("memory_inserted", memory_id=str(memory_id), kind=kind)
    return memory_id


def recall(
    conn: psycopg.Connection,
    *,
    query_embedding: Sequence[float],
    top_k: int = 5,
) -> Sequence[MemoryMatch]:
    """Return the `top_k` memories most similar to `query_embedding` (FR-3).

    Read-only; ordered by cosine distance ascending (= similarity descending) so the
    `ORDER BY ... LIMIT` shape is what makes CockroachDB choose the vector index scan
    (SC-2) instead of a full table scan.

    Args:
        conn: An open psycopg connection.
        query_embedding: A 1024-dim vector to search against.
        top_k: Maximum number of matches to return.

    Returns:
        Matches ordered by descending similarity, each carrying its cosine similarity score.
    """
    if top_k <= 0:
        raise ValidationError("top_k must be positive")
    vector_literal = vector_to_literal(query_embedding)

    def _read(cur: psycopg.Cursor) -> list[tuple[Any, ...]]:
        cur.execute(_RECALL_SQL, {"query_vec": vector_literal, "top_k": top_k})
        return cur.fetchall()

    rows = run_read(conn, _read, row_factory=tuple_row)
    return [_row_to_match(row) for row in rows]


def find_procedural_siblings(
    conn: psycopg.Connection,
    *,
    source_incident_ids: Sequence[UUID],
) -> Sequence[LinkedMemory]:
    """Return every `procedural` memory whose `source_incident_id` is in `source_incident_ids`
    — the recorded fixes for the incidents `recall` just recognized, fetched by linkage
    rather than by re-searching the vector index for fix text (which ranks poorly against a
    symptom query no matter how large `top_k` is — the defect this function exists to route
    around; see `agent.tools._search_memory`).

    One query for the whole batch, not one per source incident id — callers should collect
    every distinct `source_incident_id` from a `recall` result and pass them all here once.

    Args:
        conn: An open psycopg connection.
        source_incident_ids: Distinct incident ids to find procedural memories for. An empty
            sequence short-circuits to `[]` without touching the database.

    Returns:
        Matching `procedural` memories in no particular order (there is no similarity to
        order by); a caller that wants a specific order should sort itself.
    """
    if not source_incident_ids:
        return []

    def _read(cur: psycopg.Cursor) -> list[tuple[Any, ...]]:
        cur.execute(_PROCEDURAL_SIBLINGS_SQL, {"source_incident_ids": list(source_incident_ids)})
        return cur.fetchall()

    rows = run_read(conn, _read, row_factory=tuple_row)
    return [_row_to_linked_memory(row) for row in rows]


def explain_recall(
    conn: psycopg.Connection,
    *,
    query_embedding: Sequence[float],
    top_k: int = 5,
) -> str:
    """Run `EXPLAIN` on the exact recall query and return the plan as one string (SC-2).

    Used by `tests/integration/test_vector_index.py` to assert the plan contains
    `vector search` / `memories_embedding_cos_idx` rather than a full scan.
    """
    vector_literal = vector_to_literal(query_embedding)

    def _read(cur: psycopg.Cursor) -> list[tuple[Any, ...]]:
        cur.execute(f"EXPLAIN {_RECALL_SQL}", {"query_vec": vector_literal, "top_k": top_k})
        return cur.fetchall()

    rows = run_read(conn, _read, row_factory=tuple_row)
    return "\n".join(str(row[0]) for row in rows)


__all__ = [
    "EMBEDDING_DIM",
    "VALID_KINDS",
    "ValidationError",
    "explain_recall",
    "find_procedural_siblings",
    "insert_memory",
    "recall",
    "vector_to_literal",
]
