"""Integration test for `api.agent_invoker.ThreadAgentInvoker` — the local-dev invoker that
runs the real agent loop in a background thread against a live CockroachDB.
"""

from __future__ import annotations

import time

import psycopg
import pytest

from agent.fake_client import FakeLLMClient, end_turn
from api.agent_invoker import ThreadAgentInvoker
from memory import incident_store, run_store

pytestmark = pytest.mark.integration

_POLL_TIMEOUT_SECONDS = 5.0
_POLL_INTERVAL_SECONDS = 0.05


def test_thread_agent_invoker_runs_the_loop_in_the_background_and_finalizes(
    crdb_dsn: str, db_conn: psycopg.Connection
) -> None:
    incident = incident_store.create_incident(
        db_conn, service="api", severity="sev3", title="t", description="d"
    )
    run = run_store.create_run(db_conn, incident_id=incident.id)

    llm = FakeLLMClient([end_turn("first time we've seen this")])
    invoker = ThreadAgentInvoker(dsn=crdb_dsn, llm_client_factory=lambda: llm)

    invoker.invoke(run.id)

    deadline = time.monotonic() + _POLL_TIMEOUT_SECONDS
    final_run = run_store.get_run(db_conn, run.id)
    while final_run.status == "running" and time.monotonic() < deadline:
        time.sleep(_POLL_INTERVAL_SECONDS)
        final_run = run_store.get_run(db_conn, run.id)

    assert final_run.status == "completed"
    assert llm.call_count == 1
