"""Typed, JSON-serializable evidence captured by each `make demo-video` beat (B1-B8).

Plain frozen dataclasses (immutable, per coding-style rules), never printed or slept on in
this module — `scripts/demo_video/beats.py` fills these in from real database/loop state,
`scripts/demo_video/printing.py` renders them for the terminal, and `--json-out` dumps
`DemoVideoEvidence.to_dict()` verbatim so the video script / Devpost writeup can quote real
numbers instead of remembered ones.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID


def _jsonable(value: Any) -> Any:
    """Recursively convert `UUID`s (the only non-JSON-native type these dataclasses hold)
    to strings — everything else `dataclasses.asdict` already produces is JSON-native."""
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    return value


@dataclass(frozen=True, slots=True)
class ExampleResolution:
    """One seeded past resolution, printed in B1 as "the agent has a history"."""

    incident_id: UUID
    service: str
    title: str
    resolution_text: str
    days_ago: int
    is_anchor: bool


@dataclass(frozen=True, slots=True)
class MemoryBeforeEvidence:
    """B1 — the seeded corpus size + a few example past resolutions."""

    seed: int
    total_incidents: int
    total_memories: int
    resolved_incidents: int
    anchor_incident_id: UUID
    examples: list[ExampleResolution]


@dataclass(frozen=True, slots=True)
class VectorIndexEvidence:
    """B2 — the real `EXPLAIN` for the recall query (SC-2's single most important proof)."""

    query_text: str
    explain_plan: str
    uses_vector_index: bool
    is_full_scan: bool


@dataclass(frozen=True, slots=True)
class NewIncidentEvidence:
    """B3 — the SC-1 incident, fired through the real ingest API."""

    incident_id: UUID
    run_id: UUID
    state: str


@dataclass(frozen=True, slots=True)
class RecallEvidence:
    """B4 — the agent's recall: latency, top match, and the SQL proving the cited memory's
    `source_incident_id` really is the resolved prior incident."""

    run_id: UUID
    recall_latency_ms: float | None
    top_match_id: UUID
    top_match_similarity: float
    diagnosis_text: str
    diagnosis_cited_memory_ids: list[str]
    linkage_sql: str
    linkage_source_incident_id: UUID | None
    linkage_source_incident_state: str | None
    citation_is_resolved_precedent: bool


@dataclass(frozen=True, slots=True)
class RemediationEvidence:
    """B5 — the proposed fix next to the historical resolution text it's grounded in."""

    proposed_remediation_text: str
    historical_resolution_text: str | None
    quotes_historical_fix: bool


@dataclass(frozen=True, slots=True)
class BaselineEvidence:
    """B6 — the memory-vs-no-memory comparison table (`chaos.baseline`)."""

    comparison: dict[str, Any]
    formatted_table: str
    memory_arm_cited_precedent: bool
    no_memory_arm_cited_nothing: bool


@dataclass(frozen=True, slots=True)
class ResumabilityEvidence:
    """B7 — kill mid-flight, resume from checkpoint, zero duplicate side-effects."""

    incident_id: UUID
    run_id: UUID
    crashed_as_expected: bool
    crash_after_step: int
    steps_before_crash: list[int]
    llm_calls_before_crash: int
    steps_after_resume: list[int]
    llm_calls_total: int
    diagnosis_event_count: int
    remediation_event_count: int
    resumed_successfully: bool
    final_incident_state: str | None
    no_duplicate_side_effects: bool
    method_note: str


@dataclass(frozen=True, slots=True)
class LoopClosesEvidence:
    """B8 — resolving the incident creates a new memory that's immediately recallable."""

    incident_id: UUID
    resolution_text: str
    new_memory_id: UUID | None
    memory_linked: bool
    newly_recallable: bool
    recall_similarity: float | None


@dataclass(frozen=True, slots=True)
class DemoVideoEvidence:
    """Everything every beat captured, in beat order — the `--json-out` payload."""

    seed: int
    b1_memory_before: MemoryBeforeEvidence | None = None
    b2_vector_index: VectorIndexEvidence | None = None
    b3_new_incident: NewIncidentEvidence | None = None
    b4_recall: RecallEvidence | None = None
    b5_remediation: RemediationEvidence | None = None
    b6_baseline: BaselineEvidence | None = None
    b7_resumability: ResumabilityEvidence | None = None
    b8_loop_closes: LoopClosesEvidence | None = None
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(asdict(self))

    def write_json(self, path: str) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2) + "\n")


__all__ = [
    "BaselineEvidence",
    "DemoVideoEvidence",
    "ExampleResolution",
    "LoopClosesEvidence",
    "MemoryBeforeEvidence",
    "NewIncidentEvidence",
    "RecallEvidence",
    "RemediationEvidence",
    "ResumabilityEvidence",
    "VectorIndexEvidence",
]
