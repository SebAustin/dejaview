"""Per-API-key daily invocation ceiling (§9) — checked BEFORE any Bedrock call.

Only endpoints that trigger an agent run (ingest) call this; read-only GETs never count
against the ceiling, so a judge/dashboard polling the API can't itself exhaust a demo key.
"""

from __future__ import annotations

import psycopg

from api import config
from api.errors import CeilingExceededError
from memory import usage_store


def enforce_daily_ceiling(
    conn: psycopg.Connection, api_key_hash: str, *, ceiling: int | None = None
) -> int:
    """Atomically increment today's usage counter and reject once the ceiling is exceeded.

    Args:
        conn: An open psycopg connection.
        api_key_hash: From `api.auth.authenticate`.
        ceiling: Override for `config.DAILY_INVOCATION_CEILING` (tests use a small value).

    Returns:
        The post-increment count (for logging/response headers).

    Raises:
        CeilingExceededError: the count after this increment exceeds the ceiling. Note the
            increment already happened — a rejected call still "spends" one unit of ceiling,
            which is intentional: it costs the caller nothing extra to keep retrying past
            the limit, but it does bound how much the counter itself can be inflated by a
            hammering client without ever reaching a real Bedrock call.
    """
    limit = config.DAILY_INVOCATION_CEILING if ceiling is None else ceiling
    count = usage_store.increment_and_get_usage(conn, api_key_hash=api_key_hash)
    if count > limit:
        raise CeilingExceededError(
            f"daily invocation ceiling of {limit} exceeded ({count} so far today)"
        )
    return count


__all__ = ["enforce_daily_ceiling"]
