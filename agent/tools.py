"""The triage agent's tool suite (PLAN.md §4.1) — JSON schemas for Converse `toolConfig`,
and the pure-read `execute_tool` dispatcher.

**Pure-function tool contract.** `execute_tool` performs ONLY reads (SQL selects, and for
`search_memory` an embedding call) and returns `(result, write_descriptor)` — the tool
result the model sees, plus a `WriteDescriptor` describing the write the loop should apply.
It never writes to the database itself. All DB effects for a step are committed together in
one transaction by `agent/persist.py::persist_step`, keyed `(run_id, step_index)` — either
the whole step is durable or none of it is.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg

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


class UnknownToolError(ValueError):
    """Raised when the model requests a tool name outside the configured tool suite."""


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
                "similarity honestly; do not claim precedent below the threshold."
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


def _search_memory(conn, llm_client, tool_input: dict[str, Any], similarity_threshold: float):
    query_text = tool_input["query_text"]
    top_k = int(tool_input.get("top_k") or 5)
    embedding = llm_client.embed(query_text)

    # Wall-clock timer around the vector-recall call ONLY (not the embed call) — this is
    # the number the "Recalled Memories" panel surfaces as the recall latency chip
    # (web/src/components/incident-detail/MemoryPanel.tsx). Persisted into the same
    # `agent_run_steps.tool_result` JSONB payload `search_memory` already writes, so
    # `api/incidents.py::build_incident_detail` can read it back per-run without a new
    # column or migration.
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
            # ISO string, not a `datetime` — this dict is persisted verbatim via
            # `psycopg.types.json.Jsonb`, which does not know how to encode `datetime`.
            "created_at": m.created_at.isoformat(),
        }
        for m in matches
    ]
    result = {
        "matches": matches_json,
        "threshold": similarity_threshold,
        "any_above_threshold": any(m.similarity >= similarity_threshold for m in matches),
        "recall_latency_ms": recall_latency_ms,
    }
    return result, WriteDescriptor(kind="none")


def _get_incident(conn, incident_id: UUID, tool_input: dict[str, Any]):
    target_id = tool_input.get("incident_id") or str(incident_id)
    incident = incident_store.get_incident(conn, UUID(str(target_id)))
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


def execute_tool(
    conn: psycopg.Connection,
    *,
    incident_id: UUID,
    tool_name: str,
    tool_input: dict[str, Any],
    llm_client: Any,
    similarity_threshold: float,
) -> tuple[dict[str, Any], WriteDescriptor]:
    """Execute one tool call: reads only, returns `(result_for_model, write_descriptor)`.

    Raises:
        UnknownToolError: `tool_name` isn't one of the six tools in `TOOL_SPECS`.
    """
    if tool_name == SEARCH_MEMORY:
        return _search_memory(conn, llm_client, tool_input, similarity_threshold)
    if tool_name == GET_INCIDENT:
        return _get_incident(conn, incident_id, tool_input)
    if tool_name == APPEND_EVENT:
        event_type = tool_input["event_type"]
        payload = tool_input.get("payload") or {}
        return {"accepted": True}, WriteDescriptor(
            kind="event", event_type=event_type, payload=payload
        )
    if tool_name == PROPOSE_DIAGNOSIS:
        payload = {
            "kind": "diagnosis",
            "text": tool_input["text"],
            "cited_memory_ids": tool_input.get("cited_memory_ids", []),
            "confidence": tool_input.get("confidence"),
        }
        return {"accepted": True}, WriteDescriptor(
            kind="event", event_type="agent_message", payload=payload
        )
    if tool_name == PROPOSE_REMEDIATION:
        payload = {
            "kind": "remediation",
            "text": tool_input["text"],
            "cited_memory_ids": tool_input.get("cited_memory_ids", []),
        }
        return {"accepted": True}, WriteDescriptor(
            kind="event", event_type="agent_message", payload=payload
        )
    if tool_name == MARK_STATE:
        new_state = tool_input["new_state"]
        reason = tool_input.get("reason", "")
        terminal = new_state in TERMINAL_RUN_TARGET_STATES
        return {"accepted": True, "new_state": new_state}, WriteDescriptor(
            kind="state_change", target_state=new_state, terminal=terminal, reason=reason
        )
    raise UnknownToolError(f"unknown tool: {tool_name!r}")


__all__ = [
    "APPEND_EVENT",
    "GET_INCIDENT",
    "MARK_STATE",
    "PROPOSE_DIAGNOSIS",
    "PROPOSE_REMEDIATION",
    "SEARCH_MEMORY",
    "TERMINAL_RUN_TARGET_STATES",
    "TOOL_SPECS",
    "UnknownToolError",
    "WriteDescriptor",
    "execute_tool",
]
