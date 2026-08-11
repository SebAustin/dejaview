"""Pytest fixtures for integration tests: a local single-node CockroachDB cluster.

Session-scoped: spawns `cockroach start-single-node --insecure` once per test session on a
dedicated, OS-assigned free port + temp store dir (never touching any developer-run cluster on
another port), applies `memory/schema.sql` (waiting for the vector-index background job), and
yields a DSN. Set `TEST_DATABASE_URL` to point tests at an already-running cluster instead (CI/dev
convenience) — in that case no process is spawned, only migrations are (re-)applied.

Ports default to a fresh OS-assigned free port per session rather than a fixed default. A fixed
port let a leftover cockroach process from a prior interrupted session (killed test run, crashed
shell, etc.) silently masquerade as "this session's cluster": `_wait_for_port` only confirms that
*something* answers on the port, not that it's the process this session just spawned — and a
stale, unrelated cluster can vanish (or start erroring) at any point with no connection to
anything the current session did. That produced the exact "cluster died mid-session for no
apparent reason" pattern, cascading into a wall of individually-confusing psycopg errors instead
of one clear diagnostic. Set `TEST_CRDB_PORT`/`TEST_CRDB_HTTP_PORT` to pin a specific port anyway
(e.g. to point external tooling at a predictable address); you own any collisions in that case.

If the cluster still dies mid-session for some other reason (resource limits, a genuine crash,
manual `kill`), `db_conn` fails fast: the first DB-backed test to hit a connection error runs one
bounded liveness re-check to rule out a one-off blip, then — if the cluster is truly gone —
raises a single clear diagnostic (address, process exit status, a tail of the cockroach process's
own captured output) and caches it so every later DB-backed test in the session fails fast with
that same message instead of re-deriving its own confusing low-level traceback.

The liveness re-check itself is a real `psycopg.connect` + `SELECT 1`, not a bare TCP handshake.
A cockroach node that's draining (killed but still tearing down) keeps its listening socket open
and answers new TCP connections right up until the process actually exits — it just rejects the
session at the SQL layer with `server is not accepting clients, try another node`. A TCP-only
recheck would see that open socket, conclude "still alive", and re-raise the original error
unchanged instead of caching the diagnostic — leaving most of the drain window's failures as raw,
individually-confusing tracebacks instead of the one clear message this fixture exists to produce.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import NoReturn

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from memory import connection as connection_module
from memory.migrate import run_migrations

STARTUP_TIMEOUT_SECONDS = 30.0

#: Bounded re-probe `db_conn` performs before declaring the cluster dead (see module
#: docstring) — short enough to not meaningfully slow a real failure down, long enough to
#: not misdiagnose a one-off blip as a dead cluster.
LIVENESS_RECHECK_TIMEOUT_SECONDS = 2.0

_LOG_TAIL_LINES = 20

_APP_TABLES = (
    "dejaview.api_usage",
    "dejaview.agent_run_steps",
    "dejaview.agent_runs",
    "dejaview.resolutions",
    "dejaview.memories",
    "dejaview.incident_events",
    "dejaview.incidents",
)


def _wait_for_port(host: str, port: int, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.5)
            if sock.connect_ex((host, port)) == 0:
                return
        time.sleep(0.2)
    raise TimeoutError(f"cockroach did not open {host}:{port} within {timeout}s")


def _probe_connection_alive(dsn: str, timeout: float) -> bool:
    """Bounded, real SQL round-trip used by `_ClusterHandle.diagnose`'s liveness re-check.

    Deliberately does *not* use a bare TCP connect (`_wait_for_port`): a draining cockroach
    node keeps its listening socket open — and will happily complete a TCP handshake — right
    up until the process exits, while rejecting every new SQL session with `server is not
    accepting clients, try another node`. Only an actual `psycopg.connect` + query surfaces
    that. `connect_timeout` bounds the connection attempt; `statement_timeout` (set via
    `options`) bounds the query itself, so a node that accepts the TCP/SQL handshake but then
    hangs can't turn this bounded re-check into an unbounded one.
    """
    connect_timeout_seconds = max(2, round(timeout))
    statement_timeout_ms = max(1, round(timeout * 1000))
    try:
        with psycopg.connect(
            dsn,
            connect_timeout=connect_timeout_seconds,
            options=f"-c statement_timeout={statement_timeout_ms}",
            autocommit=True,
        ) as conn:
            conn.execute("SELECT 1").fetchone()
        return True
    except psycopg.Error:
        return False


def _find_free_port() -> int:
    """Ask the OS for a free ephemeral TCP port on localhost (see module docstring)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("localhost", 0))
        return sock.getsockname()[1]


