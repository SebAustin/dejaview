"""Unit tests for `agent.lambda_invoke.make_lambda_continuation_invoker` (mocked `boto3`,
no live AWS) — the helper shared by `agent/handler.py`'s self-invoke continuation and
`agent/sweeper_handler.py`'s orphaned-run reclaim.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest

from agent.lambda_invoke import make_lambda_continuation_invoker


class _FakeLambdaClient:
    def __init__(self) -> None:
        self.invocations: list[dict[str, Any]] = []

    def invoke(self, **kwargs: Any) -> dict[str, Any]:
        self.invocations.append(kwargs)
        return {"StatusCode": 202}


def test_invoker_calls_the_named_function_async_with_the_run_id_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_client = _FakeLambdaClient()
    monkeypatch.setattr("boto3.client", lambda service_name: fake_client)

    invoke = make_lambda_continuation_invoker("dejaview-agent")
    run_id = uuid4()
    invoke(run_id)

    assert len(fake_client.invocations) == 1
    call = fake_client.invocations[0]
    assert call["FunctionName"] == "dejaview-agent"
    assert call["InvocationType"] == "Event"  # fire-and-forget — never blocks the caller
    payload = json.loads(call["Payload"].decode("utf-8"))
    assert payload == {"run_id": str(run_id)}


def test_invoker_targets_whatever_function_name_it_was_built_with(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`agent/sweeper_handler.py` targets `AGENT_FUNCTION_NAME` (a DIFFERENT function than
    itself) — proves the helper is generic, not hardcoded to "self-invoke"."""
    fake_client = _FakeLambdaClient()
    monkeypatch.setattr("boto3.client", lambda service_name: fake_client)

    invoke = make_lambda_continuation_invoker("dejaview-sweeper-target-is-not-itself")
    invoke(uuid4())

    assert fake_client.invocations[0]["FunctionName"] == "dejaview-sweeper-target-is-not-itself"
