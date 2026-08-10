"""The triage agent's tool suite (PLAN.md §4.1) — JSON schemas for Converse `toolConfig`,
and the pure-read `execute_tool` dispatcher.

**Pure-function tool contract.** `execute_tool` performs ONLY reads (SQL selects, and for
`search_memory` an embedding call) and returns `(result, write_descriptor)` — the tool
result the model sees, plus a `WriteDescriptor` describing the write the loop should apply.
It never writes to the database itself. All DB effects for a step are committed together in
one transaction by `agent/persist.py::persist_step`, keyed `(run_id, step_index)` — either
the whole step is durable or none of it is.

**C1b (SECURITY.md §8 robustness review).** `execute_tool` never raises for
malformed MODEL-supplied input — an unknown tool name, a tool withheld from this run's
`toolConfig` (`allowed_tool_names`), a missing required key, or an unparseable value returns
an `{"error": ...}` tool result instead, so the model sees its mistake and can self-correct
on the next turn instead of wedging the whole run (C1). A hard raise is reserved for genuine
infrastructure failures (a DB error inside `search_memory`'s recall or `get_incident`'s
lookup, an embedding-call failure) — `agent/loop.py`'s outer try/except (C1a) is what turns
those into a clean `failed` run rather than a crash.
"""

from __future__ import annotations

import time
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg

from agent import config
from memory import incident_store, vector_store
from memory.event_store import VALID_EVENT_TYPES
from memory.logging_config import get_logger

logger = get_logger(__name__)

SEARCH_MEMORY = "search_memory"
GET_INCIDENT = "get_incident"
APPEND_EVENT = "append_event"
PROPOSE_DIAGNOSIS = "propose_diagnosis"
PROPOSE_REMEDIATION = "propose_remediation"
MARK_STATE = "mark_state"

#: `mark_state` targets that end the agent RUN (not necessarily the incident's lifecycle —
#: `mitigated` and `resolved` are still valid onward incident states; only the run stops).
TERMINAL_RUN_TARGET_STATES = frozenset({"awaiting_human", "mitigated", "failed"})

#: Every `new_state` `mark_state`'s Converse schema allows (kept in sync with TOOL_SPECS'
#: enum below) — validated again at the app layer since Converse's JSON-schema enum is
#: advisory, not enforced server-side against a hostile/buggy model response.
_MARK_STATE_ALLOWED_TARGETS = frozenset({"diagnosing", "awaiting_human", "mitigated", "failed"})


class UnknownToolError(ValueError):
    """Raised internally when the model requests a tool name outside the configured tool
    suite — caught by `execute_tool` and converted into an error tool result (C1b); kept as
    a public symbol since callers may still want to catch it explicitly around lower-level
    dispatch.
    """


class ToolInputError(ValueError):
    """Raised internally for malformed model-supplied tool input (C1b: missing required
    key, wrong type, unparseable value) — caught by `execute_tool` and converted into an
    error tool result instead of propagating.
    """


class ToolWithheldError(ValueError):
    """Raised internally when the model calls a tool that was NOT offered for this run
    (`agent.loop.run_agent_loop`'s `tool_names` restricted `toolConfig` to a subset of
    `TOOL_SPECS`) — caught by `execute_tool` and converted into an error tool result, same
    C1b discipline as `UnknownToolError`. Defense in depth: a real Bedrock model doesn't
    have to respect what `toolConfig` offered any more than these deterministic fakes do, so
    the restriction must also be enforced here, not just by omitting the tool's schema from
    the Converse request.
    """


@dataclass(frozen=True, slots=True)
class WriteDescriptor:
    """The write `execute_tool` intends but does not perform (PLAN.md §4.1).

    `kind` is one of:
      - `"none"` — pure read, nothing to persist beyond the step checkpoint itself.
      - `"event"` — apply via `event_store.append_event_cur` (uses `event_type`/`payload`).
      - `"state_change"` — apply via `incident_store.update_incident_state_cur` (uses
        `target_state`); `terminal` is True when this ends the agent RUN (not the loop's
        stance on the incident, which may still transition further via human action).
    """

    kind: str
    event_type: str | None = None
    payload: dict[str, Any] | None = None
    target_state: str | None = None
    terminal: bool = False
    reason: str | None = None  # human-readable rationale, e.g. from mark_state's input


