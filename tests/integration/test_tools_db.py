"""Integration tests for the DB-touching tools (`search_memory`, `get_incident`) — the two
`execute_tool` branches `tests/unit/test_tools.py` can't cover with `conn=None`.
"""

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from agent.fake_client import FakeLLMClient
from agent.memory_selection import best_procedural_fix
from agent.tools import GET_INCIDENT, SEARCH_MEMORY, execute_tool
from memory import incident_store, vector_store
from tests.helpers import cosine_similarity, unit_vector

pytestmark = pytest.mark.integration


class _FixedEmbedClient:
    """Test-only `LLMClient` stand-in whose `embed()` always returns the SAME pre-chosen
    vector, regardless of query text. The real bag-of-words `agent.fake_client.fake_embed`
    can't guarantee a memory ranks at a PRECISE position relative to others (word overlap
    doesn't translate to a controllable ranking) — this lets a test place the query at an
    exact point in embedding space and reason about ranking deterministically.
    """

    def __init__(self, vector: list[float]) -> None:
        self._vector = vector

    def embed(self, text: str) -> list[float]:
        del text  # ignored by design — this fake always returns the same fixed vector
        return self._vector


def test_search_memory_returns_matches_with_similarity_and_threshold_flag(
    db_conn: psycopg.Connection,
) -> None:
    embedding = unit_vector(seed=1)
    vector_store.insert_memory(
        db_conn, kind="episodic", content="a past incident", embedding=embedding
    )
    llm = FakeLLMClient()  # embed() is deterministic bag-of-words; query round-trips fine
    incident_store.create_incident(
        db_conn, service="api", severity="sev2", title="t", description="d"
    )

    result, descriptor = execute_tool(
        db_conn,
        incident_id="00000000-0000-0000-0000-000000000000",
        tool_name=SEARCH_MEMORY,
        tool_input={"query_text": "a past incident", "top_k": 3},
        llm_client=llm,
        similarity_threshold=0.75,
    )

    assert descriptor.kind == "none"  # pure read
    assert "matches" in result
    assert "threshold" in result and result["threshold"] == 0.75
    assert "any_above_threshold" in result
    # recall_latency_ms bug fix: a real wall-clock measurement of the vector_store.recall
    # call, persisted into the same tool_result the dashboard's memory panel reads.
    assert isinstance(result["recall_latency_ms"], int | float)
    assert result["recall_latency_ms"] > 0
    for match in result["matches"]:
        assert match["created_at"]  # required on the frontend's MemoryMatch type


def test_search_memory_defaults_top_k_when_omitted(db_conn: psycopg.Connection) -> None:
    for seed in range(3):
        vector_store.insert_memory(
            db_conn, kind="episodic", content=f"memory {seed}", embedding=unit_vector(seed)
        )
    llm = FakeLLMClient()

    result, _descriptor = execute_tool(
        db_conn,
        incident_id="00000000-0000-0000-0000-000000000000",
        tool_name=SEARCH_MEMORY,
        tool_input={"query_text": "memory 0"},
        llm_client=llm,
        similarity_threshold=0.75,
    )

    assert len(result["matches"]) <= 5  # default top_k


def test_get_incident_returns_found_true_for_a_real_incident(db_conn: psycopg.Connection) -> None:
    incident = incident_store.create_incident(
        db_conn, service="api", severity="sev1", title="t", description="d"
    )

    result, descriptor = execute_tool(
        db_conn,
        incident_id=incident.id,
        tool_name=GET_INCIDENT,
        tool_input={"incident_id": str(incident.id)},
        llm_client=None,
        similarity_threshold=0.75,
    )

    assert descriptor.kind == "none"
    assert result["found"] is True
    assert result["id"] == str(incident.id)
    assert result["state"] == "open"


def test_get_incident_returns_found_false_for_an_unknown_id(db_conn: psycopg.Connection) -> None:
    unknown_id = "11111111-1111-1111-1111-111111111111"
    result, _descriptor = execute_tool(
        db_conn,
        incident_id=unknown_id,
        tool_name=GET_INCIDENT,
        tool_input={"incident_id": unknown_id},
        llm_client=None,
        similarity_threshold=0.75,
    )
    assert result["found"] is False


