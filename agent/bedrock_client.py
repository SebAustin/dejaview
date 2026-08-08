"""Real `LLMClient` backed by AWS Bedrock (`bedrock-runtime`).

Never imported by tests — every test uses `agent.fake_client.FakeLLMClient` instead, so the
suite never needs live AWS credentials or network access (PLAN.md §7 M2/M3, §8 "Bedrock is
always mocked in CI"). Exercised standalone by `scripts/smoke_bedrock.py`.
"""

from __future__ import annotations

import json
from typing import Any

import boto3
from botocore.config import Config as BotocoreConfig

from agent import config
from agent.llm_client import ConverseResult, ToolUseBlock
from memory.logging_config import get_logger
from memory.vector_store import EMBEDDING_DIM

logger = get_logger(__name__)

#: M8 (docs/COCKROACHDB_REVIEW.md robustness review): bound a single Bedrock call's
#: worst-case wall-clock time so it can never silently run past the run lease it executes
#: under. `agent/loop.py` renews the lease AFTER a Converse call returns (H2), so the call
#: itself — connect + read + botocore's own internal retries — must fit comfortably inside
#: one lease window. `_READ_TIMEOUT_BUFFER_SECONDS` reserves headroom for
#: `persist_step`/network jitter after the call returns but before the lease is renewed.
_CONNECT_TIMEOUT_SECONDS = 10
_READ_TIMEOUT_BUFFER_SECONDS = 15
_MIN_READ_TIMEOUT_SECONDS = 5
#: A single retried attempt on top of the first — enough to absorb a transient throttle/5xx
#: without risking blowing through the lease window on a lost cause (NFR-7 cost control also
#: favors fewer retries: each attempt is a full Sonnet-priced Converse call).
_MAX_ATTEMPTS = 2


class BedrockResponseError(RuntimeError):
    """Raised when a Bedrock response is missing an expected field or is shaped
    unexpectedly (M8) — a typed error `agent/loop.py`'s outer try/except (C1a) handles
    deliberately (checkpoints a `failed` step, releases the lease) instead of an unhandled
    `KeyError`/`IndexError` surfacing from deep inside response parsing.
    """


def _botocore_config(lease_seconds: int) -> BotocoreConfig:
    read_timeout = max(_MIN_READ_TIMEOUT_SECONDS, lease_seconds - _READ_TIMEOUT_BUFFER_SECONDS)
    return BotocoreConfig(
        connect_timeout=_CONNECT_TIMEOUT_SECONDS,
        read_timeout=read_timeout,
        retries={"max_attempts": _MAX_ATTEMPTS, "mode": "standard"},
    )


class BedrockLLMClient:
    """`LLMClient` implementation using `boto3`'s `bedrock-runtime` client.

    One boto3 client per instance, created lazily on first use and reused — mirrors the
    "one connection per warm container" discipline used for CockroachDB (PLAN.md §2.5),
    since Lambda containers are also reused across warm invocations.
    """

    def __init__(
        self,
        *,
        region: str | None = None,
        lease_seconds: int = config.LEASE_DURATION_SECONDS,
    ) -> None:
        self._region = region or config.AWS_REGION
        self._lease_seconds = lease_seconds
        self._client: Any | None = None

    @property
    def _runtime(self) -> Any:
        if self._client is None:
            self._client = boto3.client(
                "bedrock-runtime",
                region_name=self._region,
                config=_botocore_config(self._lease_seconds),
            )
        return self._client

    def embed(self, text: str) -> list[float]:
        """Call Titan Embed v2 (`amazon.titan-embed-text-v2:0`), 1024-dim normalized output.

        Body/response shape verified live per PLAN.md §11: request
        `{"inputText": ..., "dimensions": 1024, "normalize": true}`, response JSON has an
        `embedding` key holding the float list.

        Raises:
            BedrockResponseError: the response body is malformed, or the embedding isn't
                exactly `EMBEDDING_DIM` dimensions (M8 — asserted at the boundary rather
                than trusting the API contract silently forever).
        """
        body = json.dumps({"inputText": text, "dimensions": EMBEDDING_DIM, "normalize": True})
        response = self._runtime.invoke_model(
            modelId=config.BEDROCK_EMBED_MODEL_ID,
            body=body,
            contentType="application/json",
            accept="application/json",
        )
        try:
            payload = json.loads(response["body"].read())
            embedding = payload["embedding"]
        except (KeyError, ValueError, TypeError) as exc:
            raise BedrockResponseError(f"malformed Titan embed response: {exc}") from exc
        if not isinstance(embedding, list) or len(embedding) != EMBEDDING_DIM:
            actual = len(embedding) if isinstance(embedding, list) else type(embedding).__name__
            raise BedrockResponseError(
                f"Titan embed returned {actual} dims, expected {EMBEDDING_DIM}"
            )
        logger.info(
            "titan_embed_called",
            model_id=config.BEDROCK_EMBED_MODEL_ID,
            dim=len(embedding),
            input_token_count=payload.get("inputTextTokenCount"),
        )
        return embedding

    def converse(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system: str,
        max_tokens: int,
        temperature: float,
    ) -> ConverseResult:
        """One Bedrock Converse round-trip against `BEDROCK_MODEL_ID` (the `us.`
        inference-profile-prefixed Sonnet id — REQUIRED, see PLAN.md §11).

        Raises:
            BedrockResponseError: the response is missing `output.message.content`,
                `stopReason`, or a `toolUse` block's `toolUseId`/`name` (M8).
        """
        response = self._runtime.converse(
            modelId=config.BEDROCK_MODEL_ID,
            messages=messages,
            system=[{"text": system}],
            toolConfig={"tools": tools},
            inferenceConfig={"maxTokens": max_tokens, "temperature": temperature},
        )
        try:
            content = response["output"]["message"]["content"]
            stop_reason = response["stopReason"]
        except KeyError as exc:
            raise BedrockResponseError(f"malformed Converse response: missing {exc}") from exc

        usage = response.get("usage", {})
        try:
            tool_uses = [
                ToolUseBlock(
                    tool_use_id=block["toolUse"]["toolUseId"],
                    name=block["toolUse"]["name"],
                    input=block["toolUse"].get("input") or {},
                )
                for block in content
                if "toolUse" in block
            ]
        except KeyError as exc:
            raise BedrockResponseError(f"malformed toolUse block: missing {exc}") from exc

        text = "".join(block.get("text", "") for block in content if "text" in block)
        logger.info(
            "converse_called",
            model_id=config.BEDROCK_MODEL_ID,
            stop_reason=stop_reason,
            input_tokens=usage.get("inputTokens"),
            output_tokens=usage.get("outputTokens"),
        )
        return ConverseResult(
            stop_reason=stop_reason,
            content=content,
            tool_uses=tool_uses,
            text=text,
            input_tokens=usage.get("inputTokens", 0),
            output_tokens=usage.get("outputTokens", 0),
        )


__all__ = ["BedrockLLMClient", "BedrockResponseError"]
