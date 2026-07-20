"""Critical test (SC-6, PLAN.md §4.3): kill mid-loop, resume from checkpoint.

Injects a fault after step *k* (a real exception raised by `FakeLLMClient.converse` via
`crash_after`), asserts steps `0..k-1` persisted, then re-invokes with a FRESH loop call
(simulating a fresh container) and asserts: (a) no duplicate events for `0..k-1`, (b) the
run completes, (c) no repeated model calls for `0..k-1` — the fake client's `call_count`
never rewinds, and the resumed invocation's own calls start exactly where the crash left off.
"""

from __future__ import annotations

import psycopg
import pytest

from agent.fake_client import FakeLLMClient, SimulatedCrashError, tool_use_turn
from agent.loop import run_agent_loop
from memory import event_store, incident_store, run_step_store, run_store

pytestmark = pytest.mark.integration


def _make_incident_and_run(conn: psycopg.Connection):
    incident = incident_store.create_incident(
        conn,
        service="checkout-api",
        severity="sev2",
        title="DB pool exhausted",
        description="Database connection pool exhausted, requests timing out",
    )
    run = run_store.create_run(conn, incident_id=incident.id)
    return incident, run


_FULL_SCRIPT = [
    tool_use_turn([("search_memory", {"query_text": "connection pool exhausted"})]),
    tool_use_turn(
        [
            (
                "propose_diagnosis",
                {"text": "pool exhaustion", "cited_memory_ids": [], "confidence": 0.6},
            )
        ]
    ),
    tool_use_turn(
        [("propose_remediation", {"text": "raise max_connections", "cited_memory_ids": []})]
    ),
    tool_use_turn([("mark_state", {"new_state": "awaiting_human", "reason": "ready"})]),
]


def test_kill_after_step_k_then_resume_completes_without_duplicating_steps_or_events(
    db_conn: psycopg.Connection,
) -> None:
    incident, run = _make_incident_and_run(db_conn)
    crash_after = 2  # steps 0 and 1 succeed; step 2's converse() call "crashes"
    llm = FakeLLMClient(_FULL_SCRIPT, crash_after=crash_after)

    # --- First invocation: dies mid-loop (simulates a killed Lambda). ---
    with pytest.raises(SimulatedCrashError):
        run_agent_loop(db_conn, run.id, llm_client=llm, holder="holder-crashed")

    assert llm.call_count == crash_after + 1  # 2 successful + the crashing call

    steps_after_crash = run_step_store.get_run_steps(db_conn, run.id)
    assert [s.step_index for s in steps_after_crash] == [0, 1]

    run_after_crash = run_store.get_run(db_conn, run.id)
    assert run_after_crash.step_index == 2
    # The lease is still held by the crashed holder — never released on an exception path —
    # exactly like a real killed Lambda: nothing runs `finally: release_lease()`.
    assert run_after_crash.locked_by == "holder-crashed"

    # --- Simulate lease expiry (a killed container's lease eventually times out) so a
    # fresh invocation can reclaim it, without needing a real sleep in the test. ---
    with db_conn.cursor() as cur:
        cur.execute(
            "UPDATE dejaview.agent_runs SET locked_until = now() - INTERVAL '1 second' "
            "WHERE id = %s",
            (run.id,),
        )
    db_conn.commit()

    # --- Second invocation: a FRESH container, same run_id, same (crash-disarmed) client. ---
    llm.crash_after = None  # this "container" doesn't crash again
    outcome = run_agent_loop(db_conn, run.id, llm_client=llm, holder="holder-resumed")

    assert outcome.status == "finalized"
    assert outcome.final_incident_state == "awaiting_human"

    # (c) No repeated model calls for steps 0..1: total calls = 2 (pre-crash, incl. the
    # crashing one) + 2 (steps 2 and 3, resumed) = 4 — never 6, which is what re-running
    # steps 0..1 from scratch would produce.
    assert llm.call_count == crash_after + 1 + 2

    # (a) No duplicate steps or events for 0..k-1.
    final_steps = run_step_store.get_run_steps(db_conn, run.id)
    assert [s.step_index for s in final_steps] == [0, 1, 2, 3]

    events = event_store.list_events(db_conn, incident.id)
    diagnosis_events = [e for e in events if e.payload.get("kind") == "diagnosis"]
    remediation_events = [e for e in events if e.payload.get("kind") == "remediation"]
    assert len(diagnosis_events) == 1  # not duplicated by the resume
    assert len(remediation_events) == 1

    # (b) The run completed.
    final_run = run_store.get_run(db_conn, run.id)
    assert final_run.status == "awaiting_human"
    assert final_run.locked_by is None  # released on finalize
    assert incident_store.get_incident(db_conn, incident.id).state == "awaiting_human"


def test_resumed_run_rebuilds_messages_deterministically_from_checkpoints_alone(
    db_conn: psycopg.Connection,
) -> None:
    """No in-memory state is authoritative (PLAN.md §4.3) — resuming via a BRAND NEW
    `FakeLLMClient` object (simulating a fresh container with no shared Python state at
    all, only the DB) must still work, because `rebuild_messages` reads only from
    `agent_run_steps`.
    """
    _incident, run = _make_incident_and_run(db_conn)
    crash_client = FakeLLMClient(_FULL_SCRIPT, crash_after=1)

    with pytest.raises(SimulatedCrashError):
        run_agent_loop(db_conn, run.id, llm_client=crash_client, holder="holder-A")

    with db_conn.cursor() as cur:
        cur.execute(
            "UPDATE dejaview.agent_runs SET locked_until = now() - INTERVAL '1 second' "
            "WHERE id = %s",
            (run.id,),
        )
    db_conn.commit()

    # A completely independent FakeLLMClient — no shared state whatsoever with the first —
    # scripted to continue from step 1 onward (steps 1..3 of the original script).
    fresh_client = FakeLLMClient(_FULL_SCRIPT[1:])
    outcome = run_agent_loop(db_conn, run.id, llm_client=fresh_client, holder="holder-B")

    assert outcome.status == "finalized"
    assert outcome.final_incident_state == "awaiting_human"
    steps = run_step_store.get_run_steps(db_conn, run.id)
    assert [s.step_index for s in steps] == [0, 1, 2, 3]
