"""Unit tests for `agent.prompts.build_system_prompt`."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from agent.prompts import build_system_prompt
from memory.models import Incident

_NOW = datetime.now(tz=UTC)


def _incident(**overrides: object) -> Incident:
    defaults = {
        "id": uuid4(),
        "service": "checkout-api",
        "severity": "sev2",
        "title": "DB pool exhausted",
        "description": "connections maxed out",
        "state": "diagnosing",
        "metadata": {},
        "created_at": _NOW,
        "updated_at": _NOW,
    }
    defaults.update(overrides)
    return Incident(**defaults)


def test_prompt_includes_incident_fields_verbatim() -> None:
    incident = _incident()
    prompt = build_system_prompt(incident, similarity_threshold=0.75, max_steps=8)
    assert str(incident.id) in prompt
    assert "checkout-api" in prompt
    assert "sev2" in prompt
    assert "DB pool exhausted" in prompt
    assert "connections maxed out" in prompt


def test_prompt_states_the_similarity_threshold_and_max_steps() -> None:
    prompt = build_system_prompt(_incident(), similarity_threshold=0.8, max_steps=5)
    assert "0.8" in prompt
    assert "5" in prompt


def test_prompt_instructs_honesty_about_no_precedent() -> None:
    prompt = build_system_prompt(_incident(), similarity_threshold=0.75, max_steps=8)
    assert "never" in prompt.lower()
    assert "search_memory" in prompt