# --- Converse toolConfig JSON schemas (PLAN.md §4.1) ---------------------------------------

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "toolSpec": {
            "name": SEARCH_MEMORY,
            "description": (
                "Search CockroachDB's vector index of past incidents and resolutions for "
                "the top-K most similar to a query. ALWAYS call this before proposing a "
                "diagnosis. Returns matches with a cosine similarity score in [0, 1] and "
                "whether any match clears the 'seen this before' threshold — cite "
                "similarity honestly; do not claim precedent below the threshold. Also "
                "returns the recorded fix (a 'procedural' memory) for each recognized prior "
                "incident, if one is on file, even if that fix text itself did not rank in "
                "the top-K — these are labeled retrieved_via='linked_to_match' and carry "
                "their linking match's similarity, not their own."
            ),
            "inputSchema": {
                "json": {
                    "type": "object",
                    "properties": {
                        "query_text": {
                            "type": "string",
                            "description": "Free text describing the symptom/incident to search.",
                        },
                        "top_k": {
                            "type": "integer",
                            "description": "Max matches to return (default 5).",
                        },
                        "service": {
                            "type": "string",
                            "description": "Optional service name hint (not currently filtered).",
                        },
                    },
                    "required": ["query_text"],
                }
            },
        }
    },
    {
        "toolSpec": {
            "name": GET_INCIDENT,
            "description": "Fetch the current incident row and its recent event timeline.",
            "inputSchema": {
                "json": {
                    "type": "object",
                    "properties": {
                        "incident_id": {"type": "string", "description": "The incident's UUID."},
                    },
                    "required": ["incident_id"],
                }
            },
        }
    },
    {
        "toolSpec": {
            "name": APPEND_EVENT,
            "description": "Record a free-form note on the incident's audit timeline.",
            "inputSchema": {
                "json": {
                    "type": "object",
                    "properties": {
                        "event_type": {
                            "type": "string",
                            "enum": sorted(VALID_EVENT_TYPES),
                        },
                        "payload": {"type": "object", "description": "Structured note content."},
                    },
                    "required": ["event_type"],
                }
            },
        }
    },
    {
        "toolSpec": {
            "name": PROPOSE_DIAGNOSIS,
            "description": (
                "Propose a diagnosis for the incident, grounded in recalled memory. Cite the "
                "memory ids that support it."
            ),
            "inputSchema": {
                "json": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "cited_memory_ids": {"type": "array", "items": {"type": "string"}},
                        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    },
                    "required": ["text", "cited_memory_ids", "confidence"],
                }
            },
        }
    },
    {
        "toolSpec": {
            "name": PROPOSE_REMEDIATION,
            "description": "Propose a remediation step, grounded in recalled memory.",
            "inputSchema": {
                "json": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "cited_memory_ids": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["text", "cited_memory_ids"],
                }
            },
        }
    },
    {
        "toolSpec": {
            "name": MARK_STATE,
            "description": (
                "Transition the incident's state. Use 'awaiting_human' when you need a human "
                "to confirm/execute the remediation; 'mitigated' if you're confident the "
                "issue is contained; 'failed' if triage cannot proceed. These END your turn."
            ),
            "inputSchema": {
                "json": {
                    "type": "object",
                    "properties": {
                        "new_state": {
                            "type": "string",
                            "enum": ["diagnosing", "awaiting_human", "mitigated", "failed"],
                        },
                        "reason": {"type": "string"},
                    },
                    "required": ["new_state", "reason"],
                }
            },
        }
    },
]


def _require_str(tool_input: dict[str, Any], key: str) -> str:
    """A required, non-empty string field — raises `ToolInputError` (caught by
    `execute_tool`, C1b) rather than the bare `KeyError`/`TypeError` a direct
    `tool_input[key]` would raise on a missing key or a wrong-typed value.
    """
    value = tool_input.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ToolInputError(f"{key!r} is required and must be a non-empty string")
    return value


