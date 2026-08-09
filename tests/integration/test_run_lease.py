"""Integration tests for the `agent_runs` concurrency lease (PLAN.md §4.3, SC-6 groundwork).

`test_two_concurrent_claimants_exactly_one_wins` uses two real threads on two separate
connections racing `claim_lease` for the same run — the mechanism that makes at-least-once
Lambda event delivery safe (a concurrent second delivery must exit early, never double-call
Bedrock). Full double-delivery-of-the-whole-loop coverage is `test_concurrent_delivery.py`
in M2 (agent loop); this test proves the lease primitive itself.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from memory import connection as connection_module
from memory import incident_store, run_store

pytestmark = pytest.mark.integration


def _make_run(conn: psycopg.Connection) -> run_store.AgentRun:
    incident = incident_store.create_incident(
        conn, service="api", severity="sev2", title="t", description="d"
    )
    return run_store.create_run(conn, incident_id=incident.id)


def test_claim_lease_succeeds_when_unlocked(db_conn: psycopg.Connection) -> None:
    run = _make_run(db_conn)

    claimed = run_store.claim_lease(db_conn, run.id, "holder-A")

    assert claimed is not None
    assert claimed.locked_by == "holder-A"
    assert claimed.locked_until is not None


def test_second_claim_fails_while_lease_is_held(db_conn: psycopg.Connection) -> None:
    run = _make_run(db_conn)
    run_store.claim_lease(db_conn, run.id, "holder-A")

    second = run_store.claim_lease(db_conn, run.id, "holder-B")

    assert second is None


def test_lease_is_reclaimable_after_expiry(db_conn: psycopg.Connection) -> None:
    run = _make_run(db_conn)
    run_store.claim_lease(db_conn, run.id, "holder-A", lease_seconds=0)

    time.sleep(0.05)  # let the zero-second lease expire

    reclaimed = run_store.claim_lease(db_conn, run.id, "holder-B")

    assert reclaimed is not None
    assert reclaimed.locked_by == "holder-B"


def test_renew_lease_extends_only_for_the_current_holder(db_conn: psycopg.Connection) -> None:
    run = _make_run(db_conn)
    run_store.claim_lease(db_conn, run.id, "holder-A")

    assert run_store.renew_lease(db_conn, run.id, "holder-A") is True
    assert run_store.renew_lease(db_conn, run.id, "holder-B") is False


def test_release_lease_then_allows_a_new_claimant(db_conn: psycopg.Connection) -> None:
    run = _make_run(db_conn)
    run_store.claim_lease(db_conn, run.id, "holder-A")

    assert run_store.release_lease(db_conn, run.id, "holder-A") is True

    reclaimed = run_store.claim_lease(db_conn, run.id, "holder-B")
    assert reclaimed is not None
    assert reclaimed.locked_by == "holder-B"


# --- find_orphaned_runs (agent/sweeper.py's residual-risk backstop query) -----------------


def test_find_orphaned_runs_selects_a_running_row_with_an_expired_lease(
    db_conn: psycopg.Connection,
) -> None:
    run = _make_run(db_conn)
    run_store.claim_lease(db_conn, run.id, "holder-A", lease_seconds=0)
    time.sleep(0.05)  # let the zero-second lease expire without any exception ever raising

    orphaned = run_store.find_orphaned_runs(db_conn)

    assert [r.id for r in orphaned] == [run.id]
    assert orphaned[0].locked_by == "holder-A"  # untouched — the sweeper only reads


def test_find_orphaned_runs_excludes_a_run_with_a_live_lease(db_conn: psycopg.Connection) -> None:
    run = _make_run(db_conn)
    run_store.claim_lease(db_conn, run.id, "holder-A", lease_seconds=90)

    assert run_store.find_orphaned_runs(db_conn) == []


def test_find_orphaned_runs_excludes_a_run_never_yet_claimed(db_conn: psycopg.Connection) -> None:
    # A freshly created run is `status='running'` with no lease ever taken
    # (`locked_until IS NULL`) — the ordinary "about to start" state, not an orphan.
    _make_run(db_conn)

    assert run_store.find_orphaned_runs(db_conn) == []


def test_find_orphaned_runs_excludes_a_terminal_run_with_an_expired_lease(
    db_conn: psycopg.Connection,
) -> None:
    run = _make_run(db_conn)
    run_store.claim_lease(db_conn, run.id, "holder-A", lease_seconds=0)
    run_store.advance_step(db_conn, run.id, step_index=1, status="completed")
    time.sleep(0.05)

    assert run_store.find_orphaned_runs(db_conn) == []


def test_two_concurrent_claimants_exactly_one_wins(crdb_dsn: str) -> None:
    """Real thread-level race on separate connections — the actual double-delivery shape."""
    setup_conn = connection_module.connect(dsn=crdb_dsn, autocommit=False)
    try:
        run = _make_run(setup_conn)
    finally:
        setup_conn.close()

    barrier = threading.Barrier(2)

    def _claim(holder: str) -> run_store.AgentRun | None:
        conn = connection_module.connect(dsn=crdb_dsn, autocommit=False)
        try:
            barrier.wait(timeout=5)  # maximize the chance both UPDATEs overlap
            return run_store.claim_lease(conn, run.id, holder)
        finally:
            conn.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        future_a = pool.submit(_claim, "holder-A")
        future_b = pool.submit(_claim, "holder-B")
        result_a, result_b = future_a.result(), future_b.result()

    winners = [r for r in (result_a, result_b) if r is not None]
    losers = [r for r in (result_a, result_b) if r is None]
    assert len(winners) == 1
    assert len(losers) == 1
