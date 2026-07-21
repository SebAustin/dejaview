"""Integration tests for `memory.connection` against a live CockroachDB.

Complements `tests/unit/test_connection.py` (fake connections, pure logic) with the real
driver: liveness check survives a healthy connection, and a connection closed out-of-band
(simulating a serverless idle-timeout or network blip) is transparently replaced.
"""

from __future__ import annotations

import pytest

from memory.connection import ConnectionManager, connect

pytestmark = pytest.mark.integration


def test_connect_sets_statement_and_idle_in_transaction_timeouts(crdb_dsn: str) -> None:
    """docs/COCKROACHDB_REVIEW.md §3: every connection carries a bounded statement_timeout
    and idle_in_transaction_session_timeout so an abandoned session can't hold row locks
    indefinitely — verify the session GUCs actually took effect, not just that connect()
    didn't raise.
    """
    conn = connect(dsn=crdb_dsn)
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW statement_timeout")
            (statement_timeout,) = cur.fetchone()
            cur.execute("SHOW idle_in_transaction_session_timeout")
            (idle_timeout,) = cur.fetchone()
        conn.rollback()

        assert statement_timeout == "10000"
        assert idle_timeout == "5000"
    finally:
        conn.close()


def test_connect_honors_env_var_overrides_for_session_timeouts(
    crdb_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_TIMEOUT_MS", "30000")
    monkeypatch.setenv("IDLE_IN_TRANSACTION_SESSION_TIMEOUT_MS", "15000")

    conn = connect(dsn=crdb_dsn)
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW statement_timeout")
            (statement_timeout,) = cur.fetchone()
            cur.execute("SHOW idle_in_transaction_session_timeout")
            (idle_timeout,) = cur.fetchone()
        conn.rollback()

        assert statement_timeout == "30000"
        assert idle_timeout == "15000"
    finally:
        conn.close()


def test_manager_opens_and_reuses_a_real_connection(
    crdb_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", crdb_dsn)
    manager = ConnectionManager()

    first = manager.get()
    second = manager.get()

    assert first is second
    with first.cursor() as cur:
        cur.execute("SELECT 1")
        assert cur.fetchone() == (1,)
    first.rollback()
    manager.reset()


def test_manager_reconnects_after_the_connection_is_closed_externally(
    crdb_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", crdb_dsn)
    manager = ConnectionManager()

    first = manager.get()
    first.close()  # simulate a serverless idle-timeout / dropped connection

    second = manager.get()

    assert second is not first
    assert not second.closed
    with second.cursor() as cur:
        cur.execute("SELECT 1")
        assert cur.fetchone() == (1,)
    second.rollback()
    manager.reset()
