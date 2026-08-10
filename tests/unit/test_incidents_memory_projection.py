"""Unit tests for `api.incidents._project_memory_matches` — the dashboard-facing collapse of
`search_memory`'s raw match list (which legitimately contains a linked procedural sibling as
its OWN entry, see `agent/tools.py::_search_memory`) into one card per recalled incident.

Regression coverage for the live-observed defect (found by browser testing, not this suite,
three times before): every recognized incident rendered TWICE in the "Recalled Memories"
panel (its episodic and procedural memories as two same-similarity cards), and the episodic
card's "What fixed it last time" callout showed the SYMPTOM text, not a fix.
"""

from __future__ import annotations

from typing import Any

from api.incidents import _project_memory_matches

_EPISODIC_ID = "episodic-1"
_PROCEDURAL_ID = "procedural-1"
_SOURCE_INCIDENT_ID = "incident-1"


def _episodic_match(**overrides: Any) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "id": _EPISODIC_ID,
        "kind": "episodic",
        "source_incident_id": _SOURCE_INCIDENT_ID,
        "content": "Database connection pool exhausted on checkout-api: max_connections "
        "limit of 100 reached, requests timing out.",
        "metadata": {"service": "checkout-api", "severity": "sev1"},
        "similarity": 0.968325,
        "retrieved_via": "vector_search",
        "created_at": "2026-08-01T00:00:00+00:00",
    }
    defaults.update(overrides)
    return defaults


def _linked_procedural_match(**overrides: Any) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "id": _PROCEDURAL_ID,
        "kind": "procedural",
        "source_incident_id": _SOURCE_INCIDENT_ID,
        "content": "Raised max_connections from 100 to 400 and added a circuit breaker on "
        "the checkout-api connection pool.",
        "metadata": {"service": "checkout-api"},
        "similarity": 0.968325,  # copied from the linking match — not its own score
        "retrieved_via": "linked_to_match",
        "linked_from_match_id": _EPISODIC_ID,
        "created_at": "2026-07-01T00:00:00+00:00",
    }
    defaults.update(overrides)
    return defaults


def test_collapses_an_episodic_plus_linked_procedural_pair_into_one_entry() -> None:
    episodic = _episodic_match()
    procedural = _linked_procedural_match()

    projected = _project_memory_matches([episodic, procedural])

    assert len(projected) == 1


def test_resolution_text_comes_from_the_procedural_memory_never_the_episodic_content() -> None:
    episodic = _episodic_match()
    procedural = _linked_procedural_match()

    (entry,) = _project_memory_matches([episodic, procedural])

    assert entry["resolution"] is not None
    assert entry["resolution"]["text"] == procedural["content"]
    assert entry["resolution"]["text"] != entry["content"]
    assert entry["resolution"]["memory_id"] == _PROCEDURAL_ID


def test_projected_entry_keeps_the_episodic_matchs_real_similarity_and_content() -> None:
    episodic = _episodic_match()
    procedural = _linked_procedural_match()

    (entry,) = _project_memory_matches([episodic, procedural])

    assert entry["id"] == _EPISODIC_ID
    assert entry["kind"] == "episodic"
    assert entry["content"] == episodic["content"]
    assert entry["similarity"] == episodic["similarity"]


def test_no_procedural_sibling_leaves_resolution_none_not_a_symptom_fallback() -> None:
    episodic = _episodic_match()

    (entry,) = _project_memory_matches([episodic])

    assert entry["resolution"] is None
    # The defect this guards against: a caller reaching for `entry["content"]` as if it were
    # a fix. Assert the raw ingredient for that mistake isn't silently smuggled into
    # `resolution` some other way.
    assert entry.get("resolution") != {"memory_id": episodic["id"], "text": episodic["content"]}


def test_one_entry_per_distinct_source_incident_across_multiple_recalled_incidents() -> None:
    incident_a_episodic = _episodic_match(id="a-episodic", source_incident_id="incident-a")
    incident_a_procedural = _linked_procedural_match(
        id="a-procedural", source_incident_id="incident-a", linked_from_match_id="a-episodic"
    )
    incident_b_episodic = _episodic_match(
        id="b-episodic", source_incident_id="incident-b", similarity=0.7
    )

    projected = _project_memory_matches(
        [incident_a_episodic, incident_a_procedural, incident_b_episodic]
    )

    source_ids = {entry["source_incident_id"] for entry in projected}
    assert len(projected) == 2
    assert source_ids == {"incident-a", "incident-b"}
    by_source = {entry["source_incident_id"]: entry for entry in projected}
    assert by_source["incident-a"]["resolution"]["text"] == incident_a_procedural["content"]
    assert by_source["incident-b"]["resolution"] is None


def test_memories_with_no_source_incident_id_pass_through_ungrouped_with_no_resolution() -> None:
    seed_memory = _episodic_match(id="seed-1", source_incident_id=None)

    (entry,) = _project_memory_matches([seed_memory])

    assert entry["source_incident_id"] is None
    assert entry["resolution"] is None


def test_empty_input_returns_empty_list() -> None:
    assert _project_memory_matches([]) == []


def test_a_procedural_memory_that_ranks_in_vector_search_directly_is_not_self_referenced() -> None:
    """Edge case: if a procedural memory's OWN content ranks well enough to be found by
    vector search directly (rather than via the `source_incident_id` link), with no episodic
    sibling anywhere in the result, it becomes the card itself — `resolution` must stay
    `None` rather than pointing back at itself (that would be a no-op duplication, not a
    genuine second source of fix text)."""
    procedural_only = _linked_procedural_match(retrieved_via="vector_search")
    del procedural_only["linked_from_match_id"]

    (entry,) = _project_memory_matches([procedural_only])

    assert entry["resolution"] is None
