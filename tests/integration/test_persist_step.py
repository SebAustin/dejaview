"""Integration tests for `agent.persist.persist_step` (PLAN.md §4.1) — atomic checkpoint
commit — directly, decoupled from the full loop.
"""

from __future__ import annotations

import psycopg
import pytest

from agent.persist import persist_step
from agent.tools import WriteDescriptor
from memory import event_store, incident_store, run_step_store, run_store
from memory.state_transitions import InvalidTransitionError

pytestmark = pytest.mark.integration


def _make_incident_and_run(conn: psycopg.Connection):
    incident = incident_store.create_incident(
        conn, service="api", severity="sev3", title="t", description="d"
    )
    run = run_store.create_run(conn, incident_id=incident.id)
    return incident, run


def test_persist_step_commits_checkpoint_event_and_run_progress_together(
    db_conn: psycopg.Connection,
) -> None:
    incident, run = _make_incident_and_run(db_conn)
    incident_store.update_incident_state(db_conn, incident.id, "diagnosing")

    result = persist_step(
        db_conn,
        run_id=run.id,
        incident_id=incident.id,
        step_index=0,
        model_input={"messages": []},
        model_output={"content": []},
        tool_name="append_event",
        tool_input=[{"event_type": "human_action", "payload": {}}],
        tool_result=[{"accepted": True}],
        descriptors=[
            WriteDescriptor(kind="event", event_type="human_action", payload={"note": "x"})
        ],
        next_status="running",
    )

    assert result.step is not None
    assert len(result.events) == 1
    assert result.run.step_index == 1
    assert result.run.status == "running"

    steps = run_step_store.get_run_steps(db_conn, run.id)
    assert len(steps) == 1
    events = event_store.list_events(db_conn, incident.id)
    assert len(events) == 1


def test_persist_step_applies_state_change_descriptor(db_conn: psycopg.Connection) -> None:
    incident, run = _make_incident_and_run(db_conn)
    incident_store.update_incident_state(db_conn, incident.id, "diagnosing")

    persist_step(
        db_conn,
        run_id=run.id,
        incident_id=incident.id,
        step_index=0,
        model_input={"messages": []},
        model_output={"content": []},
        tool_name="mark_state",
        tool_input=[{"new_state": "mitigated"}],
        tool_result=[{"accepted": True}],
        descriptors=[WriteDescriptor(kind="state_change", target_state="mitigated", terminal=True)],
        next_status="completed",
    )

    assert incident_store.get_incident(db_conn, incident.id).state == "mitigated"


def test_persist_step_is_idempotent_under_exact_replay(db_conn: psycopg.Connection) -> None:
    incident, run = _make_incident_and_run(db_conn)
    incident_store.update_incident_state(db_conn, incident.id, "diagnosing")

    descriptors = [WriteDescriptor(kind="event", event_type="human_action", payload={"note": "x"})]
    kwargs = {
        "run_id": run.id,
        "incident_id": incident.id,
        "step_index": 0,
        "model_input": {"messages": []},
        "model_output": {"content": []},
        "tool_name": "append_event",
        "tool_input": [{"event_type": "human_action"}],
        "tool_result": [{"accepted": True}],
        "descriptors": descriptors,
        "next_status": "running",
    }

    first = persist_step(db_conn, **kwargs)
    replay = persist_step(db_conn, **kwargs)

    assert first.step is not None
    assert replay.step is None  # PK conflict -> checkpoint replay is a no-op
    assert replay.events == []  # event's (run_id, step_index, event_type) key already exists

    events = event_store.list_events(db_conn, incident.id)
    assert len(events) == 1  # not duplicated


def test_persist_step_rolls_back_the_whole_step_if_the_state_change_is_invalid(
    db_conn: psycopg.Connection,
) -> None:
    incident, run = _make_incident_and_run(db_conn)
    # incident is still "open" — open -> resolved is not a valid transition.
    descriptors = [
        WriteDescriptor(kind="event", event_type="human_action", payload={"note": "x"}),
        WriteDescriptor(kind="state_change", target_state="resolved", terminal=True),
    ]

    with pytest.raises(InvalidTransitionError):
        persist_step(
            db_conn,
            run_id=run.id,
            incident_id=incident.id,
            step_index=0,
            model_input={"messages": []},
            model_output={"content": []},
            tool_name="mark_state",
            tool_input=[{}],
            tool_result=[{}],
            descriptors=descriptors,
            next_status="completed",
        )

    # The WHOLE step rolled back — the event from the first descriptor must NOT be
    # persisted either, since the transaction failed on the second descriptor.
    events = event_store.list_events(db_conn, incident.id)
    assert len(events) == 0
    steps = run_step_store.get_run_steps(db_conn, run.id)
    assert len(steps) == 0
    unchanged_run = run_store.get_run(db_conn, run.id)
    assert unchanged_run.step_index == 0
