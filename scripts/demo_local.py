#!/usr/bin/env python3
"""`make demo-local`: a fully local, mock-free-of-AWS-cost SC-1 demo.

Boots `api.local_server` against a real local CockroachDB (`DATABASE_URL`), seeds a
believable incident corpus (`chaos/seed.py`), fires the SC-1 demo incident through the real
ingest API (`chaos/demo_scenario.py` — API -> agent loop -> memory layer -> real CRDB), and
leaves the server running so a dashboard or `curl`/`chaos/cli.py` can keep exploring it live.

Uses the deterministic `agent.fake_client` clients by default: the ONE scripted demo
incident uses `FakeLLMClient` (precise, citation-checked); the running server's background
invoker (for any OTHER incident fired afterward, e.g. via `chaos/cli.py` against this same
server) uses `RuleBasedLLMClient`, a small autopilot that triages any incident sensibly —
neither touches the network. Swap in real Bedrock for BOTH by setting `AWS_LIVE=1` (needs
real AWS credentials with `bedrock:InvokeModel`; Claude specifically also needs Anthropic
model access — Titan embeddings work either way, PLAN.md §11/R3b).

Run: `make demo-local` (wraps `uv run python -m scripts.demo_local`). Requires `DATABASE_URL`
and `API_KEY` in the environment (see `.env.example`) and a running CockroachDB, already
migrated (`make migrate`).
"""

from __future__ import annotations

import os
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any

from agent.fake_client import RuleBasedLLMClient
from api.local_server import DEFAULT_HOST, DEFAULT_PORT, run_server
from chaos.demo_scenario import run_demo_scenario
from chaos.seed import DEFAULT_SEED, seed_database
from memory import connection as connection_module

_HEALTH_TIMEOUT_SECONDS = 10.0
_HEALTH_POLL_INTERVAL_SECONDS = 0.2


def _is_live() -> bool:
    return os.environ.get("AWS_LIVE") == "1"


def _server_llm_client_factory() -> Any:
    """What the running server's background `ThreadAgentInvoker` uses for any incident
    fired AFTER this script's one scripted demo call (e.g. via `chaos/cli.py`)."""
    if _is_live():
        from agent.bedrock_client import BedrockLLMClient

        return BedrockLLMClient()
    return RuleBasedLLMClient()


def _wait_for_health(base_url: str, server_thread: threading.Thread) -> None:
    """Poll `/health`, but only trust a response from the server we actually spawned.

    `run_server` runs on `server_thread` as a daemon thread; if `ThreadingHTTPServer.__init__`
    fails to bind (e.g. `OSError: [Errno 48] Address already in use` because a stale prior
    `demo-local` run, or any other process, still owns `port`), that exception kills
    `server_thread` almost immediately but — being a daemon thread — does NOT propagate to
    this (the main) thread or stop the script. Naively polling `/health` afterward would then
    happily hit whatever *foreign* process is already listening on that port and, if it
    answers with any 2xx, misreport "server is up" for a server that was never started here
    (same bug class as `tests/conftest.py`'s `_spawn_local_cluster`: "something answers on the
    port" != "our process is serving"). So every poll iteration also checks `server_thread`
    is still alive, and fails loudly the moment it isn't, instead of continuing to trust the
    port.
    """
    deadline = time.monotonic() + _HEALTH_TIMEOUT_SECONDS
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
            time.sleep(_HEALTH_POLL_INTERVAL_SECONDS)
    raise RuntimeError(f"local API server did not become healthy at {base_url} in time")


def main() -> int:
    # Force line-buffered stdout even when piped/redirected (not a TTY), so progress is
    # visible in real time instead of appearing all at once when the process exits/blocks.
    sys.stdout.reconfigure(line_buffering=True)

    dsn = os.environ.get("DATABASE_URL")
    api_key = os.environ.get("API_KEY")
    if not dsn or not api_key:
        print("error: DATABASE_URL and API_KEY must be set (see .env.example)", file=sys.stderr)
        return 2

    host = os.environ.get("API_LOCAL_HOST", DEFAULT_HOST)
    port = int(os.environ.get("API_LOCAL_PORT", str(DEFAULT_PORT)))
    base_url = f"http://{host}:{port}"
    embedding_source = "Titan (live, AWS_LIVE=1)" if _is_live() else "deterministic fake"

    print(f"[1/4] Seeding a believable incident corpus (embeddings: {embedding_source})...")
    seed_conn = connection_module.connect(dsn=dsn, autocommit=False)
    try:
        summaries = seed_database(seed_conn, seed=DEFAULT_SEED, live_embeddings=_is_live())
        anchor = next(s for s in summaries if s.is_anchor)
        print(f"      seeded {len(summaries)} historical incidents (anchor: {anchor.incident_id})")
    finally:
        seed_conn.close()

    print(f"[2/4] Starting the local API server at {base_url} ...")
    server_kwargs = {
        "dsn": dsn,
        "host": host,
        "port": port,
        "llm_client_factory": _server_llm_client_factory,
    }
    server_thread = threading.Thread(target=run_server, kwargs=server_kwargs, daemon=True)
    server_thread.start()
    _wait_for_health(base_url, server_thread)
    print("      server is up.")

    print("[3/4] Firing the SC-1 demo incident (checkout-api pool exhaustion, again)...")
    demo_conn = connection_module.connect(dsn=dsn, autocommit=False)
    try:
        result = run_demo_scenario(demo_conn, api_key=api_key, incident_a_id=anchor.incident_id)
    finally:
        demo_conn.close()

    print("[4/4] Demo scenario complete:")
    print(f"      incident B:                    {result.incident_b_id}")
    print(f"      cited precedent (incident A):  {result.incident_a_id}")
    print(f"      via recalled memory:           {result.top_match_id}")
    print(f"      similarity:                    {result.top_match_similarity:.4f}")
    print(f"      final incident state:          {result.final_incident_state}")
    print()
    print(f"API base URL:      {base_url}")
    print(f"Dashboard URL:     {base_url}/incidents/{result.incident_b_id}  (via the API; point")
    print("                   web/'s dev server at this base URL, e.g.")
    print(f"                   `VITE_API_BASE_URL={base_url} VITE_API_KEY=*** pnpm --dir web dev`)")
    print(f"Fire more chaos:   uv run python -m chaos.cli --base-url {base_url} --api-key ***")
    print()
    print("Server is running — press Ctrl+C to stop.")

    try:
        while True:
            time.sleep(1)
            if not server_thread.is_alive():
                print(
                    "error: local API server thread exited unexpectedly — see the traceback "
                    "above (printed by Python's default thread excepthook) for the cause.",
                    file=sys.stderr,
                )
                return 1
    except KeyboardInterrupt:
        print("\nStopping.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
