"""The LLM client contract every caller (agent loop, `search_memory` tool, API resolve
handler) depends on — never `boto3` directly (PLAN.md §2.1: only `memory/` touches SQL; by
the same discipline, only this module's implementations touch Bedrock).

Two implementations exist: `agent.bedrock_client.BedrockLLMClient` (real) and
`agent.fake_client.FakeLLMClient` (deterministic, used by every test — PLAN.md §7 M2/M3:
"mocked Bedrock (recorded Converse responses)").
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class ToolUseBlock:
    """One `toolUse` content block from a Converse response."""

    tool_use_id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ConverseResult:
    """A normalized view of a Bedrock Converse response.

    `content` retains the raw Converse content-block list (needed verbatim to build the
    next turn's assistant message and for `agent_run_steps.model_output`); `tool_uses` and
    `text` are convenience extractions so callers rarely need to walk `content` themselves.
    """

    stop_reason: str  # "tool_use" | "end_turn" | "max_tokens" | ...
    content: list[dict[str, Any]]
    tool_uses: list[ToolUseBlock] = field(default_factory=list)
    text: str = ""
    input_tokens: int = 0
    output_tokens: int = 0


class LLMClient(Protocol):
    """Everything the agent loop and tools need from an LLM provider."""

    def embed(self, text: str) -> list[float]:
        """Return a 1024-dim embedding for `text` (Titan Embed v2 shape, normalized)."""
        ...

    def converse(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system: str,
        max_tokens: int,
        temperature: float,
    ) -> ConverseResult:
        """One Bedrock Converse round-trip (PLAN.md §4.2's `bedrock.converse(...)` call)."""
        ...
