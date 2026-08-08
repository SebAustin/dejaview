"""Unit tests for `agent.bedrock_client` (M8, docs/COCKROACHDB_REVIEW.md robustness review).

No live AWS credentials or network access: `BedrockLLMClient._client` is set directly to a
small stub exposing `invoke_model`/`converse`, bypassing `boto3.client(...)` entirely — the
module docstring's "never imported by tests" rule is about not driving it through a REAL
Bedrock call, not about leaving its response-parsing/timeout logic uncovered.
"""

from __future__ import annotations

import io
import json
from typing import Any

import pytest

from agent.bedrock_client import BedrockLLMClient, BedrockResponseError, _botocore_config
from memory.vector_store import EMBEDDING_DIM


class _StubBody:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._raw = json.dumps(payload).encode()

    def read(self) -> bytes:
        return self._raw


class _StubRuntime:
    def __init__(self, *, invoke_model_response=None, converse_response=None) -> None:
        self._invoke_model_response = invoke_model_response
        self._converse_response = converse_response

    def invoke_model(self, **_kwargs) -> dict[str, Any]:
        return self._invoke_model_response

    def converse(self, **_kwargs) -> dict[str, Any]:
        return self._converse_response


def _client_with_stub(stub: _StubRuntime) -> BedrockLLMClient:
    client = BedrockLLMClient()
    client._client = stub  # bypass boto3.client(...) entirely — no network/creds
    return client


def test_embed_returns_the_embedding_list_on_a_well_formed_response() -> None:
    payload = {"embedding": [0.1] * EMBEDDING_DIM, "inputTextTokenCount": 5}
    stub = _StubRuntime(invoke_model_response={"body": _StubBody(payload)})
    client = _client_with_stub(stub)

    embedding = client.embed("some incident text")

    assert embedding == [0.1] * EMBEDDING_DIM


def test_embed_raises_typed_error_on_missing_embedding_key() -> None:
    stub = _StubRuntime(invoke_model_response={"body": _StubBody({"not_embedding": []})})
    client = _client_with_stub(stub)

    with pytest.raises(BedrockResponseError, match="malformed Titan embed response"):
        client.embed("some incident text")


def test_embed_raises_typed_error_on_wrong_dimensionality() -> None:
    """M8: assert the embedding dimension at the boundary rather than trusting the API
    contract silently forever — a dimension mismatch would otherwise surface much later as
    a confusing VECTOR(1024) cast failure deep in `memory/vector_store.py`.
    """
    stub = _StubRuntime(invoke_model_response={"body": _StubBody({"embedding": [0.1, 0.2]})})
    client = _client_with_stub(stub)

    with pytest.raises(BedrockResponseError, match="expected 1024"):
        client.embed("some incident text")


def test_converse_returns_tool_uses_and_text_on_a_well_formed_response() -> None:
    response = {
        "output": {
            "message": {
                "content": [
                    {"text": "thinking..."},
                    {"toolUse": {"toolUseId": "t1", "name": "search_memory", "input": {}}},
                ]
            }
        },
        "stopReason": "tool_use",
        "usage": {"inputTokens": 10, "outputTokens": 5},
    }
    stub = _StubRuntime(converse_response=response)
    client = _client_with_stub(stub)

    result = client.converse(messages=[], tools=[], system="sys", max_tokens=100, temperature=0)

    assert result.stop_reason == "tool_use"
    assert result.text == "thinking..."
    assert len(result.tool_uses) == 1
    assert result.tool_uses[0].name == "search_memory"
    assert result.input_tokens == 10


def test_converse_raises_typed_error_on_missing_stop_reason() -> None:
    response = {"output": {"message": {"content": []}}}  # missing stopReason
    stub = _StubRuntime(converse_response=response)
    client = _client_with_stub(stub)

    with pytest.raises(BedrockResponseError, match="malformed Converse response"):
        client.converse(messages=[], tools=[], system="sys", max_tokens=100, temperature=0)


def test_converse_raises_typed_error_on_malformed_tool_use_block() -> None:
    response = {
        "output": {"message": {"content": [{"toolUse": {"name": "search_memory"}}]}},  # no id
        "stopReason": "tool_use",
    }
    stub = _StubRuntime(converse_response=response)
    client = _client_with_stub(stub)

    with pytest.raises(BedrockResponseError, match="malformed toolUse block"):
        client.converse(messages=[], tools=[], system="sys", max_tokens=100, temperature=0)


@pytest.mark.parametrize(
    ("lease_seconds", "expected_read_timeout"),
    [
        (90, 75),  # 90 - 15 buffer
        (10, 5),  # clamped up to the floor (10 - 15 would go negative)
        (30, 15),
    ],
)
def test_botocore_config_sizes_read_timeout_against_lease_seconds(
    lease_seconds: int, expected_read_timeout: int
) -> None:
    """M8: the read timeout must stay comfortably inside the lease window (H2's post-Converse
    renewal assumes the call itself can't silently run for longer than that).
    """
    cfg = _botocore_config(lease_seconds)

    assert cfg.read_timeout == expected_read_timeout
    assert cfg.connect_timeout == 10


def test_lazy_client_creation_uses_the_sized_botocore_config(monkeypatch) -> None:
    """The real (non-stubbed) `_runtime` property must pass a `Config` sized off
    `lease_seconds`, not boto3's unbounded defaults — covers the lazy-init path itself.
    """
    captured: dict[str, Any] = {}

    def _fake_boto3_client(service_name: str, *, region_name: str, config: Any) -> object:
        captured["service_name"] = service_name
        captured["region_name"] = region_name
        captured["config"] = config
        return _StubRuntime()

    monkeypatch.setattr("agent.bedrock_client.boto3.client", _fake_boto3_client)
    client = BedrockLLMClient(region="us-east-1", lease_seconds=90)

    assert client._runtime is not None
    assert captured["service_name"] == "bedrock-runtime"
    assert captured["region_name"] == "us-east-1"
    assert captured["config"].read_timeout == 75


def test_stub_body_read_helper_round_trips_json() -> None:
    # Trivial sanity check on the test's own fixture, not the production code — keeps the
    # StubBody helper honest for the other tests in this module.
    body = _StubBody({"embedding": [1.0]})
    assert io.BytesIO(body.read()).read() == json.dumps({"embedding": [1.0]}).encode()
