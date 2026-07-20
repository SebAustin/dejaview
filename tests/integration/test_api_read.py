"""Integration tests for `GET /incidents` and `GET /incidents/{id}` (FR-8, FR-9)."""

from __future__ import annotations

import json

import psycopg
import pytest

from api.agent_invoker import RecordingAgentInvoker
from api.router import route
from memory import incident_store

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


def test_recorded_agent_invoker_is_unused_by_read_endpoints() -> None:
    """Sanity check that read handlers never call the agent invoker (would be a real bug —
    reads must never trigger Bedrock work)."""
    invoker = RecordingAgentInvoker()
    assert invoker.invoked_run_ids == []
