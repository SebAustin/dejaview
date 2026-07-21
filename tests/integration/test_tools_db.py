"""Integration tests for the DB-touching tools (`search_memory`, `get_incident`) — the two
`execute_tool` branches `tests/unit/test_tools.py` can't cover with `conn=None`.
"""

from __future__ import annotations

import psycopg
import pytest

from agent.fake_client import FakeLLMClient
from agent.tools import GET_INCIDENT, SEARCH_MEMORY, execute_tool
from memory import incident_store, vector_store
from tests.helpers import unit_vector

pytestmark = pytest.mark.integration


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
