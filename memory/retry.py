"""Shared SQLSTATE 40001 (SERIALIZABLE conflict) retry helper (NFR-5, PLAN.md §3.3).

Every multi-statement write in the memory layer — and, later, the agent-loop state
machine — goes through :func:`run_in_txn` instead of an ad-hoc retry loop. Seq/step
monotonicity is computed inside the same transaction as the write it guards, so a retry
re-derives a correct value rather than duplicating (see ``memory/event_store.py``).
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from typing import Any

import psycopg

from memory.logging_config import get_logger

logger = get_logger(__name__)

SERIALIZATION_FAILURE_SQLSTATE = "40001"
DEFAULT_MAX_RETRIES = 5
_BASE_DELAY_SECONDS = 0.05
_MAX_DELAY_SECONDS = 2.0


class RetryExhaustedError(RuntimeError):
    """Raised when a transaction still fails with 40001 after all retries are spent."""

    def __init__(self, attempts: int, cause: BaseException) -> None:
        super().__init__(f"transaction failed after {attempts} attempt(s): {cause}")
        self.attempts = attempts
        self.__cause__ = cause


def is_serialization_failure(exc: BaseException) -> bool:
    """True if `exc` is a CockroachDB SQLSTATE 40001 serialization failure.

    Works for `psycopg.errors.SerializationFailure` (which exposes `.sqlstate`) and for
    any other `psycopg.Error` subclass, since all of them carry `.sqlstate`.
    """
    return getattr(exc, "sqlstate", None) == SERIALIZATION_FAILURE_SQLSTATE


def _backoff_seconds(attempt: int) -> float:
    """Exponential backoff with full jitter, capped at `_MAX_DELAY_SECONDS`."""
    ceiling = min(_MAX_DELAY_SECONDS, _BASE_DELAY_SECONDS * (2**attempt))
    return random.uniform(0, ceiling)


def run_in_txn[T](
    conn: psycopg.Connection,
    fn: Callable[[psycopg.Cursor], T],
    *,
    max_retries: int = DEFAULT_MAX_RETRIES,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Run `fn(cursor)` inside a transaction, retrying on SQLSTATE 40001.

    On success the transaction commits and the result is returned. On any exception the
    transaction is rolled back; if the exception is a 40001 serialization failure and
    retries remain, it backs off (exponential + full jitter) and retries from scratch —
    otherwise it re-raises (wrapped in `RetryExhaustedError` once retries are exhausted).

    Args:
        conn: An open psycopg connection with `autocommit=False`.
        fn: Performs the transaction's statements against a cursor and returns a result.
            Must be idempotent/side-effect-free outside the transaction, since a
            serialization failure re-runs it from scratch.
        max_retries: Maximum retry attempts after the first try (default `DEFAULT_MAX_RETRIES`).
        sleep: Injectable sleep function; tests pass a recording stub to avoid real delays.

    Returns:
        Whatever `fn` returns.

    Raises:
        RetryExhaustedError: `fn` kept failing with 40001 after `max_retries` retries.
        Exception: any non-retryable exception raised by `fn`, after rollback.
    """
    attempt = 0
    while True:
        try:
            with conn.cursor() as cur:
                result = fn(cur)
            conn.commit()
            if attempt > 0:
                logger.info("txn_retry_succeeded", attempts=attempt + 1)
            return result
        except Exception as exc:
            conn.rollback()
            retryable = isinstance(exc, psycopg.Error) and is_serialization_failure(exc)
            if not retryable:
                raise
            if attempt >= max_retries:
                logger.error("txn_retry_exhausted", attempts=attempt + 1)
                raise RetryExhaustedError(attempt + 1, exc) from exc
            delay = _backoff_seconds(attempt)
            logger.warning(
                "txn_serialization_conflict_retrying",
                attempt=attempt + 1,
                delay_seconds=round(delay, 4),
            )
            sleep(delay)
            attempt += 1


def run_read[T](
    conn: psycopg.Connection,
    fn: Callable[[psycopg.Cursor], T],
    *,
    row_factory: Any | None = None,
) -> T:
    """Run a read-only `fn(cursor)` and always leave `conn` idle afterwards (M10,
    docs/COCKROACHDB_REVIEW.md robustness review).

    Every read-only store function used to do `with conn.cursor() as cur: ...` followed by
    a bare `conn.commit()` call sitting OUTSIDE the cursor block. If `fn` (an `execute`)
    raised, that `commit()` was skipped and the pooled/warm connection was left in
    CockroachDB's `InFailedSqlTransaction` state — every later statement on that same
    connection then failed with a confusing "current transaction is aborted" error instead
    of the original one. `run_read` wraps the same pattern in `try/finally` so a failure
    always rolls back and a success always commits, either way returning the connection to
    a clean idle state before this function returns (or re-raises).

    Args:
        conn: An open psycopg connection.
        fn: Performs the read against a cursor and returns a result.
        row_factory: Optional cursor row factory (e.g. `psycopg.rows.tuple_row`).

    Returns:
        Whatever `fn` returns.
    """
    kwargs: dict[str, Any] = {} if row_factory is None else {"row_factory": row_factory}
    try:
        with conn.cursor(**kwargs) as cur:
            result = fn(cur)
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
