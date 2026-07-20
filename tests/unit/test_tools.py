"""Unit tests for `agent.tools` — the pure-function parts of `execute_tool` (PLAN.md §4.1).

`append_event`/`propose_diagnosis`/`propose_remediation`/`mark_state` never touch `conn`
(they only build a `WriteDescriptor`), so they're exercised here with `conn=None` — proof
the "execute_tool performs ONLY reads" contract holds for every non-read tool. `search_memory`
and `get_incident` DO touch the DB and are covered in `tests/integration/test_tools_db.py`.
"""

from __future__ import annotations

import pytest

from agent.tools import (
    APPEND_EVENT,
    MARK_STATE,
    PROPOSE_DIAGNOSIS,
    PROPOSE_REMEDIATION,
    TERMINAL_RUN_TARGET_STATES,
    TOOL_SPECS,
    UnknownToolError,
    execute_tool,
)

_INCIDENT_ID = "00000000-0000-0000-0000-000000000000"


def test_tool_specs_cover_all_six_tools_with_required_fields() -> None:
    names = {spec["toolSpec"]["name"] for spec in TOOL_SPECS}
    assert names == {
        "search_memory",
        "get_incident",
        "append_event",
        "propose_diagnosis",
        "propose_remediation",
        "mark_state",
    }
    for spec in TOOL_SPECS:
        assert spec["toolSpec"]["description"]
        assert spec["toolSpec"]["inputSchema"]["json"]["type"] == "object"


def test_append_event_returns_event_descriptor_without_touching_conn() -> None:
    result, descriptor = execute_tool(
        conn=None,
        incident_id=_INCIDENT_ID,
        tool_name=APPEND_EVENT,
        tool_input={"event_type": "human_action", "payload": {"note": "x"}},
        llm_client=None,
        similarity_threshold=0.75,
    )
    assert result == {"accepted": True}
    assert descriptor.kind == "event"
    assert descriptor.event_type == "human_action"
    assert descriptor.payload == {"note": "x"}


def test_propose_diagnosis_returns_agent_message_descriptor() -> None:
    _result, descriptor = execute_tool(
        conn=None,
        incident_id=_INCIDENT_ID,
        tool_name=PROPOSE_DIAGNOSIS,
        tool_input={"text": "pool exhaustion", "cited_memory_ids": ["m1"], "confidence": 0.9},
        llm_client=None,
        similarity_threshold=0.75,
    )
    assert descriptor.kind == "event"
    assert descriptor.event_type == "agent_message"
    assert descriptor.payload["kind"] == "diagnosis"
    assert descriptor.payload["cited_memory_ids"] == ["m1"]


def test_propose_remediation_returns_agent_message_descriptor() -> None:
    _result, descriptor = execute_tool(
        conn=None,
        incident_id=_INCIDENT_ID,
        tool_name=PROPOSE_REMEDIATION,
        tool_input={"text": "raise max_connections", "cited_memory_ids": []},
        llm_client=None,
        similarity_threshold=0.75,
    )
    assert descriptor.payload["kind"] == "remediation"


@pytest.mark.parametrize(
    ("new_state", "expected_terminal"),
    [
        ("diagnosing", False),
        ("awaiting_human", True),
        ("mitigated", True),
        ("failed", True),
    ],
)
def test_mark_state_terminal_flag_matches_target_state(
    new_state: str, expected_terminal: bool
) -> None:
    assert (new_state in TERMINAL_RUN_TARGET_STATES) == expected_terminal
    _result, descriptor = execute_tool(
        conn=None,
        incident_id=_INCIDENT_ID,
        tool_name=MARK_STATE,
        tool_input={"new_state": new_state, "reason": "because"},
        llm_client=None,
        similarity_threshold=0.75,
    )
    assert descriptor.kind == "state_change"
    assert descriptor.target_state == new_state
    assert descriptor.terminal is expected_terminal
    assert descriptor.reason == "because"


def test_execute_tool_raises_on_unknown_tool_name() -> None:
    with pytest.raises(UnknownToolError):
        execute_tool(
            conn=None,
            incident_id=_INCIDENT_ID,
            tool_name="delete_everything",
            tool_input={},
            llm_client=None,
            similarity_threshold=0.75,
        )
