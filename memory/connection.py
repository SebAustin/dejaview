"""CockroachDB connection lifecycle (PLAN.md §2.5).

One connection per warm Lambda container, reused across invocations. A Lambda container
serves one request at a time, so a single module-global connection is correct — an
in-process pool would waste connections against the CockroachDB serverless free-tier limit.
Peak total connections are bounded instead by Lambda reserved concurrency (infra, not here).

Liveness is checked with a cheap ``SELECT 1`` before reuse; a dead/aborted connection is
discarded and a fresh one opened, then wrapped by the shared retry helper (``memory/retry.py``)
for the actual work.
"""

from __future__ import annotations

import contextlib
import os
import threading

import psycopg

from memory.logging_config import get_logger

logger = get_logger(__name__)

_APP_NAME = os.environ.get("APP_NAME", "dejaview")
_DEFAULT_DSN_ENV_VAR = "DATABASE_URL"


class ConnectionConfigError(RuntimeError):
    """Raised when the configured DSN environment variable is missing or empty."""


def _dsn_from_env(env_var: str = _DEFAULT_DSN_ENV_VAR) -> str:
    dsn = os.environ.get(env_var)
    if not dsn:
        raise ConnectionConfigError(f"{env_var} is not set; see .env.example")
    return dsn


def connect(dsn: str | None = None, *, autocommit: bool = False) -> psycopg.Connection:
    """Open a new CockroachDB connection.

    Args:
        dsn: Explicit DSN; defaults to reading ``DATABASE_URL`` from the environment.
        autocommit: When True, each statement commits immediately (used by the migration
            runner for DDL). Store operations use the default (False) so the shared retry
            helper controls transaction boundaries.

    Returns:
        An open, TLS-negotiated (per the DSN's ``sslmode``) psycopg connection tagged with
        ``application_name`` for visibility in the CockroachDB console.
    """
    resolved_dsn = dsn or _dsn_from_env()
    return psycopg.connect(resolved_dsn, autocommit=autocommit, application_name=_APP_NAME)


class ConnectionManager:
    """Lazily creates and reuses one connection per process (per warm container)."""

    def __init__(self, dsn_env_var: str = _DEFAULT_DSN_ENV_VAR) -> None:
        self._dsn_env_var = dsn_env_var
        self._conn: psycopg.Connection | None = None
        self._lock = threading.Lock()

    def get(self) -> psycopg.Connection:
        """Return a live connection, transparently reconnecting if the held one died."""
        with self._lock:
            if self._conn is not None and not self._is_alive(self._conn):
                logger.warning("connection_dead_reconnecting")
                self._close_quietly(self._conn)
                self._conn = None
            if self._conn is None:
                self._conn = connect(dsn=_dsn_from_env(self._dsn_env_var))
                logger.info("connection_opened")
            return self._conn

    def reset(self) -> None:
        """Force-close and discard the held connection (used by tests/teardown)."""
        with self._lock:
            if self._conn is not None:
                self._close_quietly(self._conn)
                self._conn = None

    @staticmethod
    def _is_alive(conn: psycopg.Connection) -> bool:
        if conn.closed:
            return False
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
            conn.rollback()  # close the implicit txn SELECT 1 opened; leave conn idle
            return True
        except psycopg.Error:
            return False

    @staticmethod
    def _close_quietly(conn: psycopg.Connection) -> None:
        with contextlib.suppress(psycopg.Error):
            conn.close()


_manager = ConnectionManager()


def get_connection() -> psycopg.Connection:
    """Return the process-wide CockroachDB connection, reconnecting if needed."""
    return _manager.get()


def reset_connection() -> None:
    """Close and discard the process-wide connection (used by tests)."""
    _manager.reset()
