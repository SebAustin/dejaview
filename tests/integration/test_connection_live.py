"""Integration tests for `memory.connection` against a live CockroachDB.

Complements `tests/unit/test_connection.py` (fake connections, pure logic) with the real
driver: liveness check survives a healthy connection, and a connection closed out-of-band
(simulating a serverless idle-timeout or network blip) is transparently replaced.
"""

from __future__ import annotations

import pytest

from memory.connection import ConnectionManager

pytestmark = pytest.mark.integration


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
