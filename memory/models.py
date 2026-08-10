"""Typed row models returned by the memory-layer store modules.

Plain frozen dataclasses (immutable, per coding-style rules) — not an ORM. Each store
function maps a `psycopg` row tuple to one of these so callers (agent loop, API handlers,
tests) get typed attribute access instead of positional tuple indexing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID


@dataclass(frozen=True, slots=True)
class Incident:
    """A row from `dejaview.incidents`."""

    id: UUID
    service: str
    severity: str
    title: str
    description: str
    state: str
    metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class IncidentEvent:
    """A row from `dejaview.incident_events` (append-only timeline, FR-5)."""

    id: UUID
    incident_id: UUID
    run_id: UUID | None
    step_index: int | None
    ordinal: int
    seq: int
    event_type: str
    payload: dict[str, Any]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class MemoryMatch:
    """A `dejaview.memories` row joined with its cosine similarity to a query embedding."""

    id: UUID
    kind: str
    source_incident_id: UUID | None
    content: str
    metadata: dict[str, Any]
    similarity: float
    created_at: datetime


@dataclass(frozen=True, slots=True)
class LinkedMemory:
    """A `dejaview.memories` row fetched by `source_incident_id` linkage rather than by
    vector similarity — the procedural sibling of an episodic memory `vector_store.recall`
    matched (or vice versa). Deliberately carries no `similarity` field of its own: a memory
    reached by a join has no meaningful cosine distance to the query, and fabricating one
    would misrepresent how it was actually found (see `agent.tools._search_memory`, which
    labels these `retrieved_via: "linked_to_match"` and copies the linking match's score
    explicitly rather than inventing a fresh one).
    """

    id: UUID
    kind: str
    source_incident_id: UUID | None
    content: str
    metadata: dict[str, Any]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Resolution:
    """A row from `dejaview.resolutions`."""

    id: UUID
    incident_id: UUID
    resolution_text: str
    resolved_by: str
    memory_id: UUID | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class AgentRun:
    """A row from `dejaview.agent_runs` (also the concurrency lease, PLAN.md §4.3)."""

    id: UUID
    incident_id: UUID
    status: str
    step_index: int
    locked_by: str | None
    locked_until: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class AgentRunStep:
    """A row from `dejaview.agent_run_steps` (per-step checkpoint, FR-7)."""

    run_id: UUID
    step_index: int
    model_input: dict[str, Any]
    model_output: dict[str, Any]
    tool_name: str | None
    # A dict for a single tool call, or a list when a turn made multiple tool calls at once.
    tool_input: dict[str, Any] | list[Any] | None
    tool_result: dict[str, Any] | list[Any] | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ApiUsage:
    """A row from `dejaview.api_usage` (per-key daily invocation ceiling, §9)."""

    api_key_hash: str
    day: date
    count: int
