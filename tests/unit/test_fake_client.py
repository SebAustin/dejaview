"""Unit tests for `agent.fake_client` — the deterministic Bedrock stand-in (PLAN.md §7/§8)."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from agent.fake_client import (
    EMBEDDING_DIM,
    FakeLLMClient,
    RuleBasedLLMClient,
    ScriptExhaustedError,
    SimulatedCrashError,
    end_turn,
    fake_embed,
    tool_use_turn,
)
from agent.messages import initial_messages, tool_result_message
from agent.prompts import build_system_prompt
from memory.models import Incident


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_fake_embed_is_deterministic_for_the_same_text() -> None:
    assert fake_embed("connection pool exhausted") == fake_embed("connection pool exhausted")


def test_fake_embed_has_1024_dimensions_and_unit_norm() -> None:
    vec = fake_embed("some incident description")
    assert len(vec) == EMBEDDING_DIM
    norm = math.sqrt(sum(x * x for x in vec))
    assert math.isclose(norm, 1.0, abs_tol=1e-9)


def test_fake_embed_similar_texts_are_more_similar_than_unrelated_ones() -> None:
    a = "Database connection pool exhausted on checkout-api: max_connections limit reached"
    b = "checkout-api database connection pool exhausted again: max_connections limit reached"
    c = "TLS certificate expired on the payments gateway causing handshake failures"

    similar = _cosine(fake_embed(a), fake_embed(b))
    unrelated = _cosine(fake_embed(a), fake_embed(c))

    assert similar > unrelated
    assert similar > 0.75  # the exact M3 recall threshold — see tests/e2e/test_m3_recall.py


def test_fake_embed_handles_empty_and_punctuation_only_text() -> None:
    vec = fake_embed("   ...!!! ")
    assert len(vec) == EMBEDDING_DIM
    norm = math.sqrt(sum(x * x for x in vec))
    assert math.isclose(norm, 1.0, abs_tol=1e-9)


def test_tool_use_turn_builds_valid_converse_shaped_content() -> None:
    result = tool_use_turn([("search_memory", {"query_text": "x"})])
    assert result.stop_reason == "tool_use"
    assert len(result.tool_uses) == 1
    assert result.tool_uses[0].name == "search_memory"
    assert result.content[0]["toolUse"]["name"] == "search_memory"


def test_tool_use_turn_supports_multiple_simultaneous_calls_with_distinct_ids() -> None:
    result = tool_use_turn([("get_incident", {}), ("search_memory", {"query_text": "x"})])
    ids = {block.tool_use_id for block in result.tool_uses}
    assert len(ids) == 2


def test_end_turn_has_no_tool_uses() -> None:
    result = end_turn("first time we've seen this")
    assert result.stop_reason == "end_turn"
    assert result.tool_uses == []
    assert result.text == "first time we've seen this"


def test_fake_llm_client_plays_back_script_in_order() -> None:
    client = FakeLLMClient([end_turn("first"), end_turn("second")])
    first = client.converse(messages=[], tools=[], system="", max_tokens=10, temperature=0)
    second = client.converse(messages=[], tools=[], system="", max_tokens=10, temperature=0)
    assert first.text == "first"
    assert second.text == "second"
    assert client.call_count == 2


def test_fake_llm_client_raises_when_script_exhausted() -> None:
    client = FakeLLMClient([end_turn("only one")])
    client.converse(messages=[], tools=[], system="", max_tokens=10, temperature=0)
    with pytest.raises(ScriptExhaustedError):
        client.converse(messages=[], tools=[], system="", max_tokens=10, temperature=0)


def test_fake_llm_client_crash_after_raises_simulated_crash_once() -> None:
    client = FakeLLMClient([end_turn("a"), end_turn("b")], crash_after=1)
    client.converse(messages=[], tools=[], system="", max_tokens=10, temperature=0)  # step 0: ok
    with pytest.raises(SimulatedCrashError):
        client.converse(messages=[], tools=[], system="", max_tokens=10, temperature=0)  # crashes
    assert client.call_count == 2


def test_fake_llm_client_raise_on_converse_raises_every_call() -> None:
    """Before `raise_on_converse` existed, no test could express "converse() itself
    raises" — exactly the coverage gap that let the CRITICAL unguarded-converse() defect
    (agent/loop.py) go undetected. Unlike `crash_after` (a one-shot simulated container
    death), this is a persistent, catchable exception a real `try/except` around
    `converse()` is expected to handle.
    """
    exc = RuntimeError("Bedrock ThrottlingException: rate exceeded")
    client = FakeLLMClient(raise_on_converse=exc)

    with pytest.raises(RuntimeError, match="ThrottlingException"):
        client.converse(messages=[], tools=[], system="", max_tokens=10, temperature=0)
    with pytest.raises(RuntimeError, match="ThrottlingException"):
        client.converse(messages=[], tools=[], system="", max_tokens=10, temperature=0)
    assert client.call_count == 2


def test_fake_llm_client_records_call_args() -> None:
    client = FakeLLMClient([end_turn("x")])
    client.converse(
        messages=[{"role": "user", "content": [{"text": "hi"}]}],
        tools=[],
        system="sys",
        max_tokens=10,
        temperature=0,
    )
    assert client.converse_calls[0]["system"] == "sys"
    assert client.converse_calls[0]["message_count"] == 1


# --- RuleBasedLLMClient (make demo-local's live autopilot) ---------------------------------
# SECURITY.md F3 moved the incident's title/description/service out of the system prompt
# into a delimited `<incident_report>` user turn (agent/messages.py); these tests pin down
# that RuleBasedLLMClient still finds the right query text from the NEW message shape,
# not the (now description-free) system prompt.

_NOW = datetime.now(tz=UTC)


def _incident(**overrides: object) -> Incident:
    defaults = {
        "id": uuid4(),
        "service": "checkout-api",
        "severity": "sev2",
        "title": "DB pool exhausted",
        "description": "connection pool exhausted: max_connections limit reached",
        "state": "diagnosing",
        "metadata": {},
        "created_at": _NOW,
        "updated_at": _NOW,
    }
    defaults.update(overrides)
    return Incident(**defaults)


def test_rule_based_client_first_call_searches_memory_with_the_incidents_description() -> None:
    incident = _incident()
    messages = initial_messages(incident)
    system = build_system_prompt(incident, similarity_threshold=0.75, max_steps=8)
    client = RuleBasedLLMClient()

    result = client.converse(
        messages=messages, tools=[], system=system, max_tokens=10, temperature=0
    )

    assert result.tool_uses[0].name == "search_memory"
    assert result.tool_uses[0].input["query_text"] == incident.description


def test_rule_based_client_cites_the_top_match_when_above_threshold() -> None:
    incident = _incident()
    search_turn = tool_use_turn([("search_memory", {"query_text": incident.description})])
    top_match = {
        "id": "m1",
        "content": "raise max_connections and add a circuit breaker",
        "similarity": 0.91,
    }
    tool_result = {
        "matches": [top_match],
        "threshold": 0.75,
        "any_above_threshold": True,
    }
    messages = [
        *initial_messages(incident),
        {"role": "assistant", "content": search_turn.content},
        tool_result_message(search_turn.content, [tool_result]),
    ]
    system = build_system_prompt(incident, similarity_threshold=0.75, max_steps=8)
    client = RuleBasedLLMClient(similarity_threshold=0.75)

    result = client.converse(
        messages=messages, tools=[], system=system, max_tokens=10, temperature=0
    )

    assert result.tool_uses[0].name == "propose_diagnosis"
    assert result.tool_uses[0].input["cited_memory_ids"] == ["m1"]


def test_rule_based_client_honestly_reports_no_precedent_below_threshold() -> None:
    incident = _incident()
    search_turn = tool_use_turn([("search_memory", {"query_text": incident.description})])
    tool_result = {"matches": [], "threshold": 0.75, "any_above_threshold": False}
    messages = [
        *initial_messages(incident),
        {"role": "assistant", "content": search_turn.content},
        tool_result_message(search_turn.content, [tool_result]),
    ]
    system = build_system_prompt(incident, similarity_threshold=0.75, max_steps=8)
    client = RuleBasedLLMClient(similarity_threshold=0.75)

    result = client.converse(
        messages=messages, tools=[], system=system, max_tokens=10, temperature=0
    )

    assert result.tool_uses[0].name == "propose_diagnosis"
    assert result.tool_uses[0].input["cited_memory_ids"] == []
    assert "first time" in result.tool_uses[0].input["text"].lower()


def test_rule_based_client_ends_the_turn_once_mark_state_has_been_called() -> None:
    incident = _incident()
    search_turn = tool_use_turn([("search_memory", {"query_text": incident.description})])
    diagnosis_turn = tool_use_turn(
        [("propose_diagnosis", {"text": "x", "cited_memory_ids": [], "confidence": 0.3})]
    )
    mark_state_turn = tool_use_turn(
        [("mark_state", {"new_state": "awaiting_human", "reason": "no precedent found"})]
    )
    tool_result = {"matches": [], "threshold": 0.75, "any_above_threshold": False}
    messages = [
        *initial_messages(incident),
        {"role": "assistant", "content": search_turn.content},
        tool_result_message(search_turn.content, [tool_result]),
        {"role": "assistant", "content": diagnosis_turn.content},
        tool_result_message(diagnosis_turn.content, [{"accepted": True}]),
        {"role": "assistant", "content": mark_state_turn.content},
        tool_result_message(mark_state_turn.content, [{"accepted": True}]),
    ]
    system = build_system_prompt(incident, similarity_threshold=0.75, max_steps=8)
    client = RuleBasedLLMClient(similarity_threshold=0.75)

    result = client.converse(
        messages=messages, tools=[], system=system, max_tokens=10, temperature=0
    )

    assert result.stop_reason == "end_turn"
    assert result.tool_uses == []