def _require_one_of(tool_input: dict[str, Any], key: str, allowed: frozenset[str]) -> str:
    value = _require_str(tool_input, key)
    if value not in allowed:
        raise ToolInputError(f"{key!r} must be one of {sorted(allowed)}, got {value!r}")
    return value


def _clamp_top_k(raw: Any) -> int:
    """Parse and clamp `search_memory`'s `top_k` to `[1, MAX_RECALL_TOP_K]` (M6). Never
    raises — an omitted or unparseable value falls back to the configured default
    (`agent.config.DEFAULT_RECALL_TOP_K`, L15) rather than letting an `int('five')`
    `ValueError` escape (C1b); `top_k` is optional, so "use the sensible default" is a
    better self-correction than an error round-trip for this particular field.
    """
    if raw is None:
        return config.DEFAULT_RECALL_TOP_K
    try:
        value = int(raw)
    except (TypeError, ValueError):
        logger.warning("search_memory_top_k_unparseable", raw_top_k=repr(raw))
        return config.DEFAULT_RECALL_TOP_K
    return max(1, min(value, config.MAX_RECALL_TOP_K))


def _procedural_sibling_matches_json(
    conn, matches: list, existing_ids: set
) -> list[dict[str, Any]]:
    """Fetch the procedural (fix) memories linked by `source_incident_id` to the episodic
    matches `recall` just found, and shape them into the same JSON dict shape as an ordinary
    match — so `best_procedural_fix` and every existing consumer of `search_memory`'s
    `matches` list (`agent.fake_client`, `chaos.baseline`, `api/incidents.py`'s read path)
    keep working with zero changes: they already scan the flat `matches` list for a
    `kind == "procedural"` entry sharing a `source_incident_id`.

    This is the fix for the "recognized but no recorded fix on file" defect: recall is
    symptom-to-symptom, so a procedural memory's FIX text routinely ranks far outside the raw
    vector top-k against a SYMPTOM query, no matter how high `top_k` is raised — the fix has
    to be reached by following the link from the episodic match that DID rank well, not by
    hoping fix text scores high on symptom similarity.

    Each entry is honestly labeled `retrieved_via: "linked_to_match"` and carries its linking
    match's OWN similarity score (never a fabricated one of its own — a memory reached by a
    join has no cosine distance to the query) plus `linked_from_match_id` naming that match.
    One extra query for the whole batch (`vector_store.find_procedural_siblings`), not one
    per match.
    """
    # The best (highest-similarity) match for each source_incident_id — a source incident can
    # legitimately show up more than once in `matches` (e.g. both its episodic memory and a
    # procedural memory rank inside top-k on their own merit); the strongest one is the most
    # honest score to attribute a linked sibling to.
    best_match_by_source_id: dict[Any, Any] = {}
    for m in matches:
        if m.source_incident_id is None:
            continue
        current_best = best_match_by_source_id.get(m.source_incident_id)
        if current_best is None or m.similarity > current_best.similarity:
            best_match_by_source_id[m.source_incident_id] = m

    if not best_match_by_source_id:
        return []

    siblings = vector_store.find_procedural_siblings(
        conn, source_incident_ids=list(best_match_by_source_id)
    )
    sibling_json = []
    for sibling in siblings:
        if sibling.id in existing_ids:
            continue  # already surfaced by the vector search itself — don't duplicate
        linking_match = best_match_by_source_id[sibling.source_incident_id]
        sibling_json.append(
            {
                "id": str(sibling.id),
                "kind": sibling.kind,
                "source_incident_id": str(sibling.source_incident_id),
                "content": sibling.content,
                "metadata": sibling.metadata,
                "similarity": round(linking_match.similarity, 6),
                "retrieved_via": "linked_to_match",
                "linked_from_match_id": str(linking_match.id),
                "created_at": sibling.created_at.isoformat(),
            }
        )
    return sibling_json


