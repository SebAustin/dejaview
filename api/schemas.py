"""Pydantic request schemas — every API boundary validates against one of these before
touching SQL or an LLM prompt (NFR-3). Malformed input never reaches `memory/` or `agent/`.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Severity = Literal["sev1", "sev2", "sev3", "sev4"]


class IncidentCreateRequest(BaseModel):
    """`POST /incidents` body (FR-1)."""

    service: str = Field(min_length=1, max_length=200)
    severity: Severity
    title: str = Field(min_length=1, max_length=500)
    description: str = Field(min_length=1, max_length=10_000)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ResolveRequest(BaseModel):
    """`POST /incidents/{id}/resolve` body (FR-12, human resolution -> FR-6)."""

    resolution_text: str = Field(min_length=1, max_length=10_000)


class AcknowledgeRequest(BaseModel):
    """`POST /incidents/{id}/acknowledge` body — a lightweight human audit-trail entry
    (not in PLAN.md's original endpoint table; added per coordinator direction as a human
    action distinct from resolve). Does not transition incident state.
    """

    note: str | None = Field(default=None, max_length=2_000)


class AbandonRequest(BaseModel):
    """`POST /incidents/{id}/abandon` body (H5, docs/COCKROACHDB_REVIEW.md robustness
    review) — a human's escape hatch for a run wedged by an agent-loop bug or an abandoned
    triage. Force-transitions ANY non-terminal incident to `stale`.
    """

    reason: str | None = Field(default=None, max_length=2_000)


__all__ = [
    "AbandonRequest",
    "AcknowledgeRequest",
    "IncidentCreateRequest",
    "ResolveRequest",
    "Severity",
]
