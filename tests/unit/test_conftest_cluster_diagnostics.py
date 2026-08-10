"""Unit tests for tests/conftest.py's cluster-liveness diagnostics (Defect 8).

Pure-logic coverage for the pieces that turn "the test CockroachDB died mid-session" from a
wall of confusing per-test psycopg tracebacks into one clear, cached diagnostic — see
tests/conftest.py's module docstring for the full rationale and reproduction. No live
CockroachDB is required here: `_ClusterHandle.diagnose`'s liveness re-check is exercised via a
monkeypatched `_wait_for_port`, not a real cluster.
"""

from __future__ import annotations

import socket
import subprocess
from pathlib import Path

import pytest

from tests import conftest


def _fake_error(message: str) -> subprocess.SubprocessError:
    """A stand-in exception with the same `str()`/`repr()` shape tests assert on.

    Avoids importing psycopg here purely for constructing a throwaway error instance;
    `_ClusterHandle` only ever calls `repr()`/re-raises what it's given, so any exception
    works for these tests.
    """
    return subprocess.SubprocessError(message)


class _FakeProcess:
    """Minimal stand-in for `subprocess.Popen` exposing only what `_ClusterHandle` reads."""

    def __init__(self, returncode: int | None) -> None:
        self.returncode = returncode

    def poll(self) -> int | None:
        return self.returncode


def _make_handle(
    *,
    proc: _FakeProcess | None,
    log_path: Path | None,
    port: int = 26310,
) -> conftest._ClusterHandle:
    return conftest._ClusterHandle(
        dsn=f"postgresql://root@localhost:{port}/dejaview?sslmode=disable",
        host="localhost",
        port=port,
        proc=proc,  # type: ignore[arg-type]
        log_path=log_path,
    )


# --- _tail_log -----------------------------------------------------------------------------


def test_tail_log_reports_externally_supplied_cluster_when_log_path_is_none() -> None:
    assert "supplied externally" in conftest._tail_log(None)


def test_tail_log_reports_missing_file_distinctly_from_missing_log_path(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist.log"

    assert "log file not found" in conftest._tail_log(missing)


def test_tail_log_returns_only_the_last_n_lines(tmp_path: Path) -> None:
    log_path = tmp_path / "cockroach.log"
    log_path.write_text("\n".join(f"line {i}" for i in range(50)) + "\n")

    tail = conftest._tail_log(log_path, lines=5)

    assert "line 49" in tail
    assert "line 45" in tail
    assert "line 44" not in tail


def test_tail_log_handles_an_empty_file(tmp_path: Path) -> None:
    log_path = tmp_path / "empty.log"
    log_path.write_text("")

    assert "produced no output" in conftest._tail_log(log_path)


# --- _find_free_port / _resolve_test_ports --------------------------------------------------


def test_find_free_port_returns_a_bindable_port() -> None:
    port = conftest._find_free_port()

    assert 0 < port < 65536
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("localhost", port))  # would raise OSError if genuinely unavailable


def test_resolve_test_ports_honors_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_CRDB_PORT", "40001")
    monkeypatch.setenv("TEST_CRDB_HTTP_PORT", "40002")

    sql_port, http_port = conftest._resolve_test_ports()

    assert (sql_port, http_port) == (40001, 40002)


def test_resolve_test_ports_picks_fresh_ports_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TEST_CRDB_PORT", raising=False)
    monkeypatch.delenv("TEST_CRDB_HTTP_PORT", raising=False)

    sql_port, http_port = conftest._resolve_test_ports()

    assert sql_port != http_port
    assert 0 < sql_port < 65536
    assert 0 < http_port < 65536


# --- _ClusterHandle --------------------------------------------------------------------------


def test_fail_if_confirmed_dead_is_a_no_op_before_any_failure_was_diagnosed() -> None:
    handle = _make_handle(proc=_FakeProcess(None), log_path=None)

    handle.fail_if_confirmed_dead()  # must not raise


def test_diagnose_reraises_the_original_error_when_the_port_is_actually_still_reachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A single flaky connection attempt against a cluster that's actually fine shouldn't be
    mistaken for the whole cluster having died — the liveness re-check should see it's
    reachable and let the original error stand on its own, uncached."""
    handle = _make_handle(proc=_FakeProcess(None), log_path=None)
    monkeypatch.setattr(conftest, "_wait_for_port", lambda *a, **k: None)
    cause = _fake_error("connection reset")

    with pytest.raises(type(cause)):
        handle.diagnose(cause)

    handle.fail_if_confirmed_dead()  # still a no-op: nothing was cached


def test_diagnose_fails_with_one_clear_message_when_the_port_is_unreachable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    log_path = tmp_path / "cockroach.log"
    log_path.write_text("panic: pebble: could not open store\n")
    handle = _make_handle(proc=_FakeProcess(1), log_path=log_path, port=26399)
    monkeypatch.setattr(
        conftest,
        "_wait_for_port",
        lambda *a, **k: (_ for _ in ()).throw(TimeoutError("nope")),
    )
    cause = _fake_error("server closed the connection unexpectedly")

    with pytest.raises(pytest.fail.Exception) as exc_info:
        handle.diagnose(cause)

    message = str(exc_info.value)
    assert "localhost:26399" in message
    assert "harness failure, not an application failure" in message
    assert "exited with code 1" in message
    assert "pebble: could not open store" in message


def test_diagnose_caches_the_diagnostic_so_later_calls_never_re_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handle = _make_handle(proc=_FakeProcess(1), log_path=None)
    probe_calls = 0

    def _dead_once(*args: object, **kwargs: object) -> None:
        nonlocal probe_calls
        probe_calls += 1
        raise TimeoutError("nope")

    monkeypatch.setattr(conftest, "_wait_for_port", _dead_once)

    with pytest.raises(pytest.fail.Exception):
        handle.diagnose(_fake_error("boom 1"))
    assert probe_calls == 1

    # A second, unrelated failure in a later test must reuse the cached diagnostic — no
    # second liveness probe, and no dependence on whatever the new `cause` even is.
    with pytest.raises(pytest.fail.Exception):
        handle.diagnose(_fake_error("a completely different error"))
    assert probe_calls == 1

    # And `db_conn` fixture setup checks this before even attempting a connection.
    with pytest.raises(pytest.fail.Exception):
        handle.fail_if_confirmed_dead()
    assert probe_calls == 1


def test_build_diagnostic_reports_externally_supplied_when_there_is_no_process() -> None:
    handle = _make_handle(proc=None, log_path=None)

    message = handle._build_diagnostic(_fake_error("boom"))

    assert "TEST_DATABASE_URL" in message
    assert "no process to inspect" in message


def test_build_diagnostic_reports_still_running_when_the_process_never_exited() -> None:
    handle = _make_handle(proc=_FakeProcess(None), log_path=None)

    message = handle._build_diagnostic(_fake_error("boom"))

    assert "still running but the port stopped answering" in message
