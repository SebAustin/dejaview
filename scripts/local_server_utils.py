"""Shared local-dev-server startup helper for `scripts/demo_local.py` and
`scripts/demo_video` — split out so this correctness-critical logic exists in exactly one
place instead of being copy-pasted across every script that boots `api.local_server`.
"""

from __future__ import annotations

import threading
import time
import urllib.error
import urllib.request

DEFAULT_HEALTH_TIMEOUT_SECONDS = 10.0
DEFAULT_HEALTH_POLL_INTERVAL_SECONDS = 0.2


def wait_for_health(
    base_url: str,
    server_thread: threading.Thread,
    *,
    timeout_seconds: float = DEFAULT_HEALTH_TIMEOUT_SECONDS,
    poll_interval_seconds: float = DEFAULT_HEALTH_POLL_INTERVAL_SECONDS,
) -> None:
    """Poll `/health`, but only trust a response from the server we actually spawned.

    `api.local_server.run_server` runs on `server_thread` as a daemon thread; if
    `ThreadingHTTPServer.__init__` fails to bind (e.g. `OSError: [Errno 48] Address already
    in use` because a stale prior run — or any other process — still owns the port), that
    exception kills `server_thread` almost immediately but — being a daemon thread — does
    NOT propagate to the caller's thread or stop the script. Naively polling `/health`
    afterward would then happily hit whatever *foreign* process is already listening on that
    port and, if it answers with any 2xx, misreport "server is up" for a server that was
    never started here. So every poll iteration also checks `server_thread` is still alive,
    and fails loudly the moment it isn't, instead of continuing to trust the port.

    Raises:
        RuntimeError: `server_thread` died before becoming healthy, or the health check
            never succeeded within `timeout_seconds`.
    """
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if not server_thread.is_alive():
            raise RuntimeError(
                f"local API server thread exited before becoming healthy at {base_url} — "
                f"likely a port collision (something else is already bound to that port) or a "
                f"startup error in api.local_server.run_server. Check the traceback printed "
                f"above by Python's default thread excepthook, free the port (or set "
                f"API_LOCAL_PORT to an unused one), and retry."
            )
        try:
            with urllib.request.urlopen(f"{base_url}/health", timeout=1):
                return
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            time.sleep(poll_interval_seconds)
    raise RuntimeError(f"local API server did not become healthy at {base_url} in time")


__all__ = [
    "DEFAULT_HEALTH_POLL_INTERVAL_SECONDS",
    "DEFAULT_HEALTH_TIMEOUT_SECONDS",
    "wait_for_health",
]
