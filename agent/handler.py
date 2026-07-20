"""Lambda entrypoint for the agent loop (PLAN.md §2.1 `agent/`).

Async-invoked by the ingest API with `{"run_id": "<uuid>"}` and by itself (self-re-invoke)
to continue past a checkpoint (FR-7). Not exercised by the test suite — the loop's actual
logic lives in `agent/loop.py` and is tested there against `FakeLLMClient`; this module is
the thin AWS-facing wrapper, verified via `scripts/smoke_bedrock.py` and live `sam local`.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

import boto3

from agent.bedrock_client import BedrockLLMClient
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


def _make_continuation_invoker(function_name: str) -> Any:
    lambda_client = boto3.client("lambda")

    def _invoke(run_id: uuid.UUID) -> None:
        lambda_client.invoke(
            FunctionName=function_name,
            InvocationType="Event",  # async, at-least-once — the run lease guards replay
            Payload=json.dumps({"run_id": str(run_id)}).encode("utf-8"),
        )
        logger.info("agent_self_invoke_continuation", run_id=str(run_id))

    return _invoke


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

    invoke_continuation = _make_continuation_invoker(function_name) if function_name else None

    conn = get_connection()
    outcome = run_agent_loop(
        conn,
        run_id,
        llm_client=_get_llm_client(),
        holder=holder,
        deadline=deadline,
        invoke_continuation=invoke_continuation,
    )
    logger.info("agent_handler_done", run_id=str(run_id), status=outcome.status)
    return {
        "run_id": str(run_id),
        "status": outcome.status,
        "final_incident_state": outcome.final_incident_state,
    }


__all__ = ["lambda_handler"]
