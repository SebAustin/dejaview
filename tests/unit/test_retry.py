"""Unit tests for `memory.retry` — the shared SQLSTATE 40001 retry helper (NFR-5).

Uses a fake connection/cursor so this exercises pure retry logic without any DB.
"""

from __future__ import annotations

import psycopg
import pytest

from memory.retry import RetryExhaustedError, is_serialization_failure, run_in_txn, run_read


class _FakeCursor:
    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False


class _FakeConnection:
    """Records commit/rollback calls; `cursor()` yields a no-op context manager."""

    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.last_row_factory: object | None = None

    def cursor(self, row_factory: object | None = None) -> _FakeCursor:
        self.last_row_factory = row_factory
        return _FakeCursor()

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


def _serialization_failure() -> psycopg.errors.SerializationFailure:
    return psycopg.errors.SerializationFailure("restart transaction")


def test_is_serialization_failure_true_for_sqlstate_40001() -> None:
    assert is_serialization_failure(_serialization_failure())


def test_is_serialization_failure_false_for_unrelated_exceptions() -> None:
    assert not is_serialization_failure(ValueError("boom"))
    assert not is_serialization_failure(psycopg.errors.UniqueViolation("dup"))


def test_run_in_txn_commits_on_first_success() -> None:
    conn = _FakeConnection()

    result = run_in_txn(conn, lambda cur: "ok", sleep=lambda _seconds: None)

    assert result == "ok"
    assert conn.commits == 1
    assert conn.rollbacks == 0


def test_run_in_txn_retries_serialization_failures_then_succeeds() -> None:
    conn = _FakeConnection()
    attempts = {"count": 0}
    recorded_sleeps: list[float] = []

    def flaky(_cur: object) -> str:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise _serialization_failure()
        return "eventually ok"

    result = run_in_txn(conn, flaky, sleep=recorded_sleeps.append)

    assert result == "eventually ok"
    assert attempts["count"] == 3
    assert conn.commits == 1
    assert conn.rollbacks == 2
    assert len(recorded_sleeps) == 2
    assert all(delay >= 0 for delay in recorded_sleeps)


def test_run_in_txn_raises_retry_exhausted_after_max_retries() -> None:
    conn = _FakeConnection()

    def always_conflicts(_cur: object) -> None:
        raise _serialization_failure()

    with pytest.raises(RetryExhaustedError) as exc_info:
        run_in_txn(conn, always_conflicts, max_retries=2, sleep=lambda _seconds: None)

    assert exc_info.value.attempts == 3  # 1 initial try + 2 retries
    assert conn.commits == 0
    assert conn.rollbacks == 3


def test_run_in_txn_does_not_retry_non_serialization_errors() -> None:
    conn = _FakeConnection()

    def broken(_cur: object) -> None:
        raise ValueError("not retryable")

    with pytest.raises(ValueError, match="not retryable"):
        run_in_txn(conn, broken, sleep=lambda _seconds: None)

    assert conn.commits == 0
    assert conn.rollbacks == 1


def test_run_in_txn_rolls_back_on_non_psycopg_exception_mid_fn() -> None:
    conn = _FakeConnection()

    def raises_runtime_error(_cur: object) -> None:
        raise RuntimeError("app bug, not a DB error")

    with pytest.raises(RuntimeError):
        run_in_txn(conn, raises_runtime_error, sleep=lambda _seconds: None)

    assert conn.rollbacks == 1
    assert conn.commits == 0


# --- run_read (M10, docs/COCKROACHDB_REVIEW.md robustness review) -----------------------


def test_run_read_commits_on_success() -> None:
    conn = _FakeConnection()

    result = run_read(conn, lambda cur: "some rows")

    assert result == "some rows"
    assert conn.commits == 1
    assert conn.rollbacks == 0


def test_run_read_rolls_back_instead_of_leaving_the_connection_mid_transaction_on_failure() -> None:
    """M10: the bug this fixes — a bare `with conn.cursor() as cur: ...` followed by a
    `conn.commit()` OUTSIDE the cursor block skips the commit entirely if `execute` raises,
    leaving the connection in `InFailedSqlTransaction` for every later statement. `run_read`
    must always roll back on failure instead.
    """
    conn = _FakeConnection()

    def _boom(_cur: object) -> None:
        raise psycopg.OperationalError("simulated statement_timeout (57014)")

    with pytest.raises(psycopg.OperationalError):
        run_read(conn, _boom)

    assert conn.rollbacks == 1
    assert conn.commits == 0


def test_run_read_passes_through_the_row_factory() -> None:
    conn = _FakeConnection()
    sentinel_row_factory = object()

    run_read(conn, lambda cur: None, row_factory=sentinel_row_factory)

    assert conn.last_row_factory is sentinel_row_factory
