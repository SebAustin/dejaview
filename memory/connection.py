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
from urllib.parse import parse_qs, urlsplit

import psycopg

from memory.logging_config import get_logger

logger = get_logger(__name__)

_APP_NAME = os.environ.get("APP_NAME", "dejaview")
_DEFAULT_DSN_ENV_VAR = "DATABASE_URL"

#: docs/COCKROACHDB_REVIEW.md §3 (MEDIUM): every connection gets a bounded `statement_timeout`
#: and `idle_in_transaction_session_timeout` so an abandoned/hung statement or a transaction
#: left open by a Lambda killed mid-`run_in_txn` can't hold row locks indefinitely — defense
#: in depth alongside (not a replacement for) the run lease's own `locked_until` expiry
#: (`memory/run_store.py`, `DEFAULT_LEASE_SECONDS = 90`). Both are overridable via env vars,
#: sized comfortably inside a Lambda invocation's own timeout budget by default; call sites
#: that legitimately need more headroom (deliberately slow/interactive work) should raise
#: these via the env vars rather than disabling the feature.
_STATEMENT_TIMEOUT_ENV_VAR = "STATEMENT_TIMEOUT_MS"
_IDLE_IN_TRANSACTION_SESSION_TIMEOUT_ENV_VAR = "IDLE_IN_TRANSACTION_SESSION_TIMEOUT_MS"
_DEFAULT_STATEMENT_TIMEOUT_MS = "10000"
_DEFAULT_IDLE_IN_TRANSACTION_SESSION_TIMEOUT_MS = "5000"

#: Hosts allowed to skip certificate-verified TLS (local single-node dev clusters only,
#: PLAN.md §2.5 / SECURITY.md F1).
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

#: `sslmode` values that actually verify the server certificate (protect against MITM), as
#: opposed to `require`/`prefer`/`allow`/`disable` which either accept any cert or none.
_VERIFIED_TLS_SSLMODES = frozenset({"verify-full", "verify-ca"})


class ConnectionConfigError(RuntimeError):
    """Raised when the configured DSN environment variable is missing or empty."""


class InsecureConnectionError(RuntimeError):
    """Raised when a non-local DSN doesn't request certificate-verified TLS (SECURITY.md
    F1, MEDIUM: "CRDB TLS not enforced in code" — a misconfigured SSM DSN could otherwise
    connect unencrypted or without cert verification with no guardrail).
    """


def _dsn_from_env(env_var: str = _DEFAULT_DSN_ENV_VAR) -> str:
    dsn = os.environ.get(env_var)
    if not dsn:
        raise ConnectionConfigError(f"{env_var} is not set; see .env.example")
    return dsn


def _assert_tls_enforced(dsn: str) -> None:
    """Fail closed on a non-local DSN that doesn't request verified TLS (SECURITY.md F1).

    Local development against `cockroach start-single-node --insecure` legitimately uses
    `sslmode=disable` (no CA, no network exposure — PLAN.md §2.5/§7 M1). Anything reachable
    over the network (CockroachDB Cloud, any remote host) MUST set `sslmode=verify-full` (or
    `verify-ca`) so a misconfigured connection string can never silently fall back to an
    unencrypted or certificate-unverified connection (deploy-gate checklist, SECURITY.md §6).

    Raises:
        InsecureConnectionError: the DSN's host isn't local and its `sslmode` isn't one of
            `verify-full`/`verify-ca`.
    """
    parsed = urlsplit(dsn)
    host = parsed.hostname or ""
    if host in _LOCAL_HOSTS:
        return
    sslmode = parse_qs(parsed.query).get("sslmode", [None])[0]
    if sslmode not in _VERIFIED_TLS_SSLMODES:
        raise InsecureConnectionError(
            f"refusing to connect to non-local host {host!r} without certificate-verified "
            f"TLS (got sslmode={sslmode!r}); set sslmode=verify-full and sslrootcert to the "
            f"CockroachDB Cloud CA bundle (memory/certs/) — SECURITY.md F1"
        )


def _session_timeout_options() -> str:
    """Build the libpq ``options`` startup string setting both session timeouts (§3).

    Passed via the connection's ``options`` startup parameter (`-c name=value`, applied by
    the server before the connection is handed back) rather than a follow-up ``SET``
    statement, so the timeouts are in effect from the very first query — including the
    liveness check and the first `run_in_txn` call — with no extra round trip and no
    implicit-transaction bookkeeping on a freshly opened connection.
    """
    statement_timeout_ms = os.environ.get(_STATEMENT_TIMEOUT_ENV_VAR, _DEFAULT_STATEMENT_TIMEOUT_MS)
    idle_timeout_ms = os.environ.get(
        _IDLE_IN_TRANSACTION_SESSION_TIMEOUT_ENV_VAR,
        _DEFAULT_IDLE_IN_TRANSACTION_SESSION_TIMEOUT_MS,
    )
    return (
        f"-c statement_timeout={statement_timeout_ms} "
        f"-c idle_in_transaction_session_timeout={idle_timeout_ms}"
    )


def connect(dsn: str | None = None, *, autocommit: bool = False) -> psycopg.Connection:
    """Open a new CockroachDB connection.

    Args:
        dsn: Explicit DSN; defaults to reading ``DATABASE_URL`` from the environment.
        autocommit: When True, each statement commits immediately (used by the migration
            runner for DDL). Store operations use the default (False) so the shared retry
            helper controls transaction boundaries.

    Returns:
        An open, TLS-negotiated (per the DSN's ``sslmode``) psycopg connection tagged with
        ``application_name`` for visibility in the CockroachDB console, with
        ``statement_timeout``/``idle_in_transaction_session_timeout`` set per
        `_session_timeout_options` (§3; override via `STATEMENT_TIMEOUT_MS` /
        `IDLE_IN_TRANSACTION_SESSION_TIMEOUT_MS`).

    Raises:
        InsecureConnectionError: a non-local DSN doesn't request verified TLS (F1).
    """
    resolved_dsn = dsn or _dsn_from_env()
    _assert_tls_enforced(resolved_dsn)
    return psycopg.connect(
        resolved_dsn,
        autocommit=autocommit,
        application_name=_APP_NAME,
        options=_session_timeout_options(),
    )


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
