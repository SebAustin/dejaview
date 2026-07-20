"""Unit tests for `memory.vector_store` pure-logic pieces (no DB)."""

from __future__ import annotations

import math

import pytest

from memory.vector_store import EMBEDDING_DIM, ValidationError, insert_memory, vector_to_literal
from tests.helpers import unit_vector


def test_vector_to_literal_formats_a_bracketed_comma_separated_list() -> None:
    embedding = [0.1] * EMBEDDING_DIM
    literal = vector_to_literal(embedding)
    assert literal.startswith("[")
    assert literal.endswith("]")
    assert literal.count(",") == EMBEDDING_DIM - 1


def test_vector_to_literal_round_trips_realistic_values() -> None:
    embedding = unit_vector(seed=7)
    literal = vector_to_literal(embedding)
    parsed = [float(v) for v in literal.strip("[]").split(",")]
    assert len(parsed) == EMBEDDING_DIM
    assert all(math.isclose(a, b) for a, b in zip(parsed, embedding, strict=True))


def test_vector_to_literal_rejects_wrong_dimensionality() -> None:
    with pytest.raises(ValidationError, match="1024 dimensions"):
        vector_to_literal([0.1, 0.2, 0.3])


def test_vector_to_literal_rejects_non_finite_components() -> None:
    embedding = [0.0] * EMBEDDING_DIM
    embedding[0] = float("nan")
    with pytest.raises(ValidationError, match="finite"):
        vector_to_literal(embedding)

    embedding[0] = float("inf")
    with pytest.raises(ValidationError, match="finite"):
        vector_to_literal(embedding)


def test_insert_memory_rejects_unknown_kind_before_touching_the_connection() -> None:
    with pytest.raises(ValidationError, match="kind"):
        insert_memory(
            conn=None,  # type: ignore[arg-type]
            kind="not_a_kind",
            content="some content",
            embedding=unit_vector(seed=1),
        )


def test_insert_memory_rejects_empty_content_before_touching_the_connection() -> None:
    with pytest.raises(ValidationError, match="content"):
        insert_memory(
            conn=None,  # type: ignore[arg-type]
            kind="episodic",
            content="   ",
            embedding=unit_vector(seed=1),
        )
