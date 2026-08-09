"""Shared "invoke another Lambda async, fire-and-forget" helper.

Split out of `agent/handler.py` so `agent/sweeper_handler.py` (the orphaned-run sweeper,
`agent/sweeper.py`) can build the exact same kind of continuation callback `agent/loop.py`
already uses for its own `invoke_continuation` hand-off (H2), without duplicating the
`boto3` client wiring.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import boto3

from memory.logging_config import get_logger

logger = get_logger(__name__)


def make_lambda_continuation_invoker(function_name: str) -> Any:
    """Build a `Callable[[UUID], None]` that async-invokes `function_name` with
    `{"run_id": str(run_id)}` — the payload shape both `agent/handler.py` and
    `agent/sweeper_handler.py` expect.

    `InvocationType="Event"` is fire-and-forget/at-least-once; the run lease
    (`memory/run_store.py::claim_lease`) is what makes a duplicate delivery safe, not this
    call itself.
    """
    lambda_client = boto3.client("lambda")

    def _invoke(run_id: uuid.UUID) -> None:
        lambda_client.invoke(
            FunctionName=function_name,
            InvocationType="Event",
            Payload=json.dumps({"run_id": str(run_id)}).encode("utf-8"),
        )
        logger.info("lambda_continuation_invoked", run_id=str(run_id), function_name=function_name)

    return _invoke


__all__ = ["make_lambda_continuation_invoker"]
