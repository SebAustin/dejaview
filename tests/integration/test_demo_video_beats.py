"""Integration tests for `scripts/demo_video`'s pure evidence-collection helpers — NOT the
pacing/printing (no banners, no sleeps, nothing here touches a terminal). Each beat function
is exercised directly against a real local CockroachDB, the same way `chaos/demo_scenario.py`
and `chaos/baseline.py` already are.
"""

from __future__ import annotations

import psycopg
import pytest

from agent.config import SIMILARITY_THRESHOLD
from chaos.demo_scenario import INCIDENT_B
from chaos.seed import DEFAULT_SEED, seed_database
from scripts.demo_video import beats_incident, beats_memory, beats_resilience

pytestmark = pytest.mark.integration

_API_KEY = "demo-video-test-key"
_CORPUS_SIZE = 6


@pytest.fixture(autouse=True)
def _configure_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    import api.auth as auth_module

    monkeypatch.setattr(auth_module.config, "API_KEY", _API_KEY)


# --- B1 / B2 ---------------------------------------------------------------------------------


def test_collect_memory_before_reports_seeded_counts_and_examples(
    db_conn: psycopg.Connection,
) -> None:
    evidence = beats_memory.collect_memory_before(
        db_conn, seed=DEFAULT_SEED, corpus_size=_CORPUS_SIZE
    )

    assert evidence.seed == DEFAULT_SEED
    assert evidence.total_incidents == _CORPUS_SIZE
    assert evidence.total_memories == _CORPUS_SIZE * 2  # one episodic + one procedural each
    assert evidence.resolved_incidents == _CORPUS_SIZE
    assert evidence.examples
    assert evidence.examples[0].is_anchor is True
    assert evidence.examples[0].incident_id == evidence.anchor_incident_id


def test_collect_memory_before_is_idempotent_across_repeated_calls(
    db_conn: psycopg.Connection,
) -> None:
    """Re-running B1 against the same database (a re-recorded take) must not accumulate
    duplicate corpora — mirrors `chaos.seed.seed_database`'s own idempotency guarantee."""
    first = beats_memory.collect_memory_before(db_conn, seed=DEFAULT_SEED, corpus_size=_CORPUS_SIZE)
    second = beats_memory.collect_memory_before(
        db_conn, seed=DEFAULT_SEED, corpus_size=_CORPUS_SIZE
    )

    assert second.total_incidents == first.total_incidents
    assert second.total_memories == first.total_memories


def test_collect_vector_index_proof_shows_real_index_scan_not_full_scan(
    db_conn: psycopg.Connection,
) -> None:
    seed_database(db_conn, seed=DEFAULT_SEED, corpus_size=_CORPUS_SIZE)

    evidence = beats_memory.collect_vector_index_proof(db_conn, query_text=INCIDENT_B.description)

    assert evidence.uses_vector_index is True
    assert evidence.is_full_scan is False
    assert "memories_embedding_cos_idx" in evidence.explain_plan


# --- B3 / B4 / B5 ------------------------------------------------------------------------------


def _fire_and_triage(db_conn: psycopg.Connection):
    summaries = seed_database(db_conn, seed=DEFAULT_SEED, corpus_size=_CORPUS_SIZE)
    anchor = next(s for s in summaries if s.is_anchor)

    new_incident = beats_incident.collect_new_incident(db_conn, api_key=_API_KEY)
    triage = beats_incident.run_triage(
        db_conn,
        incident_id=new_incident.incident_id,
        run_id=new_incident.run_id,
        incident_a_id=anchor.incident_id,
    )
    return anchor, new_incident, triage


def test_collect_new_incident_fires_through_the_real_ingest_api(
    db_conn: psycopg.Connection,
) -> None:
    seed_database(db_conn, seed=DEFAULT_SEED, corpus_size=_CORPUS_SIZE)

    evidence = beats_incident.collect_new_incident(db_conn, api_key=_API_KEY)

    assert evidence.state == "open"
    assert evidence.incident_id is not None
    assert evidence.run_id is not None


def test_collect_recall_proves_the_citation_is_the_resolved_precedent(
    db_conn: psycopg.Connection,
) -> None:
    anchor, _new_incident, triage = _fire_and_triage(db_conn)

    evidence = beats_incident.collect_recall(db_conn, triage)

    assert evidence.top_match_similarity >= SIMILARITY_THRESHOLD
    assert evidence.recall_latency_ms is not None
    assert evidence.linkage_source_incident_id == anchor.incident_id
    assert evidence.linkage_source_incident_state == "resolved"
    assert evidence.citation_is_resolved_precedent is True


def test_collect_remediation_shows_the_proposed_fix_quotes_the_historical_one(
    db_conn: psycopg.Connection,
) -> None:
    _anchor, _new_incident, triage = _fire_and_triage(db_conn)

    evidence = beats_incident.collect_remediation(db_conn, triage)

    assert evidence.historical_resolution_text is not None
    assert evidence.quotes_historical_fix is True
    assert evidence.historical_resolution_text in evidence.proposed_remediation_text


# --- B6 / B7 / B8 ------------------------------------------------------------------------------


def test_collect_baseline_shows_memory_arm_cites_and_no_memory_arm_does_not(
    db_conn: psycopg.Connection,
) -> None:
    seed_database(db_conn, seed=DEFAULT_SEED, corpus_size=_CORPUS_SIZE)

    evidence = beats_resilience.collect_baseline(db_conn, api_key=_API_KEY)

    assert evidence.memory_arm_cited_precedent is True
    assert evidence.no_memory_arm_cited_nothing is True
    assert evidence.comparison["memory_arm"]["cited_prior_incident"] is True
    assert evidence.comparison["no_memory_arm"]["cited_prior_incident"] is False


def test_collect_resumability_shows_crash_then_clean_resume_with_no_duplicates(
    db_conn: psycopg.Connection,
) -> None:
    evidence = beats_resilience.collect_resumability(db_conn, holder_prefix="test-resumability")

    assert evidence.crashed_as_expected is True
    assert evidence.steps_before_crash == [0, 1]
    assert evidence.llm_calls_before_crash == evidence.crash_after_step + 1
    assert evidence.steps_after_resume == [0, 1, 2, 3]
    assert evidence.diagnosis_event_count == 1
    assert evidence.remediation_event_count == 1
    assert evidence.no_duplicate_side_effects is True
    assert evidence.resumed_successfully is True
    assert evidence.final_incident_state == "awaiting_human"
    assert evidence.method_note  # honest, non-empty explanation of what was actually done


def test_collect_loop_closes_shows_new_memory_is_immediately_recallable(
    db_conn: psycopg.Connection,
) -> None:
    _anchor, new_incident, _triage = _fire_and_triage(db_conn)
    resolution_text = "Distinctive one-off resolution text used only by this recall test."

    evidence = beats_resilience.collect_loop_closes(
        db_conn,
        incident_id=new_incident.incident_id,
        api_key=_API_KEY,
        resolution_text=resolution_text,
    )

    assert evidence.new_memory_id is not None
    assert evidence.memory_linked is True
    assert evidence.newly_recallable is True
    assert evidence.recall_similarity is not None
    assert evidence.recall_similarity > SIMILARITY_THRESHOLD