def _first_n_noise_seeds_ranked_above(
    query_vector: list[float], floor_similarity: float, count: int
) -> list[int]:
    """Deterministically find `count` distinct `unit_vector` seeds whose cosine similarity
    to `query_vector` is strictly greater than `floor_similarity` — used to build a fixture
    where a target vector is guaranteed, BY CONSTRUCTION (not by chance), to rank below a
    known set of `count` decoys. Seed selection is a pure function of `unit_vector`'s own
    deterministic PRNG, so this is exactly as reproducible across runs as `unit_vector` itself.
    """
    found: list[int] = []
    seed = 1000  # disjoint from every other seed range this test file uses
    while len(found) < count:
        if cosine_similarity(query_vector, unit_vector(seed)) > floor_similarity:
            found.append(seed)
        seed += 1
    return found


def test_search_memory_surfaces_a_procedural_fix_that_ranks_outside_the_raw_vector_top_k(
    db_conn: psycopg.Connection,
) -> None:
    """Reproduces the verifier's live defect precisely (HIGH, blocking): a procedural (fix)
    memory's OWN embedding is far from the symptom query in vector space — fix text is
    semantically unlike symptom text — so on raw cosine similarity alone it ranks OUTSIDE
    `top_k`, while its EPISODIC sibling (same `source_incident_id`) ranks #1. The verifier
    confirmed raising `top_k` does not fix this (a wider window just admits procedurals from
    an unrelated scenario) — the only fix is following the `source_incident_id` link from the
    episodic match that DID rank well, which is what `search_memory` now does.

    Before the fix: `result["matches"]` never contained the fix (it wasn't in the raw top_k),
    so `best_procedural_fix` always returned `None` for this incident, even though a real fix
    was on file. After the fix: `search_memory` fetches it by linkage regardless of its own
    rank, and `best_procedural_fix` finds it.
    """
    query_vector = unit_vector(seed=1)
    fix_vector = unit_vector(seed=999)
    fix_similarity_to_query = cosine_similarity(query_vector, fix_vector)
    top_k = 5

    incident = incident_store.create_incident(
        db_conn,
        service="inventory-service",
        severity="sev2",
        title="inventory-service memory leak",
        description="heap usage climbing, OOM-killed and restarted twice",
    )

    episodic_id = vector_store.insert_memory(
        db_conn,
        kind="episodic",
        content="inventory-service heap usage climbing, OOM-killed and restarted twice",
        embedding=query_vector,  # identical to the query -> similarity 1.0, guaranteed rank #1
        source_incident_id=incident.id,
    )
    fix_id = vector_store.insert_memory(
        db_conn,
        kind="procedural",
        content=("Found an unbounded in-memory cache with no eviction policy; added an LRU cap"),
        embedding=fix_vector,
        source_incident_id=incident.id,
    )
    # Fill every remaining top_k slot with decoys deterministically constructed to outrank
    # the fix, so it genuinely falls outside the raw top_k window (not just probably).
    decoy_seeds = _first_n_noise_seeds_ranked_above(
        query_vector, fix_similarity_to_query, count=top_k - 1
    )
    for seed in decoy_seeds:
        vector_store.insert_memory(
            db_conn,
            kind="procedural",
            content=f"unrelated fix for a different scenario #{seed}",
            embedding=unit_vector(seed),
        )

    # Confirm the fixture actually exercises the ranking condition: the fix must NOT be in
    # the raw vector top_k on its own similarity. If this assertion ever fails, the fixture
    # (not the production code) needs adjusting — the test would otherwise pass for the
    # wrong reason (fix happened to rank in top_k anyway).
    raw_matches = vector_store.recall(db_conn, query_embedding=query_vector, top_k=top_k)
    assert fix_id not in {m.id for m in raw_matches}, (
        "test setup bug: the procedural fix must rank outside the raw vector top_k"
    )
    assert len(raw_matches) == top_k

    llm = _FixedEmbedClient(query_vector)
    result, descriptor = execute_tool(
        db_conn,
        incident_id=incident.id,
        tool_name=SEARCH_MEMORY,
        tool_input={"query_text": "inventory-service memory leak", "top_k": top_k},
        llm_client=llm,
        similarity_threshold=0.75,
    )
    assert descriptor.kind == "none"

    matches: list[dict[str, Any]] = result["matches"]
    fix_matches = [m for m in matches if m["id"] == str(fix_id)]
    assert len(fix_matches) == 1, (
        "the linked procedural fix must be surfaced even though it ranked outside raw top_k"
    )
    fix_match = fix_matches[0]
    assert fix_match["kind"] == "procedural"
    assert fix_match["source_incident_id"] == str(incident.id)
    assert fix_match["retrieved_via"] == "linked_to_match"
    assert fix_match["linked_from_match_id"] == str(episodic_id)
    # Honest similarity semantics: this entry has no cosine distance of its own — it must
    # carry the LINKING match's score, not a fabricated one.
    assert fix_match["similarity"] == matches[0]["similarity"]

    # The episodic memory still ranks #1 on genuine vector similarity, unaffected.
    primary = matches[0]
    assert primary["id"] == str(episodic_id)
    assert primary["retrieved_via"] == "vector_search"

    # And the exact regression this defect caused: best_procedural_fix now finds the fix.
    fix = best_procedural_fix(matches, primary)
    assert fix is not None
    assert fix["id"] == str(fix_id)
    assert "LRU cap" in fix["content"]


