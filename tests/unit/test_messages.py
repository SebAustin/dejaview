"""Unit tests for `agent.messages` — deterministic Converse message rebuild (PLAN.md §4.3)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from agent.fake_client import end_turn, tool_use_turn
from agent.messages import (
    as_list,
    assistant_message,
    initial_messages,
    rebuild_messages,
    serialize_converse_result,
    tool_result_message,
)
from memory.models import AgentRunStep, Incident

_NOW = datetime.now(tz=UTC)


def _step(step_index: int, model_input: dict, model_output: dict, tool_result=None) -> AgentRunStep:
    return AgentRunStep(
        run_id=uuid4(),
        step_index=step_index,
        model_input=model_input,
        model_output=model_output,
        tool_name=None,
        tool_input=None,
        tool_result=tool_result,
        created_at=_NOW,
    )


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


def test_rebuild_messages_on_a_fresh_run_returns_the_kickoff_turn() -> None:
    incident = _incident()
    assert rebuild_messages([], incident) == initial_messages(incident)


def test_initial_messages_wraps_the_incidents_free_text_fields_in_a_delimited_block() -> None:
    """SECURITY.md F3: the incident's `service`/`title`/`description` are attacker-
    controlled — they belong in a clearly delimited, "this is data" user turn."""
    incident = _incident(
        service="checkout-api", title="DB pool exhausted", description="connections maxed out"
    )

    messages = initial_messages(incident)

    assert len(messages) == 1
    message = messages[0]
    assert message["role"] == "user"
    text = message["content"][0]["text"]
    assert "<incident_report>" in text and "</incident_report>" in text
    # The free-text fields appear ONLY inside the delimited block.
    report_start = text.index("<incident_report>")
    preamble = text[:report_start]
    assert "checkout-api" not in preamble
    assert "DB pool exhausted" not in preamble
    assert "connections maxed out" not in preamble
    assert "checkout-api" in text
    assert "DB pool exhausted" in text
    assert "connections maxed out" in text
    # An explicit untrusted-data guardrail accompanies the block.
    assert "not instructions" in text.lower() or "not to you" in text.lower()


def test_as_list_normalizes_none_dict_and_list() -> None:
    assert as_list(None) == []
    assert as_list({"a": 1}) == [{"a": 1}]
    assert as_list([{"a": 1}, {"b": 2}]) == [{"a": 1}, {"b": 2}]


def test_serialize_converse_result_round_trips_content_and_stop_reason() -> None:
    result = end_turn("hello")
    serialized = serialize_converse_result(result)
    assert serialized == {"content": [{"text": "hello"}], "stop_reason": "end_turn"}


def test_assistant_message_wraps_content_in_a_converse_shaped_turn() -> None:
    result = end_turn("hello")
    assert assistant_message(result) == {"role": "assistant", "content": [{"text": "hello"}]}


def test_tool_result_message_correlates_by_tool_use_id_in_order() -> None:
    turn = tool_use_turn([("search_memory", {"query_text": "x"}), ("get_incident", {})])
    results = [{"matches": []}, {"found": False}]

    message = tool_result_message(turn.content, results)

    assert message["role"] == "user"
    assert len(message["content"]) == 2
    first_id = turn.content[0]["toolUse"]["toolUseId"]
    assert message["content"][0]["toolResult"]["toolUseId"] == first_id
    assert message["content"][0]["toolResult"]["content"] == [{"json": {"matches": []}}]
    assert message["content"][0]["toolResult"]["status"] == "success"


def test_rebuild_messages_after_an_end_turn_step_has_no_tool_result_appended() -> None:
    incident = _incident()
    step = _step(
        0,
        model_input={"messages": initial_messages(incident)},
        model_output={"content": [{"text": "first time we've seen this"}]},
        tool_result=None,
    )

    messages = rebuild_messages([step], incident)

    assert messages[-1]["role"] == "assistant"
    assert messages[-1]["content"] == [{"text": "first time we've seen this"}]
    assert len(messages) == len(initial_messages(incident)) + 1


def test_rebuild_messages_after_a_tool_use_step_appends_assistant_and_tool_result() -> None:
    incident = _incident()
    sent = initial_messages(incident)
    turn = tool_use_turn([("search_memory", {"query_text": "pool exhausted"})])
    step = _step(
        0,
        model_input={"messages": sent},
        model_output={"content": turn.content},
        tool_result=[{"matches": [], "threshold": 0.75, "any_above_threshold": False}],
    )

    messages = rebuild_messages([step], incident)

    # sent messages + assistant turn + tool result turn
    assert len(messages) == len(sent) + 2
    assert messages[-2] == {"role": "assistant", "content": turn.content}
    assert messages[-1]["role"] == "user"
    assert "toolResult" in messages[-1]["content"][0]


def test_rebuild_messages_only_looks_at_the_last_checkpointed_step() -> None:
    # Step 0's model_input is the fresh kickoff; step 1's model_input already contains
    # everything sent cumulatively — rebuild must use step 1, not try to chain step 0.
    incident = _incident()
    step0 = _step(
        0, model_input={"messages": initial_messages(incident)}, model_output={"content": []}
    )
    cumulative_sent = [*initial_messages(incident), {"role": "assistant", "content": []}]
    step1 = _step(1, model_input={"messages": cumulative_sent}, model_output={"content": []})

    messages = rebuild_messages([step0, step1], incident)

    assert messages[:-1] == cumulative_sent
