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
from agent.memory_selection import best_procedural_fix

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


class ScriptExhaustedError(BaseException):
    """The agent loop called `converse()` more times than the test scripted.

    Deliberately a `BaseException` subclass, NOT `Exception`/`RuntimeError`: this signals a
    TEST-AUTHORING bug (the test under-scripted `FakeLLMClient`), not a production Bedrock
    failure, so it must never be silently swallowed by `agent/loop.py`'s `except Exception:`
    C1a guard (or any other broad handler, present or future) the way a genuine converse()
    failure legitimately is — it needs to surface as a loud pytest failure, not a `"failed"`
    `LoopOutcome`.
    """


class SimulatedCrashError(BaseException):
    """Raised by `FakeLLMClient.converse()` when `crash_after` is reached — simulates a
    Lambda dying mid-invocation (e.g. OOM-killed, timed out, deployment interrupt) so
    resumability tests can assert steps `0..k-1` are durable and step `k` is safely retried.

    Deliberately a `BaseException` subclass, NOT `Exception`/`RuntimeError` — the entire
    point is to model something no exception handler in real Python would ever observe (the
    process just vanishes). It must escape `agent/loop.py`'s `except Exception:` C1a guard
    around `converse()` (present or future) exactly like `SystemExit`/`KeyboardInterrupt`
    escapes a broad handler, rather than being treated as a catchable, checkpoint-and-recover
    Bedrock failure — that would defeat the entire purpose of this class, which is to prove
    resumability works when NOTHING catches the failure.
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
        self,
        script: list[ConverseResult] | None = None,
        *,
        crash_after: int | None = None,
        raise_on_embed: BaseException | None = None,
        raise_on_converse: BaseException | None = None,
    ) -> None:
        self.script = list(script or [])
        self.call_count = 0  # every attempt, success or crash
        self._next_script_index = 0  # advances only on a successful return
        self.converse_calls: list[dict[str, Any]] = []  # recorded call args, for assertions
        #: If set, the `(crash_after + 1)`-th `converse()` ATTEMPT raises
        #: `SimulatedCrashError` instead of returning — simulating an invocation dying
        #: mid-loop. Reset to `None` before a "resumed" call to disarm it.
        self.crash_after = crash_after
        #: If set, EVERY `embed()` call raises this exception instead of returning a vector
        #: — simulates a genuine, catchable Bedrock/Titan failure (as opposed to
        #: `crash_after`'s "the whole container died" simulation), for C1a robustness tests
        #: (SECURITY.md §8 robustness review: "a Bedrock exception raised
        #: mid-loop must end the run `failed`, not wedge it `running`").
        self.raise_on_embed = raise_on_embed
        #: If set, EVERY `converse()` call raises this exception instead of returning a
        #: scripted result — simulates a genuine, catchable Bedrock failure at the loop's
        #: single most likely production failure surface (a `ThrottlingException`, a
        #: connect/read timeout, `agent/bedrock_client.py`'s own `BedrockResponseError`).
        #: Before this field existed, NO test could express "converse() itself raises" —
        #: exactly the coverage gap that let the CRITICAL unguarded-converse() defect (a
        #: live-verified escaped exception, run left `status='running'`) go undetected.
        #: Unlike `crash_after`, this is a catchable exception a real `try/except` around
        #: `converse()` is expected to handle, not a simulated container death.
        self.raise_on_converse = raise_on_converse
        self._lock = threading.Lock()

    def embed(self, text: str) -> list[float]:
        if self.raise_on_embed is not None:
            raise self.raise_on_embed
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
            if self.raise_on_converse is not None:
                raise self.raise_on_converse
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


_DESCRIPTION_RE = re.compile(r"^\s*description:\s*(.+)$", re.MULTILINE)
_INCIDENT_REPORT_RE = re.compile(r"<incident_report>(.*?)</incident_report>", re.DOTALL)
_DEFAULT_SIMILARITY_THRESHOLD = 0.75


def _incident_report_from_messages(messages: list[dict[str, Any]]) -> str:
    """Pull the `<incident_report>` block back out of the kickoff user turn
    (`agent.messages.initial_messages`) — since SECURITY.md F3's remediation, this is the
    only place the incident's title/description/service live (never the system prompt).
    Falls back to the first user message's raw text if the tags aren't found, so
    `RuleBasedLLMClient` degrades rather than crashing on a differently-shaped message.
    """
    user_texts = [
        block["text"]
        for message in messages
        if message.get("role") == "user"
        for block in message.get("content", [])
        if block.get("text")
    ]
    for text in user_texts:
        match = _INCIDENT_REPORT_RE.search(text)
        if match:
            return match.group(1).strip()
    return user_texts[0] if user_texts else ""


def _description_from_incident_report(report: str) -> str:
    """Pull just the `description:` line back out of an `<incident_report>` block's text
    (falls back to the whole block if the line isn't found).
    """
    match = _DESCRIPTION_RE.search(report)
    return match.group(1).strip() if match else report


def _tool_names_called(messages: list[dict[str, Any]]) -> set[str]:
    """Every tool name the model has already called, per the assistant turns in `messages`."""
    return {
        block["toolUse"]["name"]
        for message in messages
        if message.get("role") == "assistant"
        for block in message.get("content", [])
        if "toolUse" in block
    }


def _tool_results_by_name(messages: list[dict[str, Any]]) -> dict[str, Any]:
    """Map tool name -> its most recent `toolResult` JSON payload in `messages`, by
    correlating `toolUseId`s (Converse `toolResult` blocks don't carry the tool name).
    """
    id_to_name: dict[str, str] = {
        block["toolUse"]["toolUseId"]: block["toolUse"]["name"]
        for message in messages
        if message.get("role") == "assistant"
        for block in message.get("content", [])
        if "toolUse" in block
    }
    results: dict[str, Any] = {}
    for message in messages:
        if message.get("role") != "user":
            continue
        for block in message.get("content", []):
            tool_result = block.get("toolResult")
            if not tool_result:
                continue
            name = id_to_name.get(tool_result["toolUseId"])
            content = tool_result.get("content") or []
            if name and content and "json" in content[0]:
                results[name] = content[0]["json"]
    return results


class RuleBasedLLMClient:
    """A small deterministic "autopilot" `LLMClient` — NOT a fixed script (see
    `FakeLLMClient` for that): a decision procedure that can sensibly triage ANY incident,
    not just one pre-scripted run. Used by `make demo-local`'s live local server so it keeps
    working if more incidents are fired interactively during a demo session, without live
    Bedrock cost or credentials.

    Reads its own prior turns back out of `messages` (the loop's checkpoint-rebuilt history
    — no external state) to decide what to do next: search memory for the incident's own
    description, cite the top match if it clears `similarity_threshold` (diagnosis grounded
    in the recalled match, remediation grounded in a genuine PROCEDURAL/resolution memory for
    that same source incident when one was recalled — see `agent.memory_selection`),
    otherwise honestly say "first time we've seen this", then hand off to a human.

    The top-similarity match (`top`) is often an EPISODIC memory — a record of what a prior
    incident *looked like* — not a record of what fixed it; `chaos/seed.py` seeds an episodic
    and a procedural sibling per historical incident, and a chaos-fired incident routinely
    comes back a near-exact symptom-text twin of its own seeded episodic anchor (similarity
    ~1.00). The diagnosis step legitimately quotes `top["content"]` either way (comparing
    symptom to symptom is exactly what a diagnosis should do), but the remediation step must
    never quote an episodic match as if it were a fix — see `converse()` below.
    """

    def __init__(
        self, *, similarity_threshold: float = _DEFAULT_SIMILARITY_THRESHOLD, top_k: int = 5
    ) -> None:
        self._similarity_threshold = similarity_threshold
        self._top_k = top_k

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
        called = _tool_names_called(messages)

        if "search_memory" not in called:
            report = _incident_report_from_messages(messages)
            query_text = _description_from_incident_report(report)
            search_input = {"query_text": query_text, "top_k": self._top_k}
            return tool_use_turn([("search_memory", search_input)])

        results = _tool_results_by_name(messages)
        matches = (results.get("search_memory") or {}).get("matches", [])
        top = matches[0] if matches else None
        above_threshold = bool(top) and top["similarity"] >= self._similarity_threshold

        if "propose_diagnosis" not in called:
            if above_threshold:
                text = (
                    f"Matches a prior incident (similarity {top['similarity']:.2f}): "
                    f"{top['content'][:200]}"
                )
                cited, confidence = [top["id"]], round(min(top["similarity"], 1.0), 2)
            else:
                text = "No precedent above threshold — first time we've seen this exact issue."
                cited, confidence = [], 0.3
            diagnosis_input = {"text": text, "cited_memory_ids": cited, "confidence": confidence}
            return tool_use_turn([("propose_diagnosis", diagnosis_input)])

        if above_threshold and "propose_remediation" not in called:
            fix = best_procedural_fix(matches, top)
            if fix is not None:
                # A genuine procedural/resolution memory for the same source incident was
                # recalled — ground the remediation in what actually fixed it, not the
                # symptom `top` may be (the defect this branch exists to prevent).
                text = f"Apply the same fix as before: {fix['content']}"
                cited_memory_ids = [fix["id"]]
            else:
                # Only episodic (symptom) precedent was recalled — no recorded fix to
                # reuse. Say so honestly rather than quoting the symptom back as if it
                # were a remediation.
                text = (
                    f"Recognized a similar prior incident (similarity {top['similarity']:.2f}) "
                    "but no recorded fix is on file for it — flagging for human review rather "
                    "than guessing a remediation."
                )
                cited_memory_ids = [top["id"]]
            remediation_input = {"text": text, "cited_memory_ids": cited_memory_ids}
            return tool_use_turn([("propose_remediation", remediation_input)])

        if "mark_state" not in called:
            reason = (
                "precedent found above threshold, ready for human confirm"
                if above_threshold
                else "no precedent found — needs human investigation from scratch"
            )
            mark_state_input = {"new_state": "awaiting_human", "reason": reason}
            return tool_use_turn([("mark_state", mark_state_input)])

        return end_turn("Triage complete.")


__all__ = [
    "EMBEDDING_DIM",
    "FakeLLMClient",
    "RuleBasedLLMClient",
    "ScriptExhaustedError",
    "SimulatedCrashError",
    "end_turn",
    "fake_embed",
    "tool_use_turn",
]
