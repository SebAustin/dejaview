"""Integration tests for `agent/sweeper.py` — the orphaned-run backstop for the one
failure mode `agent/loop.py`'s own try/except guard cannot catch: a Lambda container dying
with no Python exception raised at all (verifier-flagged residual risk, SECURITY.md §8 H2
note "no sweeper exists for status='running' AND locked_until < now()").
"""

from __future__ import annotations

import time
from uuid import UUID

import psycopg
import pytest

from agent.sweeper import sweep_orphaned_runs
from memory import incident_store, run_store

pytestmark = pytest.mark.integration


def _make_orphaned_run(conn: psycopg.Connection, *, holder: str = "dead-container") -> UUID:
    incident = incident_store.create_incident(
        conn, service="api", severity="sev2", title="t", description="d"
    )
    run = run_store.create_run(conn, incident_id=incident.id)
    run_store.claim_lease(conn, run.id, holder, lease_seconds=0)
    time.sleep(0.05)  # let the zero-second lease expire — simulates the container dying
    return run.id


def test_sweep_orphaned_runs_invokes_once_per_orphan(db_conn: psycopg.Connection) -> None:
    first = _make_orphaned_run(db_conn)
    second = _make_orphaned_run(db_conn)
    invoked: list[UUID] = []

    reclaimed = sweep_orphaned_runs(db_conn, invoke=invoked.append)

    assert set(reclaimed) == {first, second}
    assert set(invoked) == {first, second}


def test_sweep_orphaned_runs_does_not_invoke_for_a_live_lease(db_conn: psycopg.Connection) -> None:
    incident = incident_store.create_incident(
        conn=db_conn, service="api", severity="sev2", title="t", description="d"
    )
    run = run_store.create_run(db_conn, incident_id=incident.id)
    run_store.claim_lease(db_conn, run.id, "still-alive", lease_seconds=90)
    invoked: list[UUID] = []

    reclaimed = sweep_orphaned_runs(db_conn, invoke=invoked.append)

    assert reclaimed == []
    assert invoked == []


def test_sweep_orphaned_runs_does_not_invoke_for_a_freshly_created_never_claimed_run(
    db_conn: psycopg.Connection,
) -> None:
    incident = incident_store.create_incident(
        conn=db_conn, service="api", severity="sev2", title="t", description="d"
    )
    run_store.create_run(db_conn, incident_id=incident.id)
    invoked: list[UUID] = []

    reclaimed = sweep_orphaned_runs(db_conn, invoke=invoked.append)

    assert reclaimed == []
    assert invoked == []


def test_sweep_orphaned_runs_respects_the_limit(db_conn: psycopg.Connection) -> None:
    for _ in range(3):
        _make_orphaned_run(db_conn)
    invoked: list[UUID] = []

    reclaimed = sweep_orphaned_runs(db_conn, invoke=invoked.append, limit=2)

    assert len(reclaimed) == 2
    assert len(invoked) == 2
