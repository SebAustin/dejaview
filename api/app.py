"""Lambda entrypoint for the ingest + read + human-action API (PLAN.md §2.1 `api/`).

Deployed behind a Lambda Function URL (§2.4). One connection + one Bedrock client per warm
container, both created lazily (PLAN.md §2.5).
"""

from __future__ import annotations

import os
from typing import Any

from api.agent_invoker import AgentInvoker, LambdaAgentInvoker
from api.router import route
from memory.connection import get_connection

_agent_invoker: AgentInvoker | None = None
_llm_client: Any | None = None


def _get_agent_invoker() -> AgentInvoker:
    global _agent_invoker
    if _agent_invoker is None:
        function_name = os.environ["AGENT_FUNCTION_NAME"]
        _agent_invoker = LambdaAgentInvoker(function_name=function_name)
    return _agent_invoker


def _get_llm_client() -> Any:
    global _llm_client
    if _llm_client is None:
        from agent.bedrock_client import BedrockLLMClient

        _llm_client = BedrockLLMClient()
    return _llm_client


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Entry point for the Lambda Function URL."""
    conn = get_connection()
    return route(event, conn=conn, agent_invoker=_get_agent_invoker(), llm_client=_get_llm_client())


__all__ = ["lambda_handler"]