def test_search_memory_procedural_linkage_is_one_extra_query_not_n_plus_one(
    db_conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Efficiency requirement: linkage must be ONE query for the whole top_k batch, not one
    query per match. Four episodic memories are pinned EXACTLY on the query vector (cosine
    similarity 1.0, the global maximum), so they deterministically fill every raw top_k slot
    and their four procedural fixes (different, non-maximal-similarity embeddings) are all
    pushed outside the raw vector top_k — the exact condition `find_procedural_siblings`
    exists to route around, batched for all four matches at once.
    """
    query_vector = unit_vector(seed=1)
    incident_ids = []
    for i in range(4):
        incident = incident_store.create_incident(
            db_conn, service="svc", severity="sev3", title=f"t{i}", description=f"d{i}"
        )
        incident_ids.append(incident.id)
        vector_store.insert_memory(
            db_conn,
            kind="episodic",
            content=f"symptom {i}",
            embedding=query_vector,
            source_incident_id=incident.id,
        )
        vector_store.insert_memory(
            db_conn,
            kind="procedural",
            content=f"fix {i}",
            embedding=unit_vector(seed=2000 + i),
            source_incident_id=incident.id,
        )

    call_count = 0
    original = vector_store.find_procedural_siblings

    def _counting_find_procedural_siblings(*args: Any, **kwargs: Any) -> Any:
        nonlocal call_count
        call_count += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(
        vector_store, "find_procedural_siblings", _counting_find_procedural_siblings
    )

    llm = _FixedEmbedClient(query_vector)
    result, _descriptor = execute_tool(
        db_conn,
        incident_id=incident_ids[0],
        tool_name=SEARCH_MEMORY,
        tool_input={"query_text": "symptom", "top_k": 4},
        llm_client=llm,
        similarity_threshold=0.75,
    )

    assert call_count == 1, "linkage lookup must be a single batched query, not N+1"
    raw_matches = result["matches"][:4]
    assert all(m["kind"] == "episodic" for m in raw_matches), (
        "test setup bug: all four raw top_k slots must be the tied-at-1.0 episodic memories"
    )
    fix_ids = {m["id"] for m in result["matches"] if m["retrieved_via"] == "linked_to_match"}
    assert len(fix_ids) == 4, "every episodic match's procedural sibling must be linked in"
