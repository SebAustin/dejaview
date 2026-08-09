"""Memory-vs-no-memory baseline comparison harness (PLAN.md §12).

PLAN.md §12 designed this comparison ("the SAME agent loop, SAME model, SAME prompt and
tools — except `search_memory` is disabled") but never automated it. This module runs one
incident through `agent.loop.run_agent_loop` twice against the SAME seeded CockroachDB:

  - **memory arm** (`MemoryAutopilotLLMClient`): calls `search_memory` first, then grounds
    its diagnosis/remediation in whatever the real vector recall returns — a general-purpose
    autopilot (not a fixed script for one incident), so it generalizes to any incident the
    harness is pointed at, same discipline as `agent.fake_client.RuleBasedLLMClient`.
  - **no-memory arm** (`NoMemoryLLMClient`): `search_memory` is genuinely WITHHELD from this
    arm's `toolConfig` (`agent.loop.run_agent_loop`'s `tool_names`, see below) — every
    decision comes from the incident report text alone, carried in the same Converse
    message shape the treatment arm uses.

**The control is enforced by real tool withholding, not just client behavior.** Earlier
versions of this harness relied on `NoMemoryLLMClient` simply choosing never to emit a
`search_memory` tool-use block, while `agent/loop.py` still passed the FULL
`agent.tools.TOOL_SPECS` (including `search_memory`'s schema) into `llm_client.converse()`.
That was a sound control only because the deterministic fake clients don't introspect
`tools` — it would NOT have been sound against a real Bedrock model, which could call
`search_memory` regardless of the fake's own restraint. `agent/loop.py::run_agent_loop` now
accepts a `tool_names` parameter that genuinely narrows the `toolConfig` handed to
`converse()`; this module's no-memory arm passes `NO_MEMORY_TOOL_NAMES` (every tool except
`search_memory`), so the schema itself is absent from what the model is offered. As defense
in depth, `agent.tools.execute_tool` also refuses a withheld tool the model calls anyway
(`ToolWithheldError` -> an error tool result, never a crash) — exercised directly by
`tests/integration/test_agent_loop_robustness.py`'s withholding test, which scripts a client
that tries to call `search_memory` despite it being withheld and asserts it gets an error
result with no vector recall performed.

Neither arm mocks the memory layer itself: both drive the exact same real `run_agent_loop`,
real `persist_step`, real CockroachDB vector recall as `chaos/demo_scenario.py`'s SC-1 path
— only the tools offered and the model's tool-calling policy differ between arms.

**Honest precondition: run against a migrated database.** Same assumption
`chaos/demo_scenario.py` already makes ("assumes `chaos.seed.seed_database` has already
run"). `MemoryAutopilotLLMClient` grounds its remediation on the top-similarity match's own
`source_incident_id`-linked procedural sibling WITHIN the `search_memory` result window
(`_best_procedural_fix`, honestly using only what the tool already returned — see below).
`chaos.seed.seed_database` is idempotent by default (`reset_existing=True`, see its own
docstring): repeated `make baseline` runs against the SAME already-seeded database replace
the corpus 1:1 rather than accumulating duplicate near-identical anchor incidents, so the
top-`k` recall window degrading the memory arm's remediation to quoting the symptom instead
of the historical fix (observed while building this harness, before that fix) no longer
happens on repeat runs — `tests/e2e/test_baseline_comparison.py` includes a test that runs
the full comparison twice against the same database and asserts the memory arm still cites
the correct historical fix both times.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg

from agent.config import SIMILARITY_THRESHOLD
from agent.fake_client import end_turn, fake_embed, tool_use_turn
from agent.llm_client import ConverseResult
from agent.loop import run_agent_loop
from agent.tools import SEARCH_MEMORY, TOOL_SPECS
from api.agent_invoker import RecordingAgentInvoker
from chaos.client import DirectFunctionPoster
from chaos.demo_scenario import INCIDENT_B
from chaos.scenarios import ChaosIncident
from chaos.seed import DEFAULT_SEED, seed_database
from memory import connection as connection_module
from memory import run_step_store
from memory.logging_config import get_logger
from memory.models import AgentRunStep

logger = get_logger(__name__)

_INCIDENT_REPORT_RE = re.compile(r"<incident_report>(.*?)</incident_report>", re.DOTALL)
_DESCRIPTION_RE = re.compile(r"^\s*description:\s*(.+)$", re.MULTILINE)
_SERVICE_RE = re.compile(r"^\s*service:\s*(.+)$", re.MULTILINE)
_DEFAULT_TOP_K = 5

#: Every tool EXCEPT `search_memory` — passed as the no-memory arm's `run_agent_loop`
#: `tool_names`, so `search_memory`'s schema is genuinely absent from that arm's
#: `toolConfig` (see module docstring: this is what makes the control real, not structural).
NO_MEMORY_TOOL_NAMES = frozenset(
    spec["toolSpec"]["name"] for spec in TOOL_SPECS if spec["toolSpec"]["name"] != SEARCH_MEMORY
)


# --- message-history introspection (small, self-contained — deliberately not imported from
# agent.fake_client's private helpers, to keep this module independent of that file) --------


def _incident_report_text(messages: list[dict[str, Any]]) -> str:
    """Pull the `<incident_report>` block back out of the kickoff user turn
    (`agent.messages.initial_messages`), falling back to the first user message's raw text.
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