def _search_memory(conn, llm_client, tool_input: dict[str, Any], similarity_threshold: float):
    query_text = _require_str(tool_input, "query_text")
    top_k = _clamp_top_k(tool_input.get("top_k"))
    embedding = llm_client.embed(query_text)

    # Wall-clock timer around the vector-recall call ONLY (not the embed call, not the
    # procedural-siblings join below) — this is the number the "Recalled Memories" panel
    # surfaces as the recall latency chip (web/src/components/incident-detail/MemoryPanel.tsx).
    # Persisted into the same `agent_run_steps.tool_result` JSONB payload `search_memory`
    # already writes, so `api/incidents.py::build_incident_detail` can read it back per-run
    # without a new column or migration.
    recall_started_at = time.perf_counter()
    matches = vector_store.recall(conn, query_embedding=embedding, top_k=top_k)
    recall_latency_ms = round((time.perf_counter() - recall_started_at) * 1000, 3)

    matches_json = [
        {
            "id": str(m.id),
            "kind": m.kind,
            "source_incident_id": str(m.source_incident_id) if m.source_incident_id else None,
            "content": m.content,
            "metadata": m.metadata,
            "similarity": round(m.similarity, 6),
            "retrieved_via": "vector_search",
            # ISO string, not a `datetime` — this dict is persisted verbatim via
            # `psycopg.types.json.Jsonb`, which does not know how to encode `datetime`.
            "created_at": m.created_at.isoformat(),
        }
        for m in matches
    ]
    existing_ids = {m.id for m in matches}
    matches_json += _procedural_sibling_matches_json(conn, matches, existing_ids)

    result = {
        "matches": matches_json,
        "threshold": similarity_threshold,
        "any_above_threshold": any(m.similarity >= similarity_threshold for m in matches),
        "recall_latency_ms": recall_latency_ms,
    }
    return result, WriteDescriptor(kind="none")


def _get_incident(conn, incident_id: UUID, tool_input: dict[str, Any]):
    target_id = tool_input.get("incident_id") or str(incident_id)
    try:
        parsed_id = UUID(str(target_id))
    except (TypeError, ValueError, AttributeError) as exc:
        # A hallucinated/malformed incident id (C1) — self-correctable, not a crash.
        raise ToolInputError(f"'incident_id' is not a valid UUID: {target_id!r}") from exc
    incident = incident_store.get_incident(conn, parsed_id)
    if incident is None:
        return {"found": False}, WriteDescriptor(kind="none")
    result = {
        "found": True,
        "id": str(incident.id),
        "service": incident.service,
        "severity": incident.severity,
        "title": incident.title,
        "description": incident.description,
        "state": incident.state,
    }
    return result, WriteDescriptor(kind="none")


