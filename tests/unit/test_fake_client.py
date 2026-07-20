"""Unit tests for `agent.fake_client` — the deterministic Bedrock stand-in (PLAN.md §7/§8)."""

from __future__ import annotations

import math

import pytest

from agent.fake_client import (
    EMBEDDING_DIM,
    FakeLLMClient,
    ScriptExhaustedError,
    SimulatedCrashError,
    end_turn,
    fake_embed,
    tool_use_turn,
)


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
