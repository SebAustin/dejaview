"""Renders each beat's `evidence.py` dataclass as legible, wide-terminal-friendly text.

Deliberately separate from `beats_*.py` (pure evidence collection) and `pacing.py` (sleeping/
banners) — this module only ever formats data it's handed, never queries the database or
sleeps, so a caller could swap in a different renderer without touching collection logic.
"""

from __future__ import annotations

import textwrap

from scripts.demo_video.evidence import (
    BaselineEvidence,
    LoopClosesEvidence,
    MemoryBeforeEvidence,
    NewIncidentEvidence,
    RecallEvidence,
    RemediationEvidence,
    ResumabilityEvidence,
    VectorIndexEvidence,
)
from scripts.demo_video.pacing import BANNER_WIDTH

_YES_NO = {True: "yes", False: "no"}
_WRAP_WIDTH = BANNER_WIDTH - 4


def _wrapped(label: str, text: str) -> str:
    body = textwrap.fill(
        text,
        width=_WRAP_WIDTH,
        initial_indent="  ",
        subsequent_indent="  ",
        replace_whitespace=True,
    )
    return f"{label}:\n{body}"


def print_memory_before(evidence: MemoryBeforeEvidence) -> None:
    print(f"seed:                {evidence.seed}")
    print(f"incidents seeded:    {evidence.total_incidents}")
    print(f"memories seeded:     {evidence.total_memories}")
    print(f"already resolved:    {evidence.resolved_incidents}")
    print(f"anchor incident:     {evidence.anchor_incident_id}")
    print()
    print(f"example past resolutions ({len(evidence.examples)}):")
    for example in evidence.examples:
        anchor_tag = "  [SC-1 anchor]" if example.is_anchor else ""
        print(f"  - [{example.days_ago}d ago] {example.service}: {example.title}{anchor_tag}")
        print(f"      fix: {example.resolution_text[:140]}")


def print_vector_index(evidence: VectorIndexEvidence) -> None:
    print(f'query: "{evidence.query_text[:100]}"')
    print()
    print("EXPLAIN dejaview.memories recall query:")
    for line in evidence.explain_plan.splitlines():
        print(f"  {line}")
    print()
    uses_index = _YES_NO[evidence.uses_vector_index]
    is_full_scan = _YES_NO[evidence.is_full_scan]
    print(f"uses vector search index (memories_embedding_cos_idx): {uses_index}")
    print(f"full table scan:                                       {is_full_scan}")


def print_new_incident(evidence: NewIncidentEvidence) -> None:
    print(f"incident id:    {evidence.incident_id}")
    print(f"agent run id:   {evidence.run_id}")
    print(f"initial state:  {evidence.state}")


def print_recall(evidence: RecallEvidence) -> None:
    latency = (
        f"{evidence.recall_latency_ms:.3f}ms" if evidence.recall_latency_ms is not None else "n/a"
    )
    print(f"agent run id:        {evidence.run_id}")
    print(f"recall latency:      {latency}")
    print(f"top match memory id: {evidence.top_match_id}")
    print(f"similarity:          {evidence.top_match_similarity:.4f}")
    was_cited = str(evidence.top_match_id) in evidence.diagnosis_cited_memory_ids
    print(f"cited in diagnosis:  {_YES_NO[was_cited]}")
    print()
    print(_wrapped("diagnosis", evidence.diagnosis_text))
    print()
    print("linkage proof — does the cited memory really point at the RESOLVED prior incident?")
    print(f"  SQL: {evidence.linkage_sql.strip()}")
    print(f"  params: (memory_id={evidence.top_match_id},)")
    print(
        f"  result: source_incident_id={evidence.linkage_source_incident_id}, "
        f"state={evidence.linkage_source_incident_state!r}"
    )
    is_precedent = _YES_NO[evidence.citation_is_resolved_precedent]
    print(f"  citation is the resolved precedent: {is_precedent}")


def print_remediation(evidence: RemediationEvidence) -> None:
    print(_wrapped("proposed remediation (new incident)", evidence.proposed_remediation_text))
    print()
    if evidence.historical_resolution_text is not None:
        print(
            _wrapped("historical resolution (prior incident)", evidence.historical_resolution_text)
        )
    else:
        print("historical resolution (prior incident): none on file")
    print()
    print(f"proposed fix quotes the historical fix: {_YES_NO[evidence.quotes_historical_fix]}")


def print_baseline(evidence: BaselineEvidence) -> None:
    print(evidence.formatted_table)


def print_resumability(evidence: ResumabilityEvidence) -> None:
    print(f"incident id:              {evidence.incident_id}")
    print(f"agent run id:             {evidence.run_id}")
    print()
    print("--- first invocation (killed mid-flight) ---")
    crashed = _YES_NO[evidence.crashed_as_expected]
    print(f"crashed as scripted after step {evidence.crash_after_step}: {crashed}")
    print(f"checkpointed steps before crash: {evidence.steps_before_crash}")
    print(f"model calls made before crash:   {evidence.llm_calls_before_crash}")
    print()
    print("--- second invocation (fresh holder, resumed from CockroachDB alone) ---")
    print(f"checkpointed steps after resume: {evidence.steps_after_resume}")
    print(f"model calls total (no replay):   {evidence.llm_calls_total}")
    print(
        f"diagnosis events recorded:       {evidence.diagnosis_event_count} (must be 1, no dupes)"
    )
    print(
        f"remediation events recorded:     {evidence.remediation_event_count} (must be 1, no dupes)"
    )
    print(f"zero duplicate side-effects:     {_YES_NO[evidence.no_duplicate_side_effects]}")
    print(f"run completed:                   {_YES_NO[evidence.resumed_successfully]}")
    print(f"final incident state:            {evidence.final_incident_state}")
    print()
    print(_wrapped("what this beat actually demonstrates", evidence.method_note))


def print_loop_closes(evidence: LoopClosesEvidence) -> None:
    print(f"incident id:       {evidence.incident_id}")
    print(_wrapped("resolution notes", evidence.resolution_text))
    print()
    print(f"new memory id:     {evidence.new_memory_id}")
    print(f"memory linked:     {_YES_NO[evidence.memory_linked]}")
    print(f"immediately recallable: {_YES_NO[evidence.newly_recallable]}")
    if evidence.recall_similarity is not None:
        print(f"recall similarity (self-match): {evidence.recall_similarity:.4f}")


__all__ = [
    "print_baseline",
    "print_loop_closes",
    "print_memory_before",
    "print_new_incident",
    "print_recall",
    "print_remediation",
    "print_resumability",
    "print_vector_index",
]