def _resolve_test_ports() -> tuple[int, int]:
    """SQL + HTTP ports for a locally spawned cluster: env override, else fresh free ports."""
    sql_port = os.environ.get("TEST_CRDB_PORT")
    http_port = os.environ.get("TEST_CRDB_HTTP_PORT")
    return (
        int(sql_port) if sql_port else _find_free_port(),
        int(http_port) if http_port else _find_free_port(),
    )


def _tail_log(log_path: Path | None, lines: int = _LOG_TAIL_LINES) -> str:
    """Best-effort tail of the cockroach process's captured stdout+stderr, for diagnostics."""
    if log_path is None:
        return "(no cockroach output captured: cluster was supplied externally)"
    if not log_path.exists():
        return "(no cockroach output captured: log file not found)"
    content = log_path.read_text(errors="replace").splitlines()
    if not content:
        return "(cockroach produced no output)"
    tail = "\n".join(content[-lines:])
    return f"last {min(lines, len(content))} line(s) of cockroach output:\n{tail}"


def _create_test_database(admin_dsn: str) -> None:
    with psycopg.connect(admin_dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("CREATE DATABASE IF NOT EXISTS dejaview")


def _spawn_local_cluster() -> tuple[subprocess.Popen[bytes], str, Path]:
    """Start a dedicated single-node cluster; returns `(process, dsn, log_path)`.

    Raises:
        RuntimeError: `_wait_for_port` timed out, or a port collision let something else
            answer on the chosen port while the process we spawned exited immediately —
            either way, we refuse to silently hand back a DSN we don't actually control.
    """
    cockroach_bin = shutil.which("cockroach")
    if cockroach_bin is None:
        pytest.skip("cockroach binary not found on PATH; skipping integration tests")

    sql_port, http_port = _resolve_test_ports()
    store_dir = tempfile.mkdtemp(prefix="dejaview-test-crdb-")
    log_path = Path(store_dir) / "cockroach-process.log"
    with log_path.open("wb") as log_file:
        proc = subprocess.Popen(
            [
                cockroach_bin,
                "start-single-node",
                "--insecure",
                f"--store={store_dir}",
                f"--listen-addr=localhost:{sql_port}",
                f"--http-addr=localhost:{http_port}",
            ],
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )

    try:
        _wait_for_port("localhost", sql_port, STARTUP_TIMEOUT_SECONDS)
    except TimeoutError:
        proc.terminate()
        raise RuntimeError(
            f"cockroach did not open localhost:{sql_port} within {STARTUP_TIMEOUT_SECONDS}s\n"
            f"{_tail_log(log_path)}"
        ) from None

    if proc.poll() is not None:
        # localhost:{sql_port} answered (_wait_for_port succeeded) but the process we just
        # spawned has already exited — something else is bound to that port. Proceeding would
        # silently run the whole session against a cluster we neither own nor can tear down.
        raise RuntimeError(
            f"cockroach exited immediately (code {proc.returncode}) even though "
            f"localhost:{sql_port} is accepting connections — a stale, unrelated process is "
            f"likely already bound to that port. Free the port (or set TEST_CRDB_PORT to an "
            f"unused one) and retry.\n{_tail_log(log_path)}"
        )

    admin_dsn = f"postgresql://root@localhost:{sql_port}/defaultdb?sslmode=disable"
    _create_test_database(admin_dsn)
    dsn = f"postgresql://root@localhost:{sql_port}/dejaview?sslmode=disable"
    return proc, dsn, log_path


@dataclass
class _ClusterHandle:
    """Session-scoped record of the cluster DB-backed tests run against.

    Turns "the cluster died mid-session" from ~N individually-confusing per-test tracebacks
    into one clear, cached diagnostic — see the module docstring.
    """

    dsn: str
    host: str
    port: int
    proc: subprocess.Popen[bytes] | None
    log_path: Path | None
    _dead_reason: str | None = field(default=None, init=False, repr=False)

    def fail_if_confirmed_dead(self) -> None:
        """Fail fast, with the cached diagnostic, if a prior test already confirmed death."""
        if self._dead_reason is not None:
            pytest.fail(self._dead_reason, pytrace=False)

    def diagnose(self, cause: BaseException) -> NoReturn:
        """Handle a connection failure: confirm death (once) and raise accordingly.

        Runs one bounded liveness re-check — a real `psycopg.connect` + `SELECT 1` against
        `self.dsn`, not a bare TCP handshake (see `_probe_connection_alive`), so a draining
        node that still accepts TCP connections but rejects SQL sessions is correctly
        classified as dead rather than "still fine". If the re-check succeeds, this looks
        like a one-off blip rather than a dead cluster — re-raise `cause` unmodified and don't
        cache anything (caching a transient error as "the cluster is dead" would make the
        suite flaky in the other direction). If the re-check fails, build and cache one clear
        diagnostic and fail with it; every later call in the session short-circuits via
        `fail_if_confirmed_dead` before even attempting to connect.
        """
        if self._dead_reason is not None:
            pytest.fail(self._dead_reason, pytrace=False)

        if _probe_connection_alive(self.dsn, LIVENESS_RECHECK_TIMEOUT_SECONDS):
            raise cause

        self._dead_reason = self._build_diagnostic(cause)
        pytest.fail(self._dead_reason, pytrace=False)

    def _build_diagnostic(self, cause: BaseException) -> str:
        if self.proc is None:
            process_status = (
                "cluster was supplied externally via TEST_DATABASE_URL; no process to inspect"
            )
        else:
            exit_code = self.proc.poll()
            process_status = (
                f"cockroach process exited with code {exit_code}"
                if exit_code is not None
                else "cockroach process is still running but is no longer accepting SQL "
                "connections (e.g. draining, or otherwise refusing new sessions)"
            )
        return (
            f"the test CockroachDB at {self.host}:{self.port} stopped responding mid-session "
            f"— this is a harness failure, not an application failure.\n"
            f"{process_status}\n"
            f"{_tail_log(self.log_path)}\n"
            f"original error: {cause!r}"
        )


@pytest.fixture(scope="session")
def _cluster_handle() -> Iterator[_ClusterHandle]:
    """Session-scoped handle backing `crdb_dsn` and `db_conn`'s liveness diagnostics."""
    external_dsn = os.environ.get("TEST_DATABASE_URL")
    if external_dsn:
        run_migrations(dsn=external_dsn)
        parsed = conninfo_to_dict(external_dsn)
        yield _ClusterHandle(
            dsn=external_dsn,
            host=str(parsed.get("host") or "localhost"),
            port=int(parsed.get("port") or 5432),
            proc=None,
            log_path=None,
        )
        return

    proc, dsn, log_path = _spawn_local_cluster()
    parsed = conninfo_to_dict(dsn)
    handle = _ClusterHandle(
        dsn=dsn,
        host=str(parsed["host"]),
        port=int(parsed["port"]),
        proc=proc,
        log_path=log_path,
    )
    try:
        run_migrations(dsn=dsn)
        yield handle
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(log_path.parent, ignore_errors=True)


@pytest.fixture
def crdb_dsn(_cluster_handle: _ClusterHandle) -> str:
    """DSN for a live, migrated CockroachDB instance backed by one cluster per session.

    Function-scoped (re-invoked per test) even though the underlying cluster is spawned once
    per session (`_cluster_handle`): re-checking `fail_if_confirmed_dead` on every test's setup
    — not just once — is what lets tests that open their own connection straight from this DSN
    (bypassing `db_conn`, e.g. concurrency tests needing several raw connections) also fail fast
    with the cached diagnostic instead of their own raw psycopg traceback, once some earlier
    test has already confirmed the cluster is dead. See the module docstring and
    `_cluster_handle` for spawn, port-selection, and liveness-diagnostic behavior.
    """
    _cluster_handle.fail_if_confirmed_dead()
    return _cluster_handle.dsn


@pytest.fixture
def db_conn(crdb_dsn: str, _cluster_handle: _ClusterHandle) -> Iterator[psycopg.Connection]:
    """Function-scoped connection to the test cluster; wipes app tables before each test.

    Fails fast with one clear, cached diagnostic (see `_ClusterHandle.diagnose`) instead of a
    raw psycopg traceback if the cluster has died mid-session.
    """
    _cluster_handle.fail_if_confirmed_dead()
    try:
        conn = connection_module.connect(dsn=crdb_dsn, autocommit=False)
        with conn.cursor() as cur:
            cur.execute(f"TRUNCATE TABLE {', '.join(_APP_TABLES)} CASCADE")
        conn.commit()
    except psycopg.Error as exc:
        _cluster_handle.diagnose(exc)
    yield conn
    conn.rollback()
    conn.close()