def _dispatch_tool(
    conn: psycopg.Connection,
    *,
    incident_id: UUID,
    tool_name: str,
    tool_input: dict[str, Any],
    llm_client: Any,
    similarity_threshold: float,
    allowed_tool_names: Collection[str] | None,
) -> tuple[dict[str, Any], WriteDescriptor]:
    """The actual per-tool logic, split out from `execute_tool` so the latter can wrap this
    ENTIRE dispatch in one try/except (C1b) instead of duplicating error handling per tool.

    Raises:
        ToolWithheldError: `tool_name` wasn't offered for this run (`allowed_tool_names`).
        UnknownToolError: `tool_name` isn't one of the six tools in `TOOL_SPECS`.
        ToolInputError: `tool_input` is missing a required key or has an unparseable value.
    """
    if allowed_tool_names is not None and tool_name not in allowed_tool_names:
        raise ToolWithheldError(
            f"tool {tool_name!r} was withheld from this run's toolConfig and cannot be called"
        )
    if tool_name == SEARCH_MEMORY:
        return _search_memory(conn, llm_client, tool_input, similarity_threshold)
    if tool_name == GET_INCIDENT:
        return _get_incident(conn, incident_id, tool_input)
    if tool_name == APPEND_EVENT:
        event_type = _require_one_of(tool_input, "event_type", VALID_EVENT_TYPES)
        payload = tool_input.get("payload") or {}
        if not isinstance(payload, dict):
            raise ToolInputError("'payload' must be an object")
        return {"accepted": True}, WriteDescriptor(
            kind="event", event_type=event_type, payload=payload
        )
    if tool_name == PROPOSE_DIAGNOSIS:
        payload = {
            "kind": "diagnosis",
            "text": _require_str(tool_input, "text"),
            "cited_memory_ids": tool_input.get("cited_memory_ids") or [],
            "confidence": tool_input.get("confidence"),
        }
        return {"accepted": True}, WriteDescriptor(
            kind="event", event_type="agent_message", payload=payload
        )
    if tool_name == PROPOSE_REMEDIATION:
        payload = {
            "kind": "remediation",
            "text": _require_str(tool_input, "text"),
            "cited_memory_ids": tool_input.get("cited_memory_ids") or [],
        }
        return {"accepted": True}, WriteDescriptor(
            kind="event", event_type="agent_message", payload=payload
        )
    if tool_name == MARK_STATE:
        new_state = _require_one_of(tool_input, "new_state", _MARK_STATE_ALLOWED_TARGETS)
        reason = tool_input.get("reason", "")
        terminal = new_state in TERMINAL_RUN_TARGET_STATES
        return {"accepted": True, "new_state": new_state}, WriteDescriptor(
            kind="state_change", target_state=new_state, terminal=terminal, reason=reason
        )
    raise UnknownToolError(f"unknown tool: {tool_name!r}")


def execute_tool(
    conn: psycopg.Connection,
    *,
    incident_id: UUID,
    tool_name: str,
    tool_input: dict[str, Any],
    llm_client: Any,
    similarity_threshold: float,
    allowed_tool_names: Collection[str] | None = None,
) -> tuple[dict[str, Any], WriteDescriptor]:
    """Execute one tool call: reads only, returns `(result_for_model, write_descriptor)`.

    C1b (SECURITY.md §8 robustness review): an unknown `tool_name` or malformed
    `tool_input` (missing required key, wrong type, unparseable value) does NOT raise —
    instead this returns an `{"error": True, "message": ...}` tool result the model sees on
    its next turn, so it can self-correct instead of permanently wedging the run (C1). Only
    a genuine infrastructure failure (a DB error from `search_memory`/`get_incident`, an
    `llm_client.embed` failure) propagates as a real exception, for `agent/loop.py`'s outer
    try/except (C1a) to turn into a clean `failed` run.

    Args:
        allowed_tool_names: The tool names actually offered to the model this run (mirrors
            whatever `toolConfig` the Converse call itself used — see
            `agent.loop.run_agent_loop`'s `tool_names`). `None` (the default, and every
            existing call site's behavior) means "no restriction — all of `TOOL_SPECS`."
            A `tool_name` outside this set is rejected the same way an unknown tool name is
            (`ToolWithheldError`, C1b) rather than being dispatched — defense in depth
            against a model that calls a withheld tool anyway.
    """
    safe_input = tool_input if isinstance(tool_input, dict) else {}
    try:
        return _dispatch_tool(
            conn,
            incident_id=incident_id,
            tool_name=tool_name,
            tool_input=safe_input,
            llm_client=llm_client,
            similarity_threshold=similarity_threshold,
            allowed_tool_names=allowed_tool_names,
        )
    except (UnknownToolError, ToolInputError, ToolWithheldError) as exc:
        logger.warning(
            "tool_input_rejected",
            tool_name=tool_name,
            exception_type=type(exc).__name__,
            error=str(exc),
        )
        return {"error": True, "message": str(exc)}, WriteDescriptor(kind="none")


__all__ = [
    "APPEND_EVENT",
    "GET_INCIDENT",
    "MARK_STATE",
    "PROPOSE_DIAGNOSIS",
    "PROPOSE_REMEDIATION",
    "SEARCH_MEMORY",
    "TERMINAL_RUN_TARGET_STATES",
    "TOOL_SPECS",
    "ToolInputError",
    "ToolWithheldError",
    "UnknownToolError",
    "WriteDescriptor",
    "execute_tool",
]
