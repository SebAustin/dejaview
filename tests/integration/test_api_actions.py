"""Integration tests for the human-action endpoints: resolve (FR-12/FR-6), acknowledge, and
apply-fix (dashboard ActionBar contract, coordinator reconciliation).
"""

from __future__ import annotations

import json

import psycopg
import pytest

from agent.fake_client import FakeLLMClient
from api.router import route
from memory import event_store, incident_store, vector_store

pytestmark = pytest.mark.integration

_API_KEY = "test-demo-key"


@pytest.fixture(autouse=True)
def _configure_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    import api.auth as auth_module

    monkeypatch.setattr(auth_module.config, "API_KEY", _API_KEY)


def _post(path: str, body: dict | None, *, api_key: str | None = _API_KEY) -> dict:
    headers = {"x-api-key": api_key} if api_key else {}
    return {
        "requestContext": {"http": {"method": "POST"}},
        "rawPath": path,
        "headers": headers,
        "body": json.dumps(body) if body is not None else None,
    }


def _open_incident(conn: psycopg.Connection) -> incident_store.Incident:
    return incident_store.create_incident(
        conn, service="api", severity="sev2", title="t", description="d"
    )


def _diagnosing_incident_with_remediation(
    conn: psycopg.Connection,
) -> incident_store.Incident:
    incident = _open_incident(conn)
    incident_store.update_incident_state(conn, incident.id, "diagnosing")
    event_store.append_event(
        conn,
        incident_id=incident.id,
        event_type="agent_message",
        payload={
            "kind": "diagnosis",
            "text": "pool exhaustion",
            "cited_memory_ids": [],
            "confidence": 0.6,
        },
        run_id=None,
        step_index=None,
    )
    return incident


def test_resolve_requires_auth(db_conn: psycopg.Connection) -> None:
    incident = _open_incident(db_conn)
    response = route(
        _post(f"/incidents/{incident.id}/resolve", {"resolution_text": "x"}, api_key=None),
        conn=db_conn,
        agent_invoker=None,
        llm_client=FakeLLMClient(),
    )
    assert response["statusCode"] == 401


def test_resolve_returns_404_for_unknown_incident(db_conn: psycopg.Connection) -> None:
    response = route(
        _post(
            "/incidents/00000000-0000-0000-0000-000000000000/resolve",
            {"resolution_text": "x"},
        ),
        conn=db_conn,
        agent_invoker=None,
        llm_client=FakeLLMClient(),
    )
    assert response["statusCode"] == 404


def test_resolve_rejects_malformed_body_with_422(db_conn: psycopg.Connection) -> None:
    incident = _open_incident(db_conn)
    response = route(
        _post(f"/incidents/{incident.id}/resolve", {"resolution_text": ""}),
        conn=db_conn,
        agent_invoker=None,
        llm_client=FakeLLMClient(),
    )
    assert response["statusCode"] == 422


def test_resolve_from_open_state_is_rejected_with_409(db_conn: psycopg.Connection) -> None:
    incident = _open_incident(db_conn)  # still "open" — resolve requires awaiting_human/mitigated
    response = route(
        _post(f"/incidents/{incident.id}/resolve", {"resolution_text": "fixed it"}),
        conn=db_conn,
        agent_invoker=None,
        llm_client=FakeLLMClient(),
    )
    assert response["statusCode"] == 409
    body = json.loads(response["body"])
    # H5: the message names the CURRENT state explicitly rather than surfacing raw
    # exception text, and the current state is also available as a structured field.
    assert "open" in body["error"]
    assert body["current_state"] == "open"


