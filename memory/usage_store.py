"""Transactional store operations for `dejaview.api_usage` (§9 — per-key daily ceiling).

`increment_and_get_usage` is a single atomic `INSERT ... ON CONFLICT DO UPDATE
SET count = count + 1 RETURNING count`, so the caller (API handler) can compare the
returned count against the configured `DAILY_INVOCATION_CEILING` and reject with 429
*before* ever calling Bedrock — a leaked API key has a bounded blast radius.
"""

from __future__ import annotations

from datetime import date

import psycopg

from memory.logging_config import get_logger
from memory.retry import run_in_txn, run_read

logger = get_logger(__name__)


class ValidationError(ValueError):
    """Raised when usage-counter input fails app-layer validation before hitting SQL."""


def increment_and_get_usage(
    conn: psycopg.Connection,
    *,
    api_key_hash: str,
    day: date | None = None,
    max_retries: int | None = None,
) -> int:
    """Atomically increment today's invocation count for `api_key_hash` and return it.

    Args:
        conn: An open psycopg connection.
        api_key_hash: A hash of the API key (never the raw key — NFR-4 spirit applied to
            the usage counter too).
        day: The UTC day bucket; defaults to today.
        max_retries: Optional override for the 40001 retry budget.

    Returns:
        The post-increment count for `(api_key_hash, day)`.

    Raises:
        ValidationError: `api_key_hash` is empty.
    """
    if not api_key_hash:
        raise ValidationError("api_key_hash must be a non-empty string")
    bucket = day or date.today()

    def _txn(cur: psycopg.Cursor) -> int:
        cur.execute(
            """
            INSERT INTO dejaview.api_usage (api_key_hash, day, count)
            VALUES (%s, %s, 1)
            ON CONFLICT (api_key_hash, day) DO UPDATE SET count = dejaview.api_usage.count + 1
            RETURNING count
            """,
            (api_key_hash, bucket),
        )
        return cur.fetchone()[0]

    kwargs = {} if max_retries is None else {"max_retries": max_retries}
    count = run_in_txn(conn, _txn, **kwargs)
    logger.info("api_usage_incremented", count=count, day=str(bucket))
    return count


def get_usage(conn: psycopg.Connection, *, api_key_hash: str, day: date | None = None) -> int:
    """Return today's invocation count for `api_key_hash` without incrementing it."""
    bucket = day or date.today()

    def _read(cur: psycopg.Cursor) -> tuple[int] | None:
        cur.execute(
            "SELECT count FROM dejaview.api_usage WHERE api_key_hash = %s AND day = %s",
            (api_key_hash, bucket),
        )
        return cur.fetchone()

    row = run_read(conn, _read)
    return row[0] if row else 0


__all__ = ["ValidationError", "get_usage", "increment_and_get_usage"]
