"""Critical test (SC-6/R6, PLAN.md §4.3): concurrent double-delivery of the same `run_id`.

Lambda event invokes are at-least-once, so the agent's own async self-invoke (or a retried
API-Gateway/Function-URL delivery) can, in principle, land twice. Fires two `run_agent_loop`
invocations for the SAME `run_id` truly concurrently (separate threads, separate
connections, a `threading.Barrier` to maximize overlap) and asserts exactly one proceeds —
the run lease (§4.3) blocks the other before it ever calls Bedrock.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from agent.fake_client import FakeLLMClient, tool_use_turn
from agent.loop import LoopOutcome, run_agent_loop
from memory import connection as connection_module
from memory import incident_store, run_step_store, run_store

pytestmark = pytest.mark.integration

_SCRIPT = [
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


def test_two_concurrent_invocations_of_the_same_run_id_exactly_one_proceeds(
    crdb_dsn: str,
) -> None:
    setup_conn = connection_module.connect(dsn=crdb_dsn, autocommit=False)
    try:
        incident, run = _make_incident_and_run(setup_conn)
    finally:
        setup_conn.close()

    # ONE shared FakeLLMClient (thread-safe, see agent/fake_client.py) — a real deployment
    # would have two separate Bedrock clients, but sharing one here is what lets the test
    # assert "not doubled" via a single, trustworthy call_count instead of comparing two
    # independent counters.
    llm = FakeLLMClient(_SCRIPT)
    barrier = threading.Barrier(2)

    def _invoke(holder: str) -> LoopOutcome:
        conn = connection_module.connect(dsn=crdb_dsn, autocommit=False)
        try:
            barrier.wait(timeout=5)  # maximize the chance both loops overlap
            return run_agent_loop(conn, run.id, llm_client=llm, holder=holder)
        finally:
            conn.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        future_a = pool.submit(_invoke, "delivery-A")
        future_b = pool.submit(_invoke, "delivery-B")
        outcome_a, outcome_b = future_a.result(), future_b.result()

    outcomes = [outcome_a, outcome_b]
    winners = [o for o in outcomes if o.status == "finalized"]
    losers = [o for o in outcomes if o.status == "lease_not_acquired"]

    assert len(winners) == 1, f"expected exactly one winner, got {outcomes}"
    assert len(losers) == 1, f"expected exactly one loser, got {outcomes}"
    assert winners[0].final_incident_state == "awaiting_human"

    # The real assertion: Bedrock was called exactly as many times as the WINNER'S loop
    # needed — never doubled by the loser (which must exit before ever calling converse()).
    assert llm.call_count == len(_SCRIPT)

    verify_conn = connection_module.connect(dsn=crdb_dsn, autocommit=True)
    try:
        steps = run_step_store.get_run_steps(verify_conn, run.id)
        assert [s.step_index for s in steps] == list(range(len(_SCRIPT)))
        final_incident = incident_store.get_incident(verify_conn, incident.id)
        assert final_incident.state == "awaiting_human"
    finally:
        verify_conn.close()


def test_a_third_delivery_after_the_run_already_finalized_is_a_no_op(crdb_dsn: str) -> None:
    """Simulates a LATE third at-least-once delivery arriving after the run already
    completed — must exit immediately without touching Bedrock (idempotent re-invocation,
    PLAN.md §4.2's "if run.status terminal: return")."""
    setup_conn = connection_module.connect(dsn=crdb_dsn, autocommit=False)
    try:
        _incident, run = _make_incident_and_run(setup_conn)
    finally:
        setup_conn.close()

    llm = FakeLLMClient(_SCRIPT)
    conn = connection_module.connect(dsn=crdb_dsn, autocommit=False)
    try:
        first_outcome = run_agent_loop(conn, run.id, llm_client=llm, holder="delivery-1")
        assert first_outcome.status == "finalized"
        calls_after_first = llm.call_count

        late_outcome = run_agent_loop(conn, run.id, llm_client=llm, holder="delivery-late")

        assert late_outcome.status == "already_terminal"
        assert llm.call_count == calls_after_first  # no new Bedrock calls
    finally:
        conn.close()
