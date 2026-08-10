"""Test-only helpers shared across unit and integration tests."""

from __future__ import annotations

import random

from memory.vector_store import EMBEDDING_DIM


def unit_vector(seed: int) -> list[float]:
    """Return a deterministic, L2-normalized `EMBEDDING_DIM`-dim vector for `seed`.

    Deterministic seeding gives reproducible fixtures (per PLAN.md R5 — demo-day
    determinism) without needing a real Titan Embed call in tests.
    """
    rng = random.Random(seed)
    raw = [rng.random() - 0.5 for _ in range(EMBEDDING_DIM)]
    norm = sum(x * x for x in raw) ** 0.5
    return [x / norm for x in raw]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Plain-Python cosine similarity between two equal-length vectors.

    Lets a test reason about vector RANKING deterministically without touching the
    database — e.g. constructing a fixture where a target vector is guaranteed, by
    construction rather than by chance, to rank outside a given `top_k` window.
    """
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(x * x for x in b) ** 0.5
    return dot / (norm_a * norm_b)
