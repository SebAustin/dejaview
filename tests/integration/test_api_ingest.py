"""Integration tests for `POST /incidents` end to end through `api.router.route` (FR-1)."""

from __future__ import annotations

import json
from uuid import UUID

import psycopg
import pytest

from api import ceiling
from api.agent_invoker import RecordingAgentInvoker
from api.router import route
from memory import incident_store, run_store

pytestmark = pytest.mark.integration

_API_KEY = "test-demo-key"


@pytest.fixture(autouse=True)
def _configure_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    import api.auth as auth_module

    monkeypatch.setattr(auth_module.config, "API_KEY", _API_KEY)


def _ingest_event(body: dict, *, api_key: str | None = _API_KEY) -> dict:
    headers = {"x-api-key": api_key} if api_key else {}
    return {
        "requestContext": {"http": {"method": "POST"}},
        "rawPath": "/incidents",
        "headers": headers,
        "body": json.dumps(body),
    }


def test_ingest_without_api_key_returns_401(db_conn: psycopg.Connection) -> None:
    payload = {"service": "api", "severity": "sev2", "title": "t", "description": "d"}
    response = route(
        _ingest_event(payload, api_key=None),
        conn=db_conn,
        agent_invoker=RecordingAgentInvoker(),
        llm_client=None,
    )
    assert response["statusCode"] == 401


def test_ingest_with_wrong_api_key_returns_401(db_conn: psycopg.Connection) -> None:
    response = route(
        _ingest_event(
            {"service": "api", "severity": "sev2", "title": "t", "description": "d"},
            api_key="wrong-key",
        ),
        conn=db_conn,
        agent_invoker=RecordingAgentInvoker(),
        llm_client=None,
    )
    assert response["statusCode"] == 401


def test_ingest_with_malformed_body_returns_422(db_conn: psycopg.Connection) -> None:
    payload = {
        "service": "api",
        "severity": "not-a-real-severity",
        "title": "t",
        "description": "d",
    }
    response = route(
        _ingest_event(payload),
        conn=db_conn,
        agent_invoker=RecordingAgentInvoker(),
        llm_client=None,
    )
    assert response["statusCode"] == 422


def test_ingest_creates_incident_and_run_and_invokes_the_agent(db_conn: psycopg.Connection) -> None:
    invoker = RecordingAgentInvoker()

    response = route(
        _ingest_event(
            {
                "service": "checkout-api",
                "severity": "sev2",
                "title": "DB pool exhausted",
                "description": "connections maxed",
            }
        ),
        conn=db_conn,
        agent_invoker=invoker,
        llm_client=None,
    )

    assert response["statusCode"] == 201
    body = json.loads(response["body"])
    assert body["state"] == "open"

    incident = incident_store.get_incident(db_conn, UUID(body["incident_id"]))
    assert incident is not None
    assert incident.service == "checkout-api"

    run = run_store.get_run(db_conn, UUID(body["run_id"]))
    assert run is not None
    assert run.incident_id == incident.id

    assert len(invoker.invoked_run_ids) == 1
    assert str(invoker.invoked_run_ids[0]) == body["run_id"]


def test_ingest_enforces_the_daily_ceiling_with_429(
    db_conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ceiling.config, "DAILY_INVOCATION_CEILING", 2)
    invoker = RecordingAgentInvoker()
    payload = {"service": "api", "severity": "sev4", "title": "t", "description": "d"}

    responses = [
        route(_ingest_event(payload), conn=db_conn, agent_invoker=invoker, llm_client=None)
        for _ in range(3)
    ]

    codes = [r["statusCode"] for r in responses]
    assert codes == [201, 201, 429]
    # Only the 2 successful ingests triggered an agent run — the rejected one never did.
    assert len(invoker.invoked_run_ids) == 2


def test_get_and_list_incidents_do_not_count_against_the_ceiling(
    db_conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ceiling.config, "DAILY_INVOCATION_CEILING", 1)
    invoker = RecordingAgentInvoker()
    payload = {"service": "api", "severity": "sev4", "title": "t", "description": "d"}

    ingest_response = route(
        _ingest_event(payload), conn=db_conn, agent_invoker=invoker, llm_client=None
    )
    assert ingest_response["statusCode"] == 201  # 1st ingest: under the ceiling of 1

    list_event = {
        "requestContext": {"http": {"method": "GET"}},
        "rawPath": "/incidents",
        "headers": {"x-api-key": _API_KEY},
    }
    for _ in range(5):  # polling the list repeatedly must never itself trip the ceiling
        response = route(list_event, conn=db_conn, agent_invoker=invoker, llm_client=None)
        assert response["statusCode"] == 200

    second_ingest = route(
        _ingest_event(payload), conn=db_conn, agent_invoker=invoker, llm_client=None
    )
    assert second_ingest["statusCode"] == 429  # the ceiling only moved because of ingest calls
