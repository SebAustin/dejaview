"""Unit tests for `memory.connection.ConnectionManager` (no DB — fake connections)."""

from __future__ import annotations

import psycopg
import pytest

from memory.connection import ConnectionManager


class _FakeCursor:
    def __init__(self, owner: _FakeConnection) -> None:
        self._owner = owner

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False

    def execute(self, _sql: str) -> None:
        if self._owner.raises_on_execute:
            raise psycopg.OperationalError("connection lost")

    def fetchone(self) -> tuple[int]:
        return (1,)


class _FakeConnection:
    """Minimal stand-in for `psycopg.Connection` covering what `ConnectionManager` touches."""

    def __init__(self, *, raises_on_execute: bool = False) -> None:
        self.closed = 0  # psycopg uses an int-like falsy/truthy "closed" flag
        self.raises_on_execute = raises_on_execute
        self.rollback_calls = 0
        self.close_calls = 0

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self)

    def rollback(self) -> None:
        self.rollback_calls += 1

    def close(self) -> None:
        self.close_calls += 1
        self.closed = 1


@pytest.fixture
def manager() -> ConnectionManager:
    return ConnectionManager()


def test_get_lazily_opens_a_connection_on_first_call(
    manager: ConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeConnection()
    monkeypatch.setattr("memory.connection.connect", lambda dsn: fake)
    monkeypatch.setattr("memory.connection._dsn_from_env", lambda _env_var: "dsn")

    result = manager.get()

    assert result is fake


def test_get_reuses_a_live_connection_across_calls(
    manager: ConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    created: list[_FakeConnection] = []

    def _connect(dsn: str) -> _FakeConnection:
        conn = _FakeConnection()
        created.append(conn)
        return conn

    monkeypatch.setattr("memory.connection.connect", _connect)
    monkeypatch.setattr("memory.connection._dsn_from_env", lambda _env_var: "dsn")

    first = manager.get()
    second = manager.get()

    assert first is second
    assert len(created) == 1


def test_get_reconnects_when_the_held_connection_is_dead(
    manager: ConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    dead = _FakeConnection(raises_on_execute=True)
    alive = _FakeConnection()
    connections: list[_FakeConnection] = [dead, alive]

    monkeypatch.setattr("memory.connection.connect", lambda dsn: connections.pop(0))
    monkeypatch.setattr("memory.connection._dsn_from_env", lambda _env_var: "dsn")

    first = manager.get()
    assert first is dead

    second = manager.get()
    assert second is alive
    assert dead.close_calls == 1


def test_reset_closes_and_discards_the_held_connection(
    manager: ConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeConnection()
    monkeypatch.setattr("memory.connection.connect", lambda dsn: fake)
    monkeypatch.setattr("memory.connection._dsn_from_env", lambda _env_var: "dsn")

    manager.get()
    manager.reset()

    assert fake.close_calls == 1


def test_dsn_config_error_when_env_var_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    from memory.connection import ConnectionConfigError, _dsn_from_env

    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ConnectionConfigError):
        _dsn_from_env()


def test_dsn_config_reads_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    from memory.connection import _dsn_from_env

    monkeypatch.setenv("DATABASE_URL", "postgresql://example/dejaview")
    assert _dsn_from_env() == "postgresql://example/dejaview"
