"""Unit tests for `api.agent_invoker.LambdaAgentInvoker` (mocked `boto3`, no live AWS)."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest

from api.agent_invoker import LambdaAgentInvoker, RecordingAgentInvoker


class _FakeLambdaClient:
    def __init__(self) -> None:
        self.invocations: list[dict[str, Any]] = []

    def invoke(self, **kwargs: Any) -> dict[str, Any]:
        self.invocations.append(kwargs)
        return {"StatusCode": 202}


def test_lambda_agent_invoker_invokes_async_with_the_run_id_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_client = _FakeLambdaClient()
    monkeypatch.setattr("boto3.client", lambda service_name: fake_client)

    invoker = LambdaAgentInvoker(function_name="dejaview-agent")
    run_id = uuid4()
    invoker.invoke(run_id)

    assert len(fake_client.invocations) == 1
    call = fake_client.invocations[0]
    assert call["FunctionName"] == "dejaview-agent"
    assert call["InvocationType"] == "Event"  # async — never blocks the ingest handler
    payload = json.loads(call["Payload"].decode("utf-8"))
    assert payload == {"run_id": str(run_id)}


def test_lambda_agent_invoker_reuses_the_same_boto3_client_across_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[_FakeLambdaClient] = []

    def _factory(service_name: str) -> _FakeLambdaClient:
        client = _FakeLambdaClient()
        created.append(client)
        return client

    monkeypatch.setattr("boto3.client", _factory)

    invoker = LambdaAgentInvoker(function_name="dejaview-agent")
    invoker.invoke(uuid4())
    invoker.invoke(uuid4())

    assert len(created) == 1  # lazy, reused — not one boto3 client per invocation


def test_recording_agent_invoker_records_without_running_anything() -> None:
    invoker = RecordingAgentInvoker()
    run_id = uuid4()

    invoker.invoke(run_id)

    assert invoker.invoked_run_ids == [run_id]
