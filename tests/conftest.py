"""Pytest fixtures for integration tests: a local single-node CockroachDB cluster.

Session-scoped: spawns `cockroach start-single-node --insecure` once per test session on a
dedicated port + temp store dir (never touching any developer-run cluster on another port),
applies `memory/schema.sql` (waiting for the vector-index background job), and yields a DSN.
Set `TEST_DATABASE_URL` to point tests at an already-running cluster instead (CI/dev
convenience) — in that case no process is spawned, only migrations are (re-)applied.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest

from memory import connection as connection_module
from memory.migrate import run_migrations

DEFAULT_TEST_PORT = int(os.environ.get("TEST_CRDB_PORT", "26310"))
DEFAULT_TEST_HTTP_PORT = int(os.environ.get("TEST_CRDB_HTTP_PORT", "26311"))
STARTUP_TIMEOUT_SECONDS = 30.0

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


def _create_test_database(admin_dsn: str) -> None:
    with psycopg.connect(admin_dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("CREATE DATABASE IF NOT EXISTS dejaview")


def _spawn_local_cluster() -> tuple[subprocess.Popen[bytes], str]:
    cockroach_bin = shutil.which("cockroach")
    if cockroach_bin is None:
        pytest.skip("cockroach binary not found on PATH; skipping integration tests")

    store_dir = tempfile.mkdtemp(prefix="dejaview-test-crdb-")
    proc = subprocess.Popen(
        [
            cockroach_bin,
            "start-single-node",
            "--insecure",
            f"--store={store_dir}",
            f"--listen-addr=localhost:{DEFAULT_TEST_PORT}",
            f"--http-addr=localhost:{DEFAULT_TEST_HTTP_PORT}",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for_port("localhost", DEFAULT_TEST_PORT, STARTUP_TIMEOUT_SECONDS)
    except TimeoutError:
        proc.terminate()
        raise
    admin_dsn = f"postgresql://root@localhost:{DEFAULT_TEST_PORT}/defaultdb?sslmode=disable"
    _create_test_database(admin_dsn)
    dsn = f"postgresql://root@localhost:{DEFAULT_TEST_PORT}/dejaview?sslmode=disable"
    return proc, dsn


@pytest.fixture(scope="session")
def crdb_dsn() -> Iterator[str]:
    """Session-scoped DSN for a live, migrated CockroachDB instance.

    Prefers `TEST_DATABASE_URL` if set; otherwise spawns a dedicated local single-node
    cluster (`--store` in a fresh temp dir, ports `TEST_CRDB_PORT`/`TEST_CRDB_HTTP_PORT`,
    default 26310/26311) for the duration of the test session and tears it down after.
    """
    external_dsn = os.environ.get("TEST_DATABASE_URL")
    if external_dsn:
        run_migrations(dsn=external_dsn)
        yield external_dsn
        return

    proc, dsn = _spawn_local_cluster()
    try:
        run_migrations(dsn=dsn)
        yield dsn
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(_store_dir_for(proc), ignore_errors=True)


def _store_dir_for(proc: subprocess.Popen[bytes]) -> str:
    """Best-effort extraction of the `--store=` arg used to launch `proc`, for cleanup."""
    args = getattr(proc, "args", None) or []
    for arg in args:
        if isinstance(arg, str) and arg.startswith("--store="):
            return arg.removeprefix("--store=")
    return str(Path(tempfile.gettempdir()))


@pytest.fixture
def db_conn(crdb_dsn: str) -> Iterator[psycopg.Connection]:
    """Function-scoped connection to the test cluster; wipes app tables before each test."""
    conn = connection_module.connect(dsn=crdb_dsn, autocommit=False)
    with conn.cursor() as cur:
        cur.execute(f"TRUNCATE TABLE {', '.join(_APP_TABLES)} CASCADE")
    conn.commit()
    yield conn
    conn.rollback()
    conn.close()
