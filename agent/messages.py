"""Deterministic Converse message reconstruction from checkpoints (PLAN.md §4.3).

On cold start the loop reconstructs the exact Converse message list from `agent_run_steps`
— no in-memory state is authoritative. Because each step's `model_input` already contains
the full message history sent for that turn (Converse is stateless per-call), rebuilding
only needs the LAST checkpointed step: take its `model_input`, append its own assistant
turn (`model_output`), and append a `toolResult` turn if it called tools.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from agent.llm_client import ConverseResult
from memory.models import AgentRunStep

#: Kicks off a fresh run — the incident itself is already fully described in the system
#: prompt (`agent/prompts.py`), so this user turn only needs to start the loop.
INITIAL_USER_TEXT = (
    "A new incident has been assigned to you. Begin triage: search memory for precedent "
    "first, then propose a diagnosis and remediation grounded in what you find."
)


def initial_messages() -> list[dict[str, Any]]:
    """The message list for a brand-new run (`step_index == 0`, no checkpoints yet)."""
    return [{"role": "user", "content": [{"text": INITIAL_USER_TEXT}]}]


def serialize_converse_result(result: ConverseResult) -> dict[str, Any]:
    """The JSON shape persisted into `agent_run_steps.model_output`."""
    return {"content": result.content, "stop_reason": result.stop_reason}


def assistant_message(result: ConverseResult) -> dict[str, Any]:
    """The Converse-shaped assistant turn for a `ConverseResult`."""
    return {"role": "assistant", "content": result.content}


def as_list(value: Any) -> list[Any]:
    """Normalize a JSONB `tool_input`/`tool_result` cell to a list (None -> [], dict -> [dict])."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def tool_result_message(
    model_output_content: list[dict[str, Any]], tool_results: Sequence[dict[str, Any]]
) -> dict[str, Any]:
    """Build the `toolResult` user turn that must follow a `toolUse` assistant turn.

    Correlates `tool_results` (in call order) with the `toolUseId`s embedded in
    `model_output_content` — Converse requires every `toolUse` block to get a matching
    `toolResult` in the immediately following user turn.
    """
    tool_use_ids = [
        block["toolUse"]["toolUseId"] for block in model_output_content if "toolUse" in block
    ]
    content = [
        {
            "toolResult": {
                "toolUseId": tool_use_id,
                "content": [{"json": result}],
                "status": "success",
            }
        }
        for tool_use_id, result in zip(tool_use_ids, tool_results, strict=True)
    ]
    return {"role": "user", "content": content}


def rebuild_messages(steps: Sequence[AgentRunStep]) -> list[dict[str, Any]]:
    """Deterministically reconstruct the Converse message list to send next.

    Args:
        steps: This run's checkpointed steps, in `step_index` order (from
            `run_step_store.get_run_steps`).

    Returns:
        The message list to send on the NEXT `converse()` call — either the fresh-run
        kickoff turn, or the last step's own sent messages plus its assistant reply plus
        (if it called tools) the resulting `toolResult` turn.
    """
    if not steps:
        return initial_messages()
    last = steps[-1]
    messages = list(last.model_input.get("messages", []))
    content = last.model_output.get("content", [])
    messages.append({"role": "assistant", "content": content})
    if last.tool_result is not None:
        messages.append(tool_result_message(content, as_list(last.tool_result)))
    return messages


__all__ = [
    "INITIAL_USER_TEXT",
    "as_list",
    "assistant_message",
    "initial_messages",
    "rebuild_messages",
    "serialize_converse_result",
    "tool_result_message",
]
