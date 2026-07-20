"""How the ingest handler kicks off the agent loop after creating an incident (PLAN.md §2.1:
"async-invoke agent; return id" — ingest must return fast, the agent runs out-of-band).

Three implementations behind one `AgentInvoker` protocol so the handler never knows which
runtime it's in:
  - `LambdaAgentInvoker` — real deploy: async `lambda:Invoke` (event), used by `api/app.py`.
  - `ThreadAgentInvoker` — local dev server: runs the loop in a background thread so
    `api/local_server.py` behaves like the deployed async-invoke shape without needing AWS.
  - `RecordingAgentInvoker` — tests: records `(run_id)` calls without running anything, so
    handler tests can assert "the agent WAS asked to run" without needing Bedrock/DB wiring
    for the loop itself (the loop has its own dedicated tests).
"""

from __future__ import annotations

import json
import threading
from typing import Any, Protocol
from uuid import UUID

from memory.logging_config import get_logger

logger = get_logger(__name__)


class AgentInvoker(Protocol):
    def invoke(self, run_id: UUID) -> None:
        """Kick off (or continue) the agent loop for `run_id`. Must not block the caller
        on the loop's completion — ingest needs to return fast."""
        ...


class RecordingAgentInvoker:
    """Test double: records every `invoke()` call, runs nothing."""

    def __init__(self) -> None:
        self.invoked_run_ids: list[UUID] = []

    def invoke(self, run_id: UUID) -> None:
        self.invoked_run_ids.append(run_id)


class ThreadAgentInvoker:
    """Local-dev invoker: runs `agent.loop.run_agent_loop` in a background thread.

    Opens its OWN connection per thread (never shares `conn` across threads — psycopg
    connections aren't thread-safe for concurrent use) and its own `LLMClient` instance.
    """

    def __init__(self, *, dsn: str, llm_client_factory: Any) -> None:
        self._dsn = dsn
        self._llm_client_factory = llm_client_factory

    def invoke(self, run_id: UUID) -> None:
        thread = threading.Thread(
            target=self._run, args=(run_id,), name=f"agent-run-{run_id}", daemon=True
        )
        thread.start()

    def _run(self, run_id: UUID) -> None:
        # Imported lazily to avoid a hard import-time dependency from api/ on agent/'s
        # transitive deps (boto3 etc.) for callers that only ever use RecordingAgentInvoker.
        from agent.loop import run_agent_loop
        from memory import connection as connection_module

        conn = connection_module.connect(dsn=self._dsn, autocommit=False)
        try:
            outcome = run_agent_loop(
                conn,
                run_id,
                llm_client=self._llm_client_factory(),
                holder=f"local-thread-{run_id}",
            )
            logger.info("local_agent_run_finished", run_id=str(run_id), status=outcome.status)
        except Exception:
            logger.exception("local_agent_run_failed", run_id=str(run_id))
        finally:
            conn.close()


class LambdaAgentInvoker:
    """Production invoker: async `lambda:Invoke` against the agent function (PLAN.md §2.3)."""

    def __init__(self, *, function_name: str) -> None:
        self._function_name = function_name
        self._client: Any | None = None

    @property
    def _lambda(self) -> Any:
        if self._client is None:
            import boto3

            self._client = boto3.client("lambda")
        return self._client

    def invoke(self, run_id: UUID) -> None:
        self._lambda.invoke(
            FunctionName=self._function_name,
            InvocationType="Event",
            Payload=json.dumps({"run_id": str(run_id)}).encode("utf-8"),
        )
        logger.info("agent_async_invoked", run_id=str(run_id))


__all__ = [
    "AgentInvoker",
    "LambdaAgentInvoker",
    "RecordingAgentInvoker",
    "ThreadAgentInvoker",
]