def test_resolve_from_awaiting_human_creates_resolution_and_recallable_memory(
    db_conn: psycopg.Connection,
) -> None:
    incident = _open_incident(db_conn)
    incident_store.update_incident_state(db_conn, incident.id, "diagnosing")
    incident_store.update_incident_state(db_conn, incident.id, "awaiting_human")
    resolution_text = "bumped max_connections and added a circuit breaker"

    response = route(
        _post(f"/incidents/{incident.id}/resolve", {"resolution_text": resolution_text}),
        conn=db_conn,
        agent_invoker=None,
        llm_client=FakeLLMClient(),
    )

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["incident"]["state"] == "resolved"
    assert body["memory_linked"] is True
    assert body["memory_id"] is not None

    # FR-6: immediately eligible for recall.
    matches = vector_store.recall(
        db_conn, query_embedding=FakeLLMClient().embed(resolution_text), top_k=1
    )
    assert str(matches[0].id) == body["memory_id"]


def test_acknowledge_requires_auth(db_conn: psycopg.Connection) -> None:
    incident = _open_incident(db_conn)
    response = route(
        _post(f"/incidents/{incident.id}/acknowledge", {"note": "on it"}, api_key=None),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )
    assert response["statusCode"] == 401


def test_acknowledge_appends_event_without_changing_state(db_conn: psycopg.Connection) -> None:
    incident = _open_incident(db_conn)
    response = route(
        _post(f"/incidents/{incident.id}/acknowledge", {"note": "looking into it"}),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )
    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["incident"]["state"] == "open"  # unchanged
    assert body["event"]["payload"]["action"] == "acknowledge"

    events = event_store.list_events(db_conn, incident.id)
    assert len(events) == 1


def test_acknowledge_with_no_body_still_succeeds(db_conn: psycopg.Connection) -> None:
    incident = _open_incident(db_conn)
    event = _post(f"/incidents/{incident.id}/acknowledge", body=None)
    response = route(event, conn=db_conn, agent_invoker=None, llm_client=None)
    assert response["statusCode"] == 200


def test_apply_fix_requires_auth(db_conn: psycopg.Connection) -> None:
    incident = _open_incident(db_conn)
    response = route(
        _post(f"/incidents/{incident.id}/apply-fix", None, api_key=None),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )
    assert response["statusCode"] == 401


def test_apply_fix_without_a_proposed_remediation_returns_409(
    db_conn: psycopg.Connection,
) -> None:
    incident = _open_incident(db_conn)
    response = route(
        _post(f"/incidents/{incident.id}/apply-fix", None),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )
    assert response["statusCode"] == 409


def test_apply_fix_without_a_proposed_remediation_409_carries_current_state(
    db_conn: psycopg.Connection,
) -> None:
    """SECURITY.md §8 H5 claims "409s across the API now carry an explicit message plus a
    structured current_state field" — VERIFIED to be false for this specific path before
    the fix (the `ConflictError` raised here never set `current_state`, unlike
    `InvalidTransitionError`'s dedicated handler). Now genuinely true for both.
    """
    incident = _open_incident(db_conn)
    incident_store.update_incident_state(db_conn, incident.id, "diagnosing")

    response = route(
        _post(f"/incidents/{incident.id}/apply-fix", None),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )

    assert response["statusCode"] == 409
    body = json.loads(response["body"])
    assert body["error"] == "no proposed remediation to apply yet"
    assert body["current_state"] == "diagnosing"


