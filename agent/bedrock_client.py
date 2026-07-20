"""Real `LLMClient` backed by AWS Bedrock (`bedrock-runtime`).

Never imported by tests — every test uses `agent.fake_client.FakeLLMClient` instead, so the
suite never needs live AWS credentials or network access (PLAN.md §7 M2/M3, §8 "Bedrock is
always mocked in CI"). Exercised standalone by `scripts/smoke_bedrock.py`.
"""

from __future__ import annotations

import json
from typing import Any

import boto3

from agent import config
from agent.llm_client import ConverseResult, ToolUseBlock
from memory.logging_config import get_logger

logger = get_logger(__name__)


class BedrockLLMClient:
    """`LLMClient` implementation using `boto3`'s `bedrock-runtime` client.

    One boto3 client per instance, created lazily on first use and reused — mirrors the
    "one connection per warm container" discipline used for CockroachDB (PLAN.md §2.5),
    since Lambda containers are also reused across warm invocations.
    """

    def __init__(self, *, region: str | None = None) -> None:
        self._region = region or config.AWS_REGION
        self._client: Any | None = None

    @property
    def _runtime(self) -> Any:
        if self._client is None:
            self._client = boto3.client("bedrock-runtime", region_name=self._region)
        return self._client

    def embed(self, text: str) -> list[float]:
        """Call Titan Embed v2 (`amazon.titan-embed-text-v2:0`), 1024-dim normalized output.

        Body/response shape verified live per PLAN.md §11: request
        `{"inputText": ..., "dimensions": 1024, "normalize": true}`, response JSON has an
        `embedding` key holding the float list.
        """
        body = json.dumps({"inputText": text, "dimensions": 1024, "normalize": True})
        response = self._runtime.invoke_model(
            modelId=config.BEDROCK_EMBED_MODEL_ID,
            body=body,
            contentType="application/json",
            accept="application/json",
        )
        payload = json.loads(response["body"].read())
        embedding = payload["embedding"]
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
        """
        response = self._runtime.converse(
            modelId=config.BEDROCK_MODEL_ID,
            messages=messages,
            system=[{"text": system}],
            toolConfig={"tools": tools},
            inferenceConfig={"maxTokens": max_tokens, "temperature": temperature},
        )
        content = response["output"]["message"]["content"]
        stop_reason = response["stopReason"]
        usage = response.get("usage", {})
        tool_uses = [
            ToolUseBlock(
                tool_use_id=block["toolUse"]["toolUseId"],
                name=block["toolUse"]["name"],
                input=block["toolUse"]["input"],
            )
            for block in content
            if "toolUse" in block
        ]
        text = "".join(block["text"] for block in content if "text" in block)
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
