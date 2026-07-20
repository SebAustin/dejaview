"""SC-1 — the money-shot E2E demo scenario (PLAN.md §7 M5, REQUIREMENTS §5 SC-1).

Seeds a believable corpus (`chaos/seed.py`, including the load-bearing checkout-api
connection-pool-exhaustion precedent "incident A", already RESOLVED per FR-12/FR-6), fires a
similarly-worded new incident "B" through the REAL ingest API path (`chaos/demo_scenario.py`
-> `api.router.route`), drives the real agent loop against the real memory layer, and asserts
the agent's response cites A with similarity >= the configured threshold and that its
remediation genuinely references A's historical fix text — pass/fail (exit 0/1), not
observational, exactly as PLAN.md's M5 verification command requires.
"""

from __future__ import annotations

import json
from uuid import UUID

import psycopg
import pytest

from agent.config import SIMILARITY_THRESHOLD
from api.router import route
from chaos.demo_scenario import run_demo_scenario
from chaos.seed import DEFAULT_SEED, seed_database
from memory import incident_store

pytestmark = pytest.mark.integration

_API_KEY = "demo-scenario-test-key"


@pytest.fixture(autouse=True)
def _configure_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    import api.auth as auth_module

    monkeypatch.setattr(auth_module.config, "API_KEY", _API_KEY)


def _get(path: str) -> dict:
    return {
        "requestContext": {"http": {"method": "GET"}},
        "rawPath": path,
        "headers": {"x-api-key": _API_KEY},
    }


def _memory_ids_for_incident(conn: psycopg.Connection, incident_id: UUID) -> list[UUID]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM dejaview.memories WHERE source_incident_id = %s", (incident_id,)
        )
        return [row[0] for row in cur.fetchall()]


def test_resolve_a_fire_similar_b_agent_cites_a_above_threshold(
    db_conn: psycopg.Connection,
) -> None:
    """The SC-1 story, driven end to end: API -> agent loop -> memory layer -> real CRDB."""
    summaries = seed_database(db_conn, seed=DEFAULT_SEED, corpus_size=8)
    anchor = next(s for s in summaries if s.is_anchor)

    result = run_demo_scenario(db_conn, api_key=_API_KEY, incident_a_id=anchor.incident_id)

    # 1. The agent's recall cites A with similarity >= the configured threshold.
    assert result.top_match_similarity >= SIMILARITY_THRESHOLD, (
        f"cited similarity {result.top_match_similarity} is below threshold "
        f"{SIMILARITY_THRESHOLD} — the agent could not honestly claim precedent"
    )
    assert str(result.top_match_id) in result.diagnosis_cited_memory_ids

    # 2. That citation is genuinely incident A, not some other seeded memory.
    assert result.top_match_id in _memory_ids_for_incident(db_conn, anchor.incident_id)

    # 3. The remediation references A's ACTUAL historical fix (not just the symptom text) —
    # distinctive substrings from chaos/seed.py::ANCHOR_RESOLUTION_TEXT.
    assert "max_connections" in result.remediation_text
    assert "circuit breaker" in result.remediation_text

    # 4. The run reached a sane terminal state (ready for human confirm — PLAN.md §4.1).
    assert result.final_incident_state == "awaiting_human"
    incident_b = incident_store.get_incident(db_conn, result.incident_b_id)
    assert incident_b.state == "awaiting_human"

    # 5. The SAME citation is visible through the full stack's read path (FR-9) — a judge
    # loading the dashboard sees exactly what the assertions above already proved.
    detail_event = _get(f"/incidents/{result.incident_b_id}")
    response = route(detail_event, conn=db_conn, agent_invoker=None, llm_client=None)
    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["diagnosis"] is not None
    assert str(result.top_match_id) in body["diagnosis"]["cited_memory_ids"]
    assert body["memory_matches"]
    assert body["memory_matches"][0]["similarity"] >= SIMILARITY_THRESHOLD

    print(
        f"SC-1 PASS: incident B ({result.incident_b_id}) cites incident A precedent "
        f"({result.top_match_id}) with similarity {result.top_match_similarity:.4f} "
        f">= threshold {SIMILARITY_THRESHOLD}"
    )
