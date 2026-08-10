"""Lambda entrypoint for the agent loop (PLAN.md §2.1 `agent/`).

Async-invoked by the ingest API with `{"run_id": "<uuid>"}` and by itself (self-re-invoke)
to continue past a checkpoint (FR-7). Not exercised by the test suite — the loop's actual
logic lives in `agent/loop.py` and is tested there against `FakeLLMClient`; this module is
the thin AWS-facing wrapper, verified via `scripts/smoke_bedrock.py` and live `sam local`.

`run_agent_loop` itself now guarantees a run is never left `running` after a step-level
failure (its own internal try/except around every Bedrock/DB call). This handler's own
`try/except` covers what's OUTSIDE that boundary: `get_connection()` failing before any
lease was ever claimed (nothing to release — safe either way), and `invoke_continuation`
itself raising (a self-invoke `lambda:Invoke` throttle) AFTER `run_agent_loop` already
released the lease. It logs with `run_id` and re-raises rather than swallowing, so Lambda's
own async-invoke failure path (H4: `MaximumRetryAttempts: 1`, DLQ, alarm — see
`infra/template.yaml`'s `AgentFunction.EventInvokeConfig` for why one retry, not zero, is now
the right call) still fires for forensics.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from agent.bedrock_client import BedrockLLMClient
from agent.lambda_invoke import make_lambda_continuation_invoker
from agent.loop import run_agent_loop
from memory.connection import get_connection
from memory.logging_config import get_logger

logger = get_logger(__name__)

_llm_client: BedrockLLMClient | None = None


def _get_llm_client() -> BedrockLLMClient:
    global _llm_client
    if _llm_client is None:
        _llm_client = BedrockLLMClient()
    return _llm_client


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Entry point: `event = {"run_id": "<uuid>"}`.

    Args:
        event: The async-invoke payload; must contain `run_id`.
        context: The Lambda context object (used for `function_name` and remaining-time
            budget); a plain object with those attributes works for local invocation too.

    Returns:
        A small JSON-serializable summary of the loop outcome (Lambda doesn't use the
        return value of an async/event invocation, but it's useful for `sam local invoke`).
    """
    run_id = uuid.UUID(str(event["run_id"]))
    holder = getattr(context, "aws_request_id", None) or f"local-{uuid.uuid4().hex[:8]}"
    function_name = getattr(context, "function_name", None)

    remaining_ms = getattr(context, "get_remaining_time_in_millis", lambda: None)()
    deadline = time.monotonic() + remaining_ms / 1000 if remaining_ms is not None else None

    invoke_continuation = make_lambda_continuation_invoker(function_name) if function_name else None

    try:
        conn = get_connection()
        outcome = run_agent_loop(
            conn,
            run_id,
            llm_client=_get_llm_client(),
            holder=holder,
            deadline=deadline,
            invoke_continuation=invoke_continuation,
        )
    except Exception:
        logger.exception("agent_handler_unhandled_error", run_id=str(run_id))
        raise

    logger.info("agent_handler_done", run_id=str(run_id), status=outcome.status)
    return {
        "run_id": str(run_id),
        "status": outcome.status,
        "final_incident_state": outcome.final_incident_state,
    }


__all__ = ["lambda_handler"]
