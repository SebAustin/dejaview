"""Deterministic fakes for `agent.llm_client.LLMClient` (PLAN.md §7 M2/M3, §8).

`FakeLLMClient.embed` is a deterministic bag-of-words hash embedding: the same input text
always produces the same vector, and texts sharing more words produce a higher cosine
similarity — close enough to real semantic embeddings to make recall tests meaningful
without a live Titan call. `FakeLLMClient.converse` plays back a pre-scripted sequence of
`ConverseResult`s supplied by the test ("recorded Converse responses"), one per call, so
agent-loop tests are fully deterministic and never touch the network.
"""

from __future__ import annotations

import hashlib
import random
import re
import threading
from typing import Any
from uuid import uuid4

from agent.llm_client import ConverseResult, ToolUseBlock

EMBEDDING_DIM = 1024
_WORD_RE = re.compile(r"[a-z0-9]+")


def _word_vector(word: str) -> list[float]:
    """A deterministic pseudo-random unit vector for one lowercase word."""
    seed = int(hashlib.sha256(word.encode()).hexdigest(), 16) % (2**32)
    rng = random.Random(seed)
    raw = [rng.random() - 0.5 for _ in range(EMBEDDING_DIM)]
    norm = sum(x * x for x in raw) ** 0.5
    return [x / norm for x in raw]


def fake_embed(text: str) -> list[float]:
    """Deterministic bag-of-words embedding: average of per-word unit vectors, renormalized.

    The same `text` always yields the same vector. Two texts sharing more words yield a
    higher cosine similarity, giving recall tests a meaningful, reproducible signal without
    any live Titan call.
    """
    words = _WORD_RE.findall(text.lower())
    if not words:
        words = ["__empty__"]
    vectors = [_word_vector(w) for w in words]
    summed = [sum(component) for component in zip(*vectors, strict=True)]
    norm = sum(x * x for x in summed) ** 0.5
    if norm == 0:  # pragma: no cover — would need exact vector cancellation
        return vectors[0]
    return [x / norm for x in summed]


def tool_use_turn(
    calls: list[tuple[str, dict[str, Any]]],
    *,
    input_tokens: int = 100,
    output_tokens: int = 50,
) -> ConverseResult:
    """Build a scripted `ConverseResult` for a turn where the model calls one or more tools.

    Args:
        calls: `(tool_name, tool_input)` pairs — one entry per simultaneous tool call in
            this turn (PLAN.md §4.1 assumes one per turn in the common case; multiple are
            supported since Converse itself allows parallel tool use).
    """
    content: list[dict[str, Any]] = []
    tool_uses: list[ToolUseBlock] = []
    for name, tool_input in calls:
        tool_use_id = f"tooluse_{uuid4().hex[:12]}"
        content.append({"toolUse": {"toolUseId": tool_use_id, "name": name, "input": tool_input}})
        tool_uses.append(ToolUseBlock(tool_use_id=tool_use_id, name=name, input=tool_input))
    return ConverseResult(
        stop_reason="tool_use",
        content=content,
        tool_uses=tool_uses,
        text="",
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


def end_turn(text: str, *, input_tokens: int = 100, output_tokens: int = 50) -> ConverseResult:
    """Build a scripted `ConverseResult` for a plain `end_turn` (no tool call)."""
    return ConverseResult(
        stop_reason="end_turn",
        content=[{"text": text}],
        tool_uses=[],
        text=text,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


class ScriptExhaustedError(RuntimeError):
    """The agent loop called `converse()` more times than the test scripted."""


class SimulatedCrashError(RuntimeError):
    """Raised by `FakeLLMClient.converse()` when `crash_after` is reached — simulates a
    Lambda dying mid-invocation (e.g. OOM-killed, timed out, deployment interrupt) so
    resumability tests can assert steps `0..k-1` are durable and step `k` is safely retried.
    """


class FakeLLMClient:
    """A scripted, deterministic `LLMClient` for tests — never touches the network.

    `call_count` counts every `converse()` INVOCATION ATTEMPT (successful or crashed) —
    the evidence resumability/concurrency tests rely on: "no repeated model calls for steps
    already checkpointed" (SC-6), "no duplicate Bedrock calls" under concurrent
    double-delivery of the same `run_id`. A crashed attempt does NOT consume a script entry
    (nothing was checkpointed for it, so resuming correctly re-asks the same question).
    """

    def __init__(
        self, script: list[ConverseResult] | None = None, *, crash_after: int | None = None
    ) -> None:
        self.script = list(script or [])
        self.call_count = 0  # every attempt, success or crash
        self._next_script_index = 0  # advances only on a successful return
        self.converse_calls: list[dict[str, Any]] = []  # recorded call args, for assertions
        #: If set, the `(crash_after + 1)`-th `converse()` ATTEMPT raises
        #: `SimulatedCrashError` instead of returning — simulating an invocation dying
        #: mid-loop. Reset to `None` before a "resumed" call to disarm it.
        self.crash_after = crash_after
        self._lock = threading.Lock()

    def embed(self, text: str) -> list[float]:
        return fake_embed(text)

    def converse(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system: str,
        max_tokens: int,
        temperature: float,
    ) -> ConverseResult:
        with self._lock:
            attempt = self.call_count
            self.call_count += 1
            if self.crash_after is not None and attempt == self.crash_after:
                raise SimulatedCrashError(f"simulated crash on converse() attempt #{attempt + 1}")
            index = self._next_script_index
            if index >= len(self.script):
                raise ScriptExhaustedError(
                    f"FakeLLMClient.converse called {index + 1} time(s) but only "
                    f"{len(self.script)} scripted response(s) were provided"
                )
            self._next_script_index += 1
            self.converse_calls.append(
                {"messages": messages, "system": system, "message_count": len(messages)}
            )
            return self.script[index]


__all__ = [
    "EMBEDDING_DIM",
    "FakeLLMClient",
    "ScriptExhaustedError",
    "SimulatedCrashError",
    "end_turn",
    "fake_embed",
    "tool_use_turn",
]
