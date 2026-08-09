"""Lambda entrypoint for `agent/sweeper.py`, invoked on a fixed EventBridge schedule
(`infra/template.yaml`'s `SweeperFunction`) — NOT async-invoked by anything else in this
codebase, unlike `agent/handler.py`.

Reads `AGENT_FUNCTION_NAME` the same way `api/app.py` does for its own agent invoker, and
async-invokes that function once per orphaned run found — the agent Lambda's own
`agent/handler.py` -> `agent/loop.py` then takes over via the ordinary lease-claim fence,
exactly as if this were any other resume/continuation call.
"""

from __future__ import annotations

import os
from typing import Any

from agent.lambda_invoke import make_lambda_continuation_invoker
from agent.sweeper import sweep_orphaned_runs
from memory.connection import get_connection
from memory.logging_config import get_logger

logger = get_logger(__name__)


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Entry point: `event` is the EventBridge schedule payload (unused — every sweep scans
    the full `agent_runs` table for orphans, it's not incident/run-scoped).

    Returns:
        A small JSON-serializable summary (ids reclaimed this sweep) — Lambda doesn't use
        this for a scheduled invocation, but it's useful for `sam local invoke` and logs.
    """
    function_name = os.environ["AGENT_FUNCTION_NAME"]
    invoke = make_lambda_continuation_invoker(function_name)

    # `get_connection()` returns the process-wide, per-warm-container connection (same
    # lifecycle as `agent/handler.py`) — never closed here; a dead connection is
    # transparently replaced on the next invocation (`memory/connection.py::ConnectionManager`).
    conn = get_connection()
    reclaimed = sweep_orphaned_runs(conn, invoke=invoke)

    logger.info("agent_sweeper_handler_done", reclaimed_count=len(reclaimed))
    return {"reclaimed_run_ids": [str(run_id) for run_id in reclaimed]}


__all__ = ["lambda_handler"]
