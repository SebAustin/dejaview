"""The SC-1 demo sequence — "resolve A, fire similar B, the agent cites A" — driven through
the REAL stack: `chaos/client.py` posts incident B through the real ingest API
(`api.router.route`), then `agent.loop.run_agent_loop` drives the real memory-layer recall
against a real CockroachDB. The only thing scripted is the model's turns (Bedrock is always
mocked, PLAN.md §8) — and even those are built FROM the real recall result, not hand-picked,
so the citation the test/demo asserts on is exactly what the infrastructure actually returned.

Used by both `tests/e2e/test_demo_scenario.py` (the SC-1 pass/fail gate) and `make
demo-local` (the same sequence, printed for a human instead of asserted on).

Assumes `chaos/seed.py::seed_database` has already run — incident B is worded to closely
match `chaos/seed.py::ANCHOR_INCIDENT`, the seeded checkout-api precedent ("incident A").
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg

from agent.fake_client import FakeLLMClient, fake_embed, tool_use_turn
from agent.loop import run_agent_loop
from api.agent_invoker import RecordingAgentInvoker
from chaos.client import DirectFunctionPoster, IngestResult
from chaos.scenarios import ChaosIncident
from memory import resolution_store, run_step_store, vector_store
from memory.logging_config import get_logger
from memory.models import AgentRunStep

logger = get_logger(__name__)

#: Worded to closely match `chaos/seed.py::ANCHOR_INCIDENT` — the same demo-scenario pairing
#: validated in `tests/unit/test_fake_client.py` (cosine ~0.94 under the deterministic fake).
INCIDENT_B = ChaosIncident(
    service="checkout-api",
    severity="sev2",
    title="checkout-api database connection pool exhausted again",
    description=(
        "checkout-api database connection pool exhausted again: max_connections limit of "
        "100 reached, requests timing out, latency spiking. p99 latency up 8x in the last "
        "10 minutes."
    ),
    metadata={"scenario": "db_connection_exhaustion", "demo": True},
)


class DemoScenarioError(RuntimeError):
    """Raised when the demo sequence can't proceed (e.g. the corpus wasn't seeded first)."""


@dataclass(frozen=True, slots=True)
class DemoScenarioResult:
    """Everything `tests/e2e/test_demo_scenario.py` asserts on / `make demo-local` prints."""

    incident_a_id: UUID
    incident_b_id: UUID
    run_id: UUID
    top_match_id: UUID
    top_match_similarity: float
    diagnosis_text: str
    diagnosis_cited_memory_ids: list[str]
    remediation_text: str
    final_incident_state: str | None


def _first_of(value: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
    """Normalize a `tool_input`/`tool_result` JSONB cell (dict or single-item list) to dict."""
    return value[0] if isinstance(value, list) else value


def _resolution_text_for(conn: psycopg.Connection, source_incident_id: UUID | None) -> str | None:
    """The actual historical fix text for a recalled memory's source incident, if any —
    used so the scripted remediation genuinely quotes the past resolution (not just the
    recalled memory's own content, which may be the episodic symptom description rather
    than the procedural fix).
    """
    if source_incident_id is None:
        return None
    resolutions = resolution_store.get_resolutions_for_incident(conn, source_incident_id)
    return resolutions[-1].resolution_text if resolutions else None


def _build_scripted_client(conn: psycopg.Connection, query_text: str) -> FakeLLMClient:
    """Precompute exactly what `search_memory` will return (a REAL recall query against the
    REAL database) and script the model's turns to cite that top match — the scripted LLM
    stands in for "a real model reading the tool result and citing it", not a hard-coded
    answer (PLAN.md R5: deterministic seed data keeps this stable offline).
    """
    matches = vector_store.recall(conn, query_embedding=fake_embed(query_text), top_k=3)
    if not matches:
        raise DemoScenarioError(
            "no memories recalled — did chaos.seed.seed_database run against this database?"
        )
    top_match = matches[0]
    resolution_text = _resolution_text_for(conn, top_match.source_incident_id) or top_match.content

    script = [
        tool_use_turn([("search_memory", {"query_text": query_text, "top_k": 3})]),
        tool_use_turn(
            [
                (
                    "propose_diagnosis",
                    {
                        "text": (
                            f"This matches a prior incident (similarity "
                            f"{top_match.similarity:.2f}): {top_match.content[:200]}"
                        ),
                        "cited_memory_ids": [str(top_match.id)],
                        "confidence": round(min(top_match.similarity, 1.0), 2),
                    },
                )
            ]
        ),
        tool_use_turn(
            [
                (
                    "propose_remediation",
                    {
                        "text": f"Apply the same fix as before: {resolution_text}",
                        "cited_memory_ids": [str(top_match.id)],
                    },
                )
            ]
        ),
        tool_use_turn(
            [
                (
                    "mark_state",
                    {
                        "new_state": "awaiting_human",
                        "reason": "precedent found above threshold, ready for human confirm",
                    },
                )
            ]
        ),
    ]
    return FakeLLMClient(script)


def _find_step(steps: Sequence[AgentRunStep], tool_name: str) -> AgentRunStep:
    """The first checkpointed step whose (comma-joined) `tool_name` includes `tool_name`."""
    for step in steps:
        if tool_name in (step.tool_name or "").split(","):
            return step
    raise DemoScenarioError(f"agent run never called {tool_name!r} — check the script/loop")


def post_incident_b(conn: psycopg.Connection, *, api_key: str) -> IngestResult:
    """Fire incident B through the real ingest API path (`api.router.route`) and return the
    raw ingest result (`chaos.client.IngestResult`) — nothing else. Split out from
    `run_demo_scenario` so a caller that wants to observe/print "the incident just landed"
    as its own beat (`scripts/demo_video`'s B3) can do so before driving the agent loop.

    The agent's own async-invoke is a no-op here (`RecordingAgentInvoker`) — callers drive
    the loop themselves via `run_scripted_recall`, exactly like `run_demo_scenario` always
    has.
    """
    invoker = RecordingAgentInvoker()
    poster = DirectFunctionPoster(
        conn=conn, agent_invoker=invoker, llm_client=None, api_key=api_key
    )
    return poster.post(INCIDENT_B)


def run_scripted_recall(
    conn: psycopg.Connection,
    *,
    ingest_result: IngestResult,
    incident_a_id: UUID,
    holder: str = "demo-scenario",
) -> DemoScenarioResult:
    """Drive the real agent loop for an already-posted incident B (`post_incident_b`) and
    return the outcome — the recall + diagnosis + remediation half of the SC-1 story, split
    out so `scripts/demo_video` can present "the incident arrives" (B3) and "the agent
    recalls" (B4)/"the fix it proposes" (B5) as separate beats without posting incident B
    twice.

    Args:
        conn: An open psycopg connection to a database already seeded via
            `chaos.seed.seed_database` (so `incident_a_id` — the anchor's incident id — has
            a resolved precedent + embedded memories to recall).
        ingest_result: The `chaos.client.IngestResult` `post_incident_b` returned.
        incident_a_id: The seeded anchor incident's id, for the caller's own bookkeeping
            (also independently re-derived via `top_match.source_incident_id` — the
            assertion doesn't just trust this parameter).
        holder: The agent-loop lease holder id for this invocation.

    Returns:
        A `DemoScenarioResult` — the caller (test or CLI) decides what to assert/print.
    """
    llm = _build_scripted_client(conn, INCIDENT_B.description)
    outcome = run_agent_loop(conn, ingest_result.run_id, llm_client=llm, holder=holder)

    steps = run_step_store.get_run_steps(conn, ingest_result.run_id)
    search_result = _first_of(_find_step(steps, "search_memory").tool_result)
    top_match_payload = search_result["matches"][0]

    diagnosis_input = _first_of(_find_step(steps, "propose_diagnosis").tool_input)
    remediation_input = _first_of(_find_step(steps, "propose_remediation").tool_input)

    logger.info(
        "demo_scenario_completed",
        incident_b_id=str(ingest_result.incident_id),
        run_id=str(ingest_result.run_id),
        top_match_similarity=top_match_payload["similarity"],
        final_incident_state=outcome.final_incident_state,
    )
    return DemoScenarioResult(
        incident_a_id=incident_a_id,
        incident_b_id=ingest_result.incident_id,
        run_id=ingest_result.run_id,
        top_match_id=UUID(top_match_payload["id"]),
        top_match_similarity=top_match_payload["similarity"],
        diagnosis_text=diagnosis_input["text"],
        diagnosis_cited_memory_ids=diagnosis_input["cited_memory_ids"],
        remediation_text=remediation_input["text"],
        final_incident_state=outcome.final_incident_state,
    )


def run_demo_scenario(
    conn: psycopg.Connection,
    *,
    api_key: str,
    incident_a_id: UUID,
    holder: str = "demo-scenario",
) -> DemoScenarioResult:
    """Fire incident B through the real ingest API, drive the agent loop, return the outcome.

    Thin composition of `post_incident_b` + `run_scripted_recall` — kept as a single entry
    point for callers (`tests/e2e/test_demo_scenario.py`, `make demo-local`) that don't need
    "the incident just landed" as its own observable step. Behavior is unchanged from before
    this module was split.

    Args:
        conn: An open psycopg connection to a database already seeded via
            `chaos.seed.seed_database` (so `incident_a_id` — the anchor's incident id — has
            a resolved precedent + embedded memories to recall).
        api_key: Must match the configured `api.config.API_KEY` (tests/`make demo-local`
            set this via the environment / monkeypatch).
        incident_a_id: The seeded anchor incident's id, for the caller's own bookkeeping
            (also independently re-derived via `top_match.source_incident_id` — the
            assertion doesn't just trust this parameter).
        holder: The agent-loop lease holder id for this invocation.

    Returns:
        A `DemoScenarioResult` — the caller (test or CLI) decides what to assert/print.
    """
    ingest_result = post_incident_b(conn, api_key=api_key)
    return run_scripted_recall(
        conn, ingest_result=ingest_result, incident_a_id=incident_a_id, holder=holder
    )


__all__ = [
    "INCIDENT_B",
    "DemoScenarioError",
    "DemoScenarioResult",
    "post_incident_b",
    "run_demo_scenario",
    "run_scripted_recall",
]
