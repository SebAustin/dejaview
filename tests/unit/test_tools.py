"""Unit tests for `agent.tools` — the pure-function parts of `execute_tool` (PLAN.md §4.1).

`append_event`/`propose_diagnosis`/`propose_remediation`/`mark_state` never touch `conn`
(they only build a `WriteDescriptor`), so they're exercised here with `conn=None` — proof
the "execute_tool performs ONLY reads" contract holds for every non-read tool. `search_memory`
and `get_incident` DO touch the DB and are covered in `tests/integration/test_tools_db.py`.
"""

from __future__ import annotations

import pytest

from agent import config
from agent.tools import (
    APPEND_EVENT,
    GET_INCIDENT,
    MARK_STATE,
    PROPOSE_DIAGNOSIS,
    PROPOSE_REMEDIATION,
    SEARCH_MEMORY,
    TERMINAL_RUN_TARGET_STATES,
    TOOL_SPECS,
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


def test_execute_tool_returns_error_result_on_unknown_tool_name_instead_of_raising() -> None:
    """C1b: an unknown tool name must not escape as an exception — it becomes an error tool
    result the model can see and self-correct from, so the run never wedges (C1).
    """
    result, descriptor = execute_tool(
        conn=None,
        incident_id=_INCIDENT_ID,
        tool_name="delete_everything",
        tool_input={},
        llm_client=None,
        similarity_threshold=0.75,
    )
    assert result["error"] is True
    assert "delete_everything" in result["message"]
    assert descriptor.kind == "none"


@pytest.mark.parametrize(
    ("tool_name", "tool_input"),
    [
        (APPEND_EVENT, {}),  # missing event_type
        (APPEND_EVENT, {"event_type": "not_a_real_type"}),  # invalid enum value
        (PROPOSE_DIAGNOSIS, {}),  # missing text
        (PROPOSE_DIAGNOSIS, {"text": "   "}),  # blank text
        (PROPOSE_REMEDIATION, {}),  # missing text
        (MARK_STATE, {}),  # missing new_state
        (MARK_STATE, {"new_state": "resolved", "reason": "x"}),  # not model-reachable
        (SEARCH_MEMORY, {}),  # missing query_text
        (GET_INCIDENT, {"incident_id": "not-a-uuid"}),  # unparseable UUID
    ],
)
def test_execute_tool_returns_error_result_on_malformed_input_instead_of_raising(
    tool_name: str, tool_input: dict[str, object]
) -> None:
    """C1b: missing required keys / unparseable values never raise a bare KeyError/ValueError
    out of `execute_tool` — the model gets an error tool result and the loop survives (C1).
    """
    result, descriptor = execute_tool(
        conn=None,
        incident_id=_INCIDENT_ID,
        tool_name=tool_name,
        tool_input=tool_input,
        llm_client=None,
        similarity_threshold=0.75,
    )
    assert result.get("error") is True
    assert descriptor.kind == "none"


def test_execute_tool_returns_error_result_when_tool_is_withheld_for_this_run() -> None:
    """Defense in depth for `agent.loop.run_agent_loop`'s `tool_names`: a tool NOT in
    `allowed_tool_names` is rejected the same way an unknown tool name is — an error tool
    result, never a raise, never dispatched — even though `search_memory` is otherwise a
    perfectly valid tool.
    """
    result, descriptor = execute_tool(
        conn=None,
        incident_id=_INCIDENT_ID,
        tool_name=SEARCH_MEMORY,
        tool_input={"query_text": "pool exhausted"},
        llm_client=None,
        similarity_threshold=0.75,
        allowed_tool_names=frozenset({MARK_STATE}),
    )
    assert result["error"] is True
    assert "search_memory" in result["message"]
    assert descriptor.kind == "none"


def test_execute_tool_allows_every_tool_when_allowed_tool_names_is_none() -> None:
    """`allowed_tool_names=None` (the default — every pre-existing call site) means "no
    restriction," so an ordinary tool call is dispatched normally rather than withheld.
    """
    result, descriptor = execute_tool(
        conn=None,
        incident_id=_INCIDENT_ID,
        tool_name=MARK_STATE,
        tool_input={"new_state": "failed", "reason": "because"},
        llm_client=None,
        similarity_threshold=0.75,
        allowed_tool_names=None,
    )
    assert result == {"accepted": True, "new_state": "failed"}
    assert descriptor.kind == "state_change"


def test_execute_tool_tolerates_a_non_dict_tool_input() -> None:
    """A model response with a garbled (non-object) tool input must not crash `execute_tool`
    — it's treated as an empty input, which then fails required-key validation cleanly.
    """
    result, descriptor = execute_tool(
        conn=None,
        incident_id=_INCIDENT_ID,
        tool_name=PROPOSE_DIAGNOSIS,
        tool_input=None,  # type: ignore[arg-type]
        llm_client=None,
        similarity_threshold=0.75,
    )
    assert result["error"] is True
    assert descriptor.kind == "none"


@pytest.mark.parametrize(
    ("raw_top_k", "expected"),
    [
        (None, config.DEFAULT_RECALL_TOP_K),
        ("five", config.DEFAULT_RECALL_TOP_K),  # unparseable -> default, never raises (M6)
        (0, 1),  # clamped up to the floor
        (-3, 1),
        (10_000, config.MAX_RECALL_TOP_K),  # clamped down to the ceiling
        (3, 3),
    ],
)
def test_clamp_top_k_never_raises_and_stays_within_bounds(raw_top_k, expected: int) -> None:
    from agent.tools import _clamp_top_k

    assert _clamp_top_k(raw_top_k) == expected
