"""Integration tests for `memory.incident_store` (FR-1, FR-4) against a live CockroachDB."""

from __future__ import annotations

import psycopg
import pytest

from memory import incident_store
from memory.state_transitions import InvalidTransitionError

pytestmark = pytest.mark.integration


def _make_incident(conn: psycopg.Connection) -> incident_store.Incident:
    return incident_store.create_incident(
        conn,
        service="checkout-api",
        severity="sev2",
        title="Elevated 5xx rate",
        description="checkout-api p99 latency spike, 5xx rate at 12%",
    )


def test_create_incident_defaults_to_open(db_conn: psycopg.Connection) -> None:
    incident = _make_incident(db_conn)

    assert incident.state == "open"
    assert incident.service == "checkout-api"
    assert incident.metadata == {}


def test_get_incident_round_trips(db_conn: psycopg.Connection) -> None:
    created = _make_incident(db_conn)

    fetched = incident_store.get_incident(db_conn, created.id)

    assert fetched is not None
    assert fetched.id == created.id
    assert fetched.title == created.title


def test_get_incident_returns_none_for_unknown_id(db_conn: psycopg.Connection) -> None:
    import uuid

    assert incident_store.get_incident(db_conn, uuid.uuid4()) is None


def test_list_incidents_orders_most_recent_first(db_conn: psycopg.Connection) -> None:
    first = _make_incident(db_conn)
    second = _make_incident(db_conn)

    incidents = incident_store.list_incidents(db_conn)

    ids = [i.id for i in incidents]
    assert ids.index(second.id) < ids.index(first.id)


def test_list_incidents_filters_by_state(db_conn: psycopg.Connection) -> None:
    incident = _make_incident(db_conn)
    incident_store.update_incident_state(db_conn, incident.id, "diagnosing")

    open_incidents = incident_store.list_incidents(db_conn, state="open")
    diagnosing_incidents = incident_store.list_incidents(db_conn, state="diagnosing")

    assert incident.id not in [i.id for i in open_incidents]
    assert incident.id in [i.id for i in diagnosing_incidents]


def test_explain_unfiltered_list_does_not_full_scan(db_conn: psycopg.Connection) -> None:
    """docs/COCKROACHDB_REVIEW.md §1: the unfiltered dashboard-list path must use
    `incidents_created_idx`, not fall back to a full scan + sort on `incidents@incidents_pkey`.
    """
    _make_incident(db_conn)

    plan = incident_store.explain_list_incidents(db_conn, state=None, limit=50)

    assert "full scan" not in plan.lower(), plan
    assert "incidents_created_idx" in plan, plan


def test_explain_filtered_list_still_uses_state_created_idx(db_conn: psycopg.Connection) -> None:
    """The filtered path (state=...) should keep using the existing composite index."""
    _make_incident(db_conn)

    plan = incident_store.explain_list_incidents(db_conn, state="open", limit=50)

    assert "incidents_state_created_idx" in plan, plan


def test_valid_transition_updates_state_and_marks_changed(db_conn: psycopg.Connection) -> None:
    incident = _make_incident(db_conn)

    updated, changed = incident_store.update_incident_state(db_conn, incident.id, "diagnosing")

    assert changed is True
    assert updated.state == "diagnosing"
    assert updated.updated_at >= incident.updated_at


def test_self_transition_is_a_noop_and_does_not_bump_updated_at(
    db_conn: psycopg.Connection,
) -> None:
    incident = _make_incident(db_conn)
    diagnosing, _ = incident_store.update_incident_state(db_conn, incident.id, "diagnosing")

    replayed, changed = incident_store.update_incident_state(db_conn, incident.id, "diagnosing")

    assert changed is False
    assert replayed.updated_at == diagnosing.updated_at


def test_invalid_transition_raises_and_does_not_write(db_conn: psycopg.Connection) -> None:
    incident = _make_incident(db_conn)

    with pytest.raises(InvalidTransitionError):
        incident_store.update_incident_state(db_conn, incident.id, "resolved")

    unchanged = incident_store.get_incident(db_conn, incident.id)
    assert unchanged is not None
    assert unchanged.state == "open"


def test_update_state_on_unknown_incident_raises_validation_error(
    db_conn: psycopg.Connection,
) -> None:
    import uuid

    with pytest.raises(incident_store.ValidationError):
        incident_store.update_incident_state(db_conn, uuid.uuid4(), "diagnosing")
