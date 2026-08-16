"""Pure evidence-collection for B3 (a new incident arrives), B4 (the agent recalls), and B5
(the fix it proposes is the fix that worked).

All three share one real agent run — `collect_new_incident` fires it, `collect_recall` and
`collect_remediation` both read back the SAME run's checkpointed steps (never re-run the
loop), so the numbers B4/B5 print are exactly what B3's run actually produced.
"""

from __future__ import annotations

from uuid import UUID

import psycopg

from chaos.demo_scenario import DemoScenarioResult, post_incident_b, run_scripted_recall
from memory import resolution_store, run_step_store
from scripts.demo_video.evidence import NewIncidentEvidence, RecallEvidence, RemediationEvidence

#: Proves the cited memory's `source_incident_id` really is the resolved prior incident
#: (B4's "print the SQL that proves the linkage, and its result") — a plain join, not a
#: second vector search.
_LINKAGE_SQL = (
    "SELECT m.source_incident_id, i.state "
    "FROM dejaview.memories AS m JOIN dejaview.incidents AS i ON i.id = m.source_incident_id "
    "WHERE m.id = %s"
)


def collect_new_incident(conn: psycopg.Connection, *, api_key: str) -> NewIncidentEvidence:
    """B3: fire the SC-1 incident through the real ingest API and report its id/state."""
    ingest_result = post_incident_b(conn, api_key=api_key)
    return NewIncidentEvidence(
        incident_id=ingest_result.incident_id,
        run_id=ingest_result.run_id,
        state=ingest_result.state,
    )


def run_triage(
    conn: psycopg.Connection,
    *,
    incident_id: UUID,
    run_id: UUID,
    incident_a_id: UUID,
    holder: str = "demo-video",
) -> DemoScenarioResult:
    """Drive the real agent loop for the incident B3 already posted (`incident_id`/`run_id`
    from that same `NewIncidentEvidence`). Returns the full scenario result;
    `collect_recall`/`collect_remediation` both read from it plus the checkpointed steps, so
    calling this exactly once is what keeps B4/B5 honest about "the SAME run", not two
    separately-scripted ones.
    """
    from chaos.client import IngestResult

    # `run_scripted_recall` only reads `ingest_result.run_id`/`.incident_id` — reconstruct
    # the minimal shape rather than threading the original IngestResult through the runner.
    ingest_result = IngestResult(incident_id=incident_id, run_id=run_id, state="open")
    return run_scripted_recall(
        conn, ingest_result=ingest_result, incident_a_id=incident_a_id, holder=holder
    )


def collect_recall(conn: psycopg.Connection, result: DemoScenarioResult) -> RecallEvidence:
    """B4: recall latency, the top match, and the SQL proving its `source_incident_id` is
    genuinely the resolved prior incident — not asserted, queried."""
    steps = run_step_store.get_run_steps(conn, result.run_id)
    search_step = next(s for s in steps if "search_memory" in (s.tool_name or "").split(","))
    search_result = (
        search_step.tool_result
        if isinstance(search_step.tool_result, dict)
        else search_step.tool_result[0]
    )
    recall_latency_ms = search_result.get("recall_latency_ms")

    with conn.cursor() as cur:
        cur.execute(_LINKAGE_SQL, (result.top_match_id,))
        row = cur.fetchone()
    source_incident_id, source_state = row if row else (None, None)

    return RecallEvidence(
        run_id=result.run_id,
        recall_latency_ms=recall_latency_ms,
        top_match_id=result.top_match_id,
        top_match_similarity=result.top_match_similarity,
        diagnosis_text=result.diagnosis_text,
        diagnosis_cited_memory_ids=result.diagnosis_cited_memory_ids,
        linkage_sql=_LINKAGE_SQL,
        linkage_source_incident_id=source_incident_id,
        linkage_source_incident_state=source_state,
        citation_is_resolved_precedent=(
            source_incident_id == result.incident_a_id and source_state == "resolved"
        ),
    )


def collect_remediation(
    conn: psycopg.Connection, result: DemoScenarioResult
) -> RemediationEvidence:
    """B5: the proposed remediation next to the historical resolution text it's grounded
    in — `quotes_historical_fix` is a real substring check, not an assumption."""
    resolutions = resolution_store.get_resolutions_for_incident(conn, result.incident_a_id)
    historical_text = resolutions[-1].resolution_text if resolutions else None
    quotes = bool(historical_text) and historical_text in result.remediation_text
    return RemediationEvidence(
        proposed_remediation_text=result.remediation_text,
        historical_resolution_text=historical_text,
        quotes_historical_fix=quotes,
    )


__all__ = ["collect_new_incident", "collect_recall", "collect_remediation", "run_triage"]