def test_apply_fix_with_a_remediation_transitions_to_mitigated(
    db_conn: psycopg.Connection,
) -> None:
    incident = _diagnosing_incident_with_remediation(db_conn)
    event_store.append_event(
        db_conn,
        incident_id=incident.id,
        event_type="agent_message",
        payload={"kind": "remediation", "text": "raise max_connections", "cited_memory_ids": []},
    )

    response = route(
        _post(f"/incidents/{incident.id}/apply-fix", None),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["incident"]["state"] == "mitigated"
    assert body["diagnosis"]["remediation_text"] == "raise max_connections"

    events = event_store.list_events(db_conn, incident.id)
    apply_events = [e for e in events if e.payload.get("action") == "apply_fix"]
    assert len(apply_events) == 1
    assert apply_events[0].payload["remediation_text"] == "raise max_connections"


def test_apply_fix_returns_404_for_unknown_incident(db_conn: psycopg.Connection) -> None:
    response = route(
        _post("/incidents/00000000-0000-0000-0000-000000000000/apply-fix", None),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )
    assert response["statusCode"] == 404


# --- H5 (SECURITY.md §8 robustness review): abandon — a human's escape hatch
# --- for a run wedged in a non-terminal state.


def test_abandon_requires_auth(db_conn: psycopg.Connection) -> None:
    incident = _open_incident(db_conn)
    response = route(
        _post(f"/incidents/{incident.id}/abandon", None, api_key=None),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )
    assert response["statusCode"] == 401


def test_abandon_returns_404_for_unknown_incident(db_conn: psycopg.Connection) -> None:
    response = route(
        _post("/incidents/00000000-0000-0000-0000-000000000000/abandon", None),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )
    assert response["statusCode"] == 404


@pytest.mark.parametrize("starting_state", ["open", "diagnosing", "awaiting_human", "mitigated"])
def test_abandon_moves_any_non_terminal_incident_to_stale(
    db_conn: psycopg.Connection, starting_state: str
) -> None:
    incident = _open_incident(db_conn)
    if starting_state != "open":
        # Walk through the legal path to reach `starting_state` (state machine has no
        # shortcuts — matches how `mark_state`/`resolve` reach these states for real).
        path = {
            "diagnosing": ["diagnosing"],
            "awaiting_human": ["diagnosing", "awaiting_human"],
            "mitigated": ["diagnosing", "mitigated"],
        }[starting_state]
        for state in path:
            incident_store.update_incident_state(db_conn, incident.id, state)

    response = route(
        _post(f"/incidents/{incident.id}/abandon", {"reason": "nobody is chasing this anymore"}),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["incident"]["state"] == "stale"

    events = event_store.list_events(db_conn, incident.id)
    abandon_events = [e for e in events if e.payload.get("action") == "abandon"]
    assert len(abandon_events) == 1
    assert abandon_events[0].payload["reason"] == "nobody is chasing this anymore"


def test_abandon_an_already_terminal_incident_returns_409(db_conn: psycopg.Connection) -> None:
    incident = _open_incident(db_conn)
    incident_store.update_incident_state(db_conn, incident.id, "diagnosing")
    incident_store.update_incident_state(db_conn, incident.id, "failed")

    response = route(
        _post(f"/incidents/{incident.id}/abandon", None),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )

    assert response["statusCode"] == 409


def test_abandon_an_already_stale_incident_is_an_idempotent_200_not_a_409(
    db_conn: psycopg.Connection,
) -> None:
    """VERIFIED live (contradicted the previous docstring's "can never itself 409 except
    when the incident is already terminal (already resolved/failed/stale)"): `stale` is a
    self-transition target here, and `memory/state_transitions.py::is_noop_transition`
    treats a self-transition as an idempotent no-op even from a terminal state — so
    abandoning an already-`stale` incident is a 200, not a 409. Only `resolved`/`failed`
    (the other two terminal states) actually 409 — see
    `test_abandon_an_already_terminal_incident_returns_409` above.
    """
    incident = _open_incident(db_conn)
    incident_store.update_incident_state(db_conn, incident.id, "diagnosing")
    incident_store.update_incident_state(db_conn, incident.id, "stale")

    response = route(
        _post(f"/incidents/{incident.id}/abandon", None),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["incident"]["state"] == "stale"


def test_abandon_with_no_body_still_succeeds(db_conn: psycopg.Connection) -> None:
    incident = _open_incident(db_conn)
    response = route(
        _post(f"/incidents/{incident.id}/abandon", body=None),
        conn=db_conn,
        agent_invoker=None,
        llm_client=None,
    )
    assert response["statusCode"] == 200
