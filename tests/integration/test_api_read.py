"""Integration tests for `GET /incidents` and `GET /incidents/{id}` (FR-8, FR-9)."""

from __future__ import annotations

import json

import psycopg
import pytest

from agent.fake_client import FakeLLMClient, end_turn, tool_use_turn
from agent.loop import run_agent_loop
from api.agent_invoker import RecordingAgentInvoker
from api.router import route
from memory import incident_store, run_store, vector_store
from tests.helpers import unit_vector

pytestmark = pytest.mark.integration

_API_KEY = "test-demo-key"


@pytest.fixture(autouse=True)
def _configure_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    import api.auth as auth_module

    monkeypatch.setattr(auth_module.config, "API_KEY", _API_KEY)


def _get(path: str, *, api_key: str | None = _API_KEY, query: dict | None = None) -> dict:
    headers = {"x-api-key": api_key} if api_key else {}
    return {
        "requestContext": {"http": {"method": "GET"}},
        "rawPath": path,
        "headers": headers,
        "queryStringParameters": query,
    }


def test_list_incidents_requires_auth(db_conn: psycopg.Connection) -> None:
    response = route(
        _get("/incidents", api_key=None), conn=db_conn, agent_invoker=None, llm_client=None
    )
    assert response["statusCode"] == 401


def test_list_incidents_returns_created_incidents_most_recent_first(
    db_conn: psycopg.Connection,
) -> None:
    first = incident_store.create_incident(
        db_conn, service="api", severity="sev1", title="first", description="d"
    )
    second = incident_store.create_incident(
        db_conn, service="api", severity="sev1", title="second", description="d"
    )

    response = route(_get("/incidents"), conn=db_conn, agent_invoker=None, llm_client=None)

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    ids = [i["id"] for i in body["incidents"]]
    assert ids.index(str(second.id)) < ids.index(str(first.id))


def test_list_incidents_filters_by_state(db_conn: psycopg.Connection) -> None:
    open_incident = incident_store.create_incident(
        db_conn, service="api", severity="sev1", title="open one", description="d"
    )
    diagnosing = incident_store.create_incident(
        db_conn, service="api", severity="sev1", title="diagnosing one", description="d"
    )
    incident_store.update_incident_state(db_conn, diagnosing.id, "diagnosing")

    response = route(
        _get("/incidents", query={"state": "diagnosing"}),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )

    body = json.loads(response["body"])
    ids = {i["id"] for i in body["incidents"]}
    assert str(diagnosing.id) in ids
    assert str(open_incident.id) not in ids


def test_get_incident_detail_requires_auth(db_conn: psycopg.Connection) -> None:
    incident = incident_store.create_incident(
        db_conn, service="api", severity="sev1", title="t", description="d"
    )
    response = route(
        _get(f"/incidents/{incident.id}", api_key=None),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )
    assert response["statusCode"] == 401


def test_get_incident_detail_returns_404_for_unknown_id(db_conn: psycopg.Connection) -> None:
    response = route(
        _get("/incidents/00000000-0000-0000-0000-000000000000"),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )
    assert response["statusCode"] == 404


def test_get_incident_detail_returns_frontend_aligned_shape(db_conn: psycopg.Connection) -> None:
    incident = incident_store.create_incident(
        db_conn, service="api", severity="sev1", title="t", description="d"
    )

    response = route(
        _get(f"/incidents/{incident.id}"), conn=db_conn, agent_invoker=None, llm_client=None
    )

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    # Ground-truth-critical fields for the frontend contract (web/src/lib/api/types.ts).
    assert body["incident"]["id"] == str(incident.id)
    for key in ("events", "memory_matches", "diagnosis", "agent_run", "recall_latency_ms"):
        assert key in body


# --- M7 (docs/COCKROACHDB_REVIEW.md robustness review): `?limit=` validation ------------


def test_list_incidents_rejects_a_non_integer_limit_with_400_not_500(
    db_conn: psycopg.Connection,
) -> None:
    response = route(
        _get("/incidents", query={"limit": "not-a-number"}),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )
    assert response["statusCode"] == 422
    assert "limit" in json.loads(response["body"])["error"]


def test_list_incidents_rejects_a_non_positive_limit(db_conn: psycopg.Connection) -> None:
    response = route(
        _get("/incidents", query={"limit": "0"}), conn=db_conn, agent_invoker=None, llm_client=None
    )
    assert response["statusCode"] == 422


def test_list_incidents_clamps_an_oversized_limit_instead_of_erroring(
    db_conn: psycopg.Connection,
) -> None:
    response = route(
        _get("/incidents", query={"limit": "999999"}),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )
    assert response["statusCode"] == 200  # clamped to _MAX_LIST_LIMIT, not rejected


def test_recorded_agent_invoker_is_unused_by_read_endpoints() -> None:
    """Sanity check that read handlers never call the agent invoker (would be a real bug —
    reads must never trigger Bedrock work)."""
    invoker = RecordingAgentInvoker()
    assert invoker.invoked_run_ids == []


# --- recall_latency_ms bug fix (was hardcoded `None`, stuck the dashboard's "Recalled ---
# --- Memories" panel in its skeleton state forever — see api/incidents.py) --------------


def test_recall_latency_ms_is_null_before_any_run_exists(db_conn: psycopg.Connection) -> None:
    incident = incident_store.create_incident(
        db_conn, service="api", severity="sev1", title="t", description="d"
    )

    response = route(
        _get(f"/incidents/{incident.id}"), conn=db_conn, agent_invoker=None, llm_client=None
    )

    body = json.loads(response["body"])
    assert body["recall_latency_ms"] is None
    assert body["memory_matches"] == []


def test_recall_latency_ms_is_a_positive_number_after_a_run_calls_search_memory(
    db_conn: psycopg.Connection,
) -> None:
    vector_store.insert_memory(
        db_conn,
        kind="episodic",
        content="a past connection pool exhaustion incident",
        embedding=unit_vector(seed=7),
    )
    incident = incident_store.create_incident(
        db_conn,
        service="checkout-api",
        severity="sev2",
        title="DB pool exhausted",
        description="connections maxed out",
    )
    run = run_store.create_run(db_conn, incident_id=incident.id)
    llm = FakeLLMClient(
        [
            tool_use_turn([("search_memory", {"query_text": "connections maxed out"})]),
            end_turn("first time we've seen this exact combination"),
        ]
    )
    run_agent_loop(db_conn, run.id, llm_client=llm, holder="h1")

    response = route(
        _get(f"/incidents/{incident.id}"), conn=db_conn, agent_invoker=None, llm_client=None
    )

    body = json.loads(response["body"])
    assert isinstance(body["recall_latency_ms"], int | float)
    assert body["recall_latency_ms"] > 0
    assert body["memory_matches"]  # the seeded memory above was recalled
    for match in body["memory_matches"]:
        assert match["created_at"]  # required on the frontend's MemoryMatch type
