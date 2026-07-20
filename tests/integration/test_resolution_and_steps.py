"""Integration tests for `memory.resolution_store` (FR-6/FR-12) and `memory.run_step_store`
(FR-7) against a live CockroachDB.
"""

from __future__ import annotations

import psycopg
import pytest

from memory import incident_store, resolution_store, run_step_store, run_store, vector_store
from tests.helpers import unit_vector

pytestmark = pytest.mark.integration


def _make_incident(conn: psycopg.Connection) -> incident_store.Incident:
    return incident_store.create_incident(
        conn, service="api", severity="sev2", title="t", description="d"
    )


def test_create_resolution_then_link_memory_completes_fr6_flow(
    db_conn: psycopg.Connection,
) -> None:
    incident = _make_incident(db_conn)

    resolution = resolution_store.create_resolution(
        db_conn,
        incident_id=incident.id,
        resolution_text="restarted the pool manager, added a circuit breaker",
        resolved_by="human",
    )
    assert resolution.memory_id is None

    memory_id = vector_store.insert_memory(
        db_conn,
        kind="procedural",
        content=resolution.resolution_text,
        embedding=unit_vector(seed=5),
        source_incident_id=incident.id,
        metadata={"resolution_id": str(resolution.id)},
    )
    linked = resolution_store.link_memory(db_conn, resolution.id, memory_id)

    assert linked.memory_id == memory_id

    # The new memory is immediately recallable (FR-6's whole point).
    matches = vector_store.recall(db_conn, query_embedding=unit_vector(seed=5), top_k=1)
    assert matches[0].id == memory_id


def test_link_memory_on_unknown_resolution_raises(db_conn: psycopg.Connection) -> None:
    import uuid

    with pytest.raises(resolution_store.ValidationError):
        resolution_store.link_memory(db_conn, uuid.uuid4(), uuid.uuid4())


def test_get_resolutions_for_incident_returns_oldest_first(db_conn: psycopg.Connection) -> None:
    incident = _make_incident(db_conn)
    first = resolution_store.create_resolution(
        db_conn, incident_id=incident.id, resolution_text="attempt 1", resolved_by="agent"
    )
    second = resolution_store.create_resolution(
        db_conn, incident_id=incident.id, resolution_text="attempt 2", resolved_by="human"
    )

    resolutions = resolution_store.get_resolutions_for_incident(db_conn, incident.id)

    assert [r.id for r in resolutions] == [first.id, second.id]


def test_insert_run_step_checkpoints_and_is_idempotent_by_primary_key(
    db_conn: psycopg.Connection,
) -> None:
    incident = _make_incident(db_conn)
    run = run_store.create_run(db_conn, incident_id=incident.id)

    step = run_step_store.insert_run_step(
        db_conn,
        run_id=run.id,
        step_index=0,
        model_input={"messages": []},
        model_output={"content": [{"type": "text", "text": "hi"}]},
        tool_name="search_memory",
        tool_input={"query_text": "db pool exhausted"},
        tool_result={"matches": []},
    )
    replay = run_step_store.insert_run_step(
        db_conn,
        run_id=run.id,
        step_index=0,
        model_input={"messages": ["different, ignored"]},
        model_output={"content": []},
    )

    assert step is not None
    assert replay is None  # PK (run_id, step_index) already exists — replay is a no-op

    steps = run_step_store.get_run_steps(db_conn, run.id)
    assert len(steps) == 1
    assert steps[0].tool_name == "search_memory"


def test_get_run_steps_orders_by_step_index(db_conn: psycopg.Connection) -> None:
    incident = _make_incident(db_conn)
    run = run_store.create_run(db_conn, incident_id=incident.id)
    for i in (2, 0, 1):
        run_step_store.insert_run_step(
            db_conn, run_id=run.id, step_index=i, model_input={}, model_output={}
        )

    steps = run_step_store.get_run_steps(db_conn, run.id)

    assert [s.step_index for s in steps] == [0, 1, 2]
