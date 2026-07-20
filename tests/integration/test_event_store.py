"""Integration tests for `memory.event_store` (FR-5, FR-7) against a live CockroachDB."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from memory import event_store, incident_store, run_store

pytestmark = pytest.mark.integration


def _make_incident(conn: psycopg.Connection) -> incident_store.Incident:
    return incident_store.create_incident(
        conn, service="api", severity="sev3", title="t", description="d"
    )


def _make_run(conn: psycopg.Connection, incident_id: uuid.UUID) -> run_store.AgentRun:
    return run_store.create_run(conn, incident_id=incident_id)


def test_append_event_assigns_monotonic_seq_starting_at_one(db_conn: psycopg.Connection) -> None:
    incident = _make_incident(db_conn)

    first = event_store.append_event(
        db_conn, incident_id=incident.id, event_type="ingest", payload={"n": 1}
    )
    second = event_store.append_event(
        db_conn, incident_id=incident.id, event_type="ingest", payload={"n": 2}
    )

    assert first is not None and second is not None
    assert first.seq == 1
    assert second.seq == 2


def test_seq_is_scoped_per_incident(db_conn: psycopg.Connection) -> None:
    incident_a = _make_incident(db_conn)
    incident_b = _make_incident(db_conn)

    event_a = event_store.append_event(db_conn, incident_id=incident_a.id, event_type="ingest")
    event_b = event_store.append_event(db_conn, incident_id=incident_b.id, event_type="ingest")

    assert event_a is not None and event_b is not None
    assert event_a.seq == 1
    assert event_b.seq == 1  # independent per-incident sequence


def test_agent_originated_event_is_idempotent_under_replay(db_conn: psycopg.Connection) -> None:
    incident = _make_incident(db_conn)
    run = _make_run(db_conn, incident.id)

    first = event_store.append_event(
        db_conn,
        incident_id=incident.id,
        event_type="tool_call",
        payload={"tool": "search_memory"},
        run_id=run.id,
        step_index=0,
    )
    replay = event_store.append_event(
        db_conn,
        incident_id=incident.id,
        event_type="tool_call",
        payload={"tool": "search_memory", "different_payload": True},  # replay ignores this
        run_id=run.id,
        step_index=0,
    )

    assert first is not None
    assert replay is None  # exact (run_id, step_index, event_type) already recorded

    events = event_store.list_events(db_conn, incident.id)
    assert len(events) == 1


def test_different_event_types_at_the_same_step_are_not_deduped(
    db_conn: psycopg.Connection,
) -> None:
    incident = _make_incident(db_conn)
    run = _make_run(db_conn, incident.id)

    tool_call = event_store.append_event(
        db_conn, incident_id=incident.id, event_type="tool_call", run_id=run.id, step_index=0
    )
    agent_message = event_store.append_event(
        db_conn, incident_id=incident.id, event_type="agent_message", run_id=run.id, step_index=0
    )

    assert tool_call is not None
    assert agent_message is not None
    assert tool_call.id != agent_message.id


def test_human_events_without_run_id_are_never_deduped(db_conn: psycopg.Connection) -> None:
    incident = _make_incident(db_conn)

    first = event_store.append_event(
        db_conn, incident_id=incident.id, event_type="human_action", payload={"note": "ack"}
    )
    second = event_store.append_event(
        db_conn, incident_id=incident.id, event_type="human_action", payload={"note": "ack"}
    )

    assert first is not None
    assert second is not None
    assert first.id != second.id  # no idempotency key without run_id — both persist

    events = event_store.list_events(db_conn, incident.id)
    assert len(events) == 2


def test_list_events_returns_full_timeline_in_seq_order(db_conn: psycopg.Connection) -> None:
    incident = _make_incident(db_conn)
    for event_type in ("ingest", "state_change", "agent_message"):
        event_store.append_event(db_conn, incident_id=incident.id, event_type=event_type)

    events = event_store.list_events(db_conn, incident.id)

    assert [e.seq for e in events] == [1, 2, 3]
    assert [e.event_type for e in events] == ["ingest", "state_change", "agent_message"]