def _extract(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text)
    return match.group(1).strip() if match else None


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
    """Map tool name -> its most recent `toolResult` JSON payload in `messages`."""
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


def _best_procedural_fix(matches: list[dict[str, Any]], primary: dict[str, Any]) -> dict[str, Any]:
    """From an already-returned `search_memory` match list, prefer a `procedural` match
    sharing the same `source_incident_id` as `primary` (i.e. "the fix for the SAME prior
    incident we just recognized") over `primary` itself — grounds the remediation in the
    actual historical fix rather than the symptom description, using ONLY what the tool
    already returned (no extra DB read outside the tool's own contract).
    """
    same_incident_fix = next(
        (
            m
            for m in matches
            if m["kind"] == "procedural"
            and m.get("source_incident_id") == primary.get("source_incident_id")
        ),
        None,
    )
    return same_incident_fix or primary


# --- the two comparison-arm LLM clients -----------------------------------------------------


class MemoryAutopilotLLMClient:
    """The memory-enabled comparison arm: search memory first, then ground diagnosis and
    remediation in whatever `search_memory` actually returned. Not a fixed script for one
    incident — a decision procedure, so it generalizes to any incident the harness runs.
    """

    def __init__(
        self, *, similarity_threshold: float = SIMILARITY_THRESHOLD, top_k: int = _DEFAULT_TOP_K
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
            report = _incident_report_text(messages)
            query_text = _extract(_DESCRIPTION_RE, report) or report
            search_input = {"query_text": query_text, "top_k": self._top_k}
            return tool_use_turn([("search_memory", search_input)])

        results = _tool_results_by_name(messages)
        matches = (results.get("search_memory") or {}).get("matches", [])
        primary = matches[0] if matches else None
        above_threshold = bool(primary) and primary["similarity"] >= self._similarity_threshold

        if "propose_diagnosis" not in called:
            if above_threshold:
                text = (
                    f"Matches a prior incident (similarity {primary['similarity']:.2f}): "
                    f"{primary['content'][:200]}"
                )
                cited = [primary["id"]]
                confidence = round(min(primary["similarity"], 1.0), 2)
            else:
                text = "No precedent above threshold — first time we've seen this exact issue."
                cited, confidence = [], 0.3
            diagnosis_input = {"text": text, "cited_memory_ids": cited, "confidence": confidence}
            return tool_use_turn([("propose_diagnosis", diagnosis_input)])

        if above_threshold and "propose_remediation" not in called:
            fix = _best_procedural_fix(matches, primary)
            text = f"Apply the same fix as before: {fix['content']}"
            remediation_input = {"text": text, "cited_memory_ids": [fix["id"]]}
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


class NoMemoryLLMClient:
    """The naive no-memory baseline (PLAN.md §12): the SAME tool-calling shape as
    `MemoryAutopilotLLMClient` minus the memory step. `search_memory` is genuinely withheld
    from this arm's `toolConfig` (`run_baseline_comparison` runs it with
    `tool_names=NO_MEMORY_TOOL_NAMES`) — every decision is made from the `<incident_report>`
    text alone, carried in the conversation exactly like the treatment arm's kickoff turn.
    This client also never chooses to call `search_memory` on its own, so in the ordinary
    case the withholding is never even exercised at the `execute_tool` defense-in-depth
    layer — see `tests/integration/test_agent_loop_robustness.py` for a client that DOES try
    to call a withheld tool, proving that layer is real.
    """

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
        report = _incident_report_text(messages)
        service = _extract(_SERVICE_RE, report)
        description = _extract(_DESCRIPTION_RE, report) or report

        if "propose_diagnosis" not in called:
            text = (
                "No historical precedent consulted — memory recall is disabled for this "
                f"comparison arm. Reasoning from the incident report alone: {description[:300]}"
            )
            diagnosis_input = {"text": text, "cited_memory_ids": [], "confidence": 0.3}
            return tool_use_turn([("propose_diagnosis", diagnosis_input)])

        if "propose_remediation" not in called:
            target = service or "the affected service"
            text = (
                "No prior fix on record to reuse (no memory available). Generic triage "
                f"playbook: check recent deploys/config changes to {target}, inspect logs "
                "and metrics for the reported symptom, and escalate to the service owner "
                "for a first-principles fix."
            )
            remediation_input = {"text": text, "cited_memory_ids": []}
            return tool_use_turn([("propose_remediation", remediation_input)])

        if "mark_state" not in called:
            mark_state_input = {
                "new_state": "awaiting_human",
                "reason": "no memory available (baseline arm) — needs human investigation",
            }
            return tool_use_turn([("mark_state", mark_state_input)])

        return end_turn("Triage complete (no-memory baseline).")


class _MeteredLLMClient:
    """Wraps any `LLMClient` (composition, not modification) to record every `converse()`
    call's tool name(s) and token usage, without changing the wrapped client's behavior.
    Used identically for both arms so the harness's own measurement code is arm-agnostic —
    the only thing that differs between arms is which inner client is wrapped.
    """

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.calls: list[dict[str, Any]] = []

    def embed(self, text: str) -> list[float]:
        return self._inner.embed(text)

    def converse(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system: str,
        max_tokens: int,
        temperature: float,
    ) -> ConverseResult:
        result = self._inner.converse(
            messages=messages,
            tools=tools,
            system=system,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        self.calls.append(
            {
                "tool_names": [t.name for t in result.tool_uses],
                "input_tokens": result.input_tokens,
                "output_tokens": result.output_tokens,
            }
        )
        return result

    @property
    def search_memory_called(self) -> bool:
        return any("search_memory" in call["tool_names"] for call in self.calls)

    @property
    def total_input_tokens(self) -> int:
        return sum(call["input_tokens"] for call in self.calls)

    @property
    def total_output_tokens(self) -> int:
        return sum(call["output_tokens"] for call in self.calls)


# --- running one arm + extracting its outcome ------------------------------------------------


@dataclass(frozen=True, slots=True)
class ArmResult:
    """Everything measured for one comparison arm's run."""

    arm: str  # "memory" | "no_memory"
    incident_id: UUID
    run_id: UUID
    steps_taken: int
    search_memory_called: bool
    cited_prior_incident: bool
    top_similarity: float | None
    cited_memory_ids: list[str]
    diagnosis_text: str
    remediation_text: str
    final_incident_state: str | None
    input_tokens_total: int
    output_tokens_total: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "arm": self.arm,
            "incident_id": str(self.incident_id),
            "run_id": str(self.run_id),
            "steps_taken": self.steps_taken,
            "search_memory_called": self.search_memory_called,
            "cited_prior_incident": self.cited_prior_incident,
            "top_similarity": self.top_similarity,
            "cited_memory_ids": self.cited_memory_ids,
            "diagnosis_text": self.diagnosis_text,
            "remediation_text": self.remediation_text,
            "final_incident_state": self.final_incident_state,
            "input_tokens_total": self.input_tokens_total,
            "output_tokens_total": self.output_tokens_total,
        }


@dataclass(frozen=True, slots=True)
class BaselineComparisonResult:
    """The full memory-vs-no-memory comparison, ready to print or serialize."""

    incident_description: str
    similarity_threshold: float
    memory_arm: ArmResult
    no_memory_arm: ArmResult

    def to_dict(self) -> dict[str, Any]:
        return {
            "incident_description": self.incident_description,
            "similarity_threshold": self.similarity_threshold,
            "memory_arm": self.memory_arm.to_dict(),
            "no_memory_arm": self.no_memory_arm.to_dict(),
        }


def _first_of(value: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
    """Normalize a `tool_input`/`tool_result` JSONB cell (dict or single-item list) to dict."""
    return value[0] if isinstance(value, list) else value


def _find_step(steps: list[AgentRunStep], tool_name: str) -> AgentRunStep | None:
    """The first checkpointed step whose (comma-joined) `tool_name` includes `tool_name`,
    or `None` if the run never called it (expected for `search_memory` in the no-memory arm).
    """
    for step in steps:
        if tool_name in (step.tool_name or "").split(","):
            return step
    return None


def _post_incident(
    conn: psycopg.Connection, *, incident: ChaosIncident, api_key: str
) -> tuple[UUID, UUID]:
    """Create one incident + its agent-run header through the REAL ingest API path (the
    same path `chaos/demo_scenario.py`'s SC-1 story uses) — never a direct DB insert. The
    ingest handler's own async-invoke is a no-op here (`RecordingAgentInvoker`); the harness
    drives `run_agent_loop` itself, once per arm, with the arm's own client.
    """
    invoker = RecordingAgentInvoker()
    poster = DirectFunctionPoster(
        conn=conn, agent_invoker=invoker, llm_client=None, api_key=api_key
    )
    ingest_result = poster.post(incident)
    return ingest_result.incident_id, ingest_result.run_id


def _run_arm(
    conn: psycopg.Connection,
    *,
    arm: str,
    incident: ChaosIncident,
    api_key: str,
    client: _MeteredLLMClient,
    holder: str,
    tool_names: frozenset[str] | None,
) -> ArmResult:
    incident_id, run_id = _post_incident(conn, incident=incident, api_key=api_key)
    outcome = run_agent_loop(conn, run_id, llm_client=client, holder=holder, tool_names=tool_names)

    steps = run_step_store.get_run_steps(conn, run_id)
    search_step = _find_step(steps, "search_memory")
    top_similarity: float | None = None
    if search_step is not None:
        search_result = _first_of(search_step.tool_result)
        matches = search_result.get("matches", [])
        if matches:
            top_similarity = matches[0]["similarity"]

    diagnosis_step = _find_step(steps, "propose_diagnosis")
    diagnosis_input = _first_of(diagnosis_step.tool_input) if diagnosis_step else {}
    remediation_step = _find_step(steps, "propose_remediation")
    remediation_input = _first_of(remediation_step.tool_input) if remediation_step else {}
    cited_ids = diagnosis_input.get("cited_memory_ids", [])

    return ArmResult(
        arm=arm,
        incident_id=incident_id,
        run_id=run_id,
        steps_taken=len(steps),
        search_memory_called=client.search_memory_called,
        cited_prior_incident=bool(cited_ids),
        top_similarity=top_similarity,
        cited_memory_ids=[str(x) for x in cited_ids],
        diagnosis_text=diagnosis_input.get("text", ""),
        remediation_text=remediation_input.get("text", ""),
        final_incident_state=outcome.final_incident_state,
        input_tokens_total=client.total_input_tokens,
        output_tokens_total=client.total_output_tokens,
    )


def run_baseline_comparison(
    conn: psycopg.Connection,
    *,
    incident: ChaosIncident = INCIDENT_B,
    api_key: str,
    similarity_threshold: float = SIMILARITY_THRESHOLD,
    holder_prefix: str = "baseline",
) -> BaselineComparisonResult:
    """Run `incident` through the real agent loop twice — memory-enabled, then no-memory —
    against the SAME already-seeded CockroachDB, and return both arms' measured outcomes.

    Args:
        conn: An open psycopg connection to a database already seeded via
            `chaos.seed.seed_database` (so recall has real precedent to find).
        incident: The incident content both arms triage (posted as two separate incident
            rows — one per arm's own `agent_runs` lease — since this system's data model
            binds one run to one incident id 1:1). Defaults to the SC-1 anchor-matching
            incident (`chaos.demo_scenario.INCIDENT_B`).
        api_key: Must match the configured `api.config.API_KEY`.
        similarity_threshold: The "seen this before" cosine similarity floor.
        holder_prefix: Base string for each arm's agent-loop lease holder id.

    Returns:
        A `BaselineComparisonResult` — the caller (test or CLI) decides what to assert/print.
    """
    memory_client = _MeteredLLMClient(
        MemoryAutopilotLLMClient(similarity_threshold=similarity_threshold)
    )
    memory_result = _run_arm(
        conn,
        arm="memory",
        incident=incident,
        api_key=api_key,
        client=memory_client,
        holder=f"{holder_prefix}-memory",
        tool_names=None,  # every tool offered, including search_memory
    )

    no_memory_client = _MeteredLLMClient(NoMemoryLLMClient())
    no_memory_result = _run_arm(
        conn,
        arm="no_memory",
        incident=incident,
        api_key=api_key,
        client=no_memory_client,
        holder=f"{holder_prefix}-no-memory",
        tool_names=NO_MEMORY_TOOL_NAMES,  # search_memory genuinely withheld from toolConfig
    )

    logger.info(
        "baseline_comparison_completed",
        memory_cited=memory_result.cited_prior_incident,
        memory_top_similarity=memory_result.top_similarity,
        no_memory_cited=no_memory_result.cited_prior_incident,
    )
    return BaselineComparisonResult(
        incident_description=incident.description,
        similarity_threshold=similarity_threshold,
        memory_arm=memory_result,
        no_memory_arm=no_memory_result,
    )


# --- CLI / printable report ------------------------------------------------------------------

_ROW_LABEL_WIDTH = 24
_COL_WIDTH = 22


def _row(label: str, memory_value: str, no_memory_value: str) -> str:
    return f"{label:<{_ROW_LABEL_WIDTH}}{memory_value:<{_COL_WIDTH}}{no_memory_value:<{_COL_WIDTH}}"


def format_comparison(result: BaselineComparisonResult) -> str:
    """Render `result` as a readable table + both arms' full diagnosis/remediation text —
    suitable for a demo-video screenshot or pasting into a Devpost writeup.
    """
    m, n = result.memory_arm, result.no_memory_arm
    lines = [
        "=" * 78,
        "DejaView — Memory vs No-Memory Baseline Comparison (PLAN.md §12)",
        "=" * 78,
        f"Incident under triage: {result.incident_description[:100]}",
        f"Similarity threshold:  {result.similarity_threshold}",
        "",
        _row("", "memory", "no_memory"),
        "-" * 78,
        _row(
            "cited prior incident",
            "yes" if m.cited_prior_incident else "no",
            "yes" if n.cited_prior_incident else "no",
        ),
        _row(
            "top similarity",
            f"{m.top_similarity:.4f}" if m.top_similarity is not None else "n/a",
            f"{n.top_similarity:.4f}" if n.top_similarity is not None else "n/a",
        ),
        _row(
            "search_memory called",
            "yes" if m.search_memory_called else "no",
            "yes" if n.search_memory_called else "no",
        ),
        _row("steps taken", str(m.steps_taken), str(n.steps_taken)),
        _row("final incident state", str(m.final_incident_state), str(n.final_incident_state)),
        _row(
            "tokens (in/out)",
            f"{m.input_tokens_total}/{m.output_tokens_total}",
            f"{n.input_tokens_total}/{n.output_tokens_total}",
        ),
        "-" * 78,
        "",
        "memory arm diagnosis:",
        f"  {m.diagnosis_text}",
        "",
        "memory arm remediation:",
        f"  {m.remediation_text}",
        "",
        "no_memory arm diagnosis:",
        f"  {n.diagnosis_text}",
        "",
        "no_memory arm remediation:",
        f"  {n.remediation_text}",
        "=" * 78,
    ]
    verdict = (
        "RESULT: memory arm cites a prior incident with similarity >= threshold and its\n"
        "        remediation references the historical fix; no-memory arm cites none."
        if m.cited_prior_incident and not n.cited_prior_incident
        else "RESULT: the two arms did NOT differ as expected — see README's baseline section."
    )
    lines.append(verdict)
    lines.append("=" * 78)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Memory-vs-no-memory baseline comparison (PLAN.md §12, make baseline)."
    )
    parser.add_argument("--dsn", default=None, help="Override DATABASE_URL")
    parser.add_argument("--api-key", default=None, help="Override API_KEY")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--json-out", default=None, help="Write the comparison JSON to this path")
    args = parser.parse_args(argv)

    dsn = args.dsn or os.environ.get("DATABASE_URL")
    api_key = args.api_key or os.environ.get("API_KEY")
    if not dsn or not api_key:
        print("error: DATABASE_URL and API_KEY must be set (see .env.example)", file=sys.stderr)
        return 2

    # api.config.API_KEY is read once at import time from the environment; make sure the
    # module the ingest path actually authenticates against agrees with what we're using.
    import api.config as api_config

    api_config.API_KEY = api_key

    conn = connection_module.connect(dsn=dsn, autocommit=False)
    try:
        print(f"Seeding a believable incident corpus (seed={args.seed})...")
        summaries = seed_database(conn, seed=args.seed)
        anchor = next(s for s in summaries if s.is_anchor)
        print(f"  seeded {len(summaries)} historical incidents (anchor: {anchor.incident_id})\n")

        print(
            "Running the memory-enabled arm, then the no-memory arm, against the same incident..."
        )
        result = run_baseline_comparison(conn, incident=INCIDENT_B, api_key=api_key)
    finally:
        conn.close()

    print()
    print(format_comparison(result))

    if args.json_out:
        Path(args.json_out).write_text(json.dumps(result.to_dict(), indent=2))
        print(f"\nWrote comparison JSON to {args.json_out}")
    return 0


__all__ = [
    "NO_MEMORY_TOOL_NAMES",
    "ArmResult",
    "BaselineComparisonResult",
    "MemoryAutopilotLLMClient",
    "NoMemoryLLMClient",
    "format_comparison",
    "run_baseline_comparison",
]

if __name__ == "__main__":
    sys.exit(main())
