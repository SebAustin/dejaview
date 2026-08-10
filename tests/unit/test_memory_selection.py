"""Unit tests for `agent.memory_selection.best_procedural_fix` — the shared selection logic
used by both `agent.fake_client.RuleBasedLLMClient` and `chaos.baseline.MemoryAutopilotLLMClient`
to avoid grounding a remediation on an episodic symptom memory instead of a real fix.
"""

from __future__ import annotations

from agent.memory_selection import best_procedural_fix


def _match(**overrides: object) -> dict[str, object]:
    defaults: dict[str, object] = {
        "id": "m1",
        "kind": "episodic",
        "source_incident_id": "incident-1",
        "content": "some content",
        "similarity": 0.9,
    }
    defaults.update(overrides)
    return defaults


def test_returns_the_procedural_match_sharing_the_primarys_source_incident() -> None:
    primary = _match(id="episodic-1", kind="episodic", source_incident_id="incident-1")
    fix = _match(id="procedural-1", kind="procedural", source_incident_id="incident-1")
    other = _match(id="unrelated-procedural", kind="procedural", source_incident_id="incident-9")

    result = best_procedural_fix([primary, other, fix], primary)

    assert result is not None
    assert result["id"] == "procedural-1"


def test_returns_none_when_only_episodic_matches_exist() -> None:
    primary = _match(id="episodic-1", kind="episodic", source_incident_id="incident-1")
    other_episodic = _match(id="episodic-2", kind="episodic", source_incident_id="incident-1")

    result = best_procedural_fix([primary, other_episodic], primary)

    assert result is None


def test_returns_none_when_procedural_match_belongs_to_a_different_source_incident() -> None:
    primary = _match(id="episodic-1", kind="episodic", source_incident_id="incident-1")
    unrelated_fix = _match(id="procedural-1", kind="procedural", source_incident_id="incident-9")

    result = best_procedural_fix([primary, unrelated_fix], primary)

    assert result is None


def test_returns_none_on_an_empty_match_list() -> None:
    primary = _match(id="episodic-1", kind="episodic", source_incident_id="incident-1")

    assert best_procedural_fix([], primary) is None


def test_tolerates_matches_missing_the_kind_or_source_incident_id_keys() -> None:
    """`search_memory`'s real contract always includes both keys, but this helper should not
    crash on a hand-built test fixture (or a future caller) that omits them.
    """
    primary = _match(id="episodic-1", kind="episodic", source_incident_id="incident-1")
    malformed = {"id": "weird-1", "content": "no kind or source_incident_id here"}

    assert best_procedural_fix([primary, malformed], primary) is None
