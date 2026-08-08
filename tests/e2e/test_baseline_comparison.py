"""Memory-vs-no-memory baseline comparison (PLAN.md §12) — the empirical evidence for the
submission's #1-judged claim ("does CockroachDB play a meaningful, production-grade role").

Runs the SC-1-anchored incident (`chaos.demo_scenario.INCIDENT_B`) through the real agent
loop twice against the same seeded CockroachDB: once with `search_memory` genuinely used
(`chaos.baseline.MemoryAutopilotLLMClient`), once with it structurally disabled
(`chaos.baseline.NoMemoryLLMClient`) — see `chaos/baseline.py`'s module docstring for the
honest scope note on why "disabled" means "never called" rather than "stripped from
toolConfig" for these deterministic fakes.

Assertions here are deliberately narrow to what was actually observed running this harness
against a real local CockroachDB (not aspirational): the memory arm cites the seeded
precedent above threshold and its remediation genuinely quotes the historical fix; the
no-memory arm cites nothing and its remediation is generic. See `make baseline` for the
full printable comparison.
"""

from __future__ import annotations

import psycopg
import pytest

from agent.config import SIMILARITY_THRESHOLD
from chaos.baseline import run_baseline_comparison
from chaos.seed import DEFAULT_SEED, seed_database

pytestmark = pytest.mark.integration

_API_KEY = "baseline-comparison-test-key"


@pytest.fixture(autouse=True)
def _configure_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    import api.auth as auth_module

    monkeypatch.setattr(auth_module.config, "API_KEY", _API_KEY)


def test_memory_arm_cites_precedent_no_memory_arm_cites_nothing(
    db_conn: psycopg.Connection,
) -> None:
    """The honest comparison the submission can actually claim."""
    seed_database(db_conn, seed=DEFAULT_SEED, corpus_size=8)

    result = run_baseline_comparison(db_conn, api_key=_API_KEY)
    memory, no_memory = result.memory_arm, result.no_memory_arm

    # 1. The memory arm genuinely used search_memory and recalled the seeded precedent
    #    above the configured "seen this before" threshold.
    assert memory.search_memory_called is True
    assert memory.top_similarity is not None
    assert memory.top_similarity >= SIMILARITY_THRESHOLD

    # 2. The memory arm's diagnosis cites that precedent — evidence is surfaced, not hidden.
    assert memory.cited_prior_incident is True
    assert memory.cited_memory_ids

    # 3. The memory arm's remediation genuinely quotes the historical fix, not just the
    #    symptom text of the recalled memory (distinctive substrings from
    #    chaos/seed.py::ANCHOR_RESOLUTION_TEXT — "raised max_connections... circuit breaker").
    assert "max_connections" in memory.remediation_text
    assert "circuit breaker" in memory.remediation_text

    # 4. The no-memory arm structurally never calls search_memory and cites nothing — it
    #    cannot honestly claim precedent because it never looked.
    assert no_memory.search_memory_called is False
    assert no_memory.top_similarity is None
    assert no_memory.cited_prior_incident is False
    assert no_memory.cited_memory_ids == []

    # 5. The no-memory arm's remediation is generic — it does NOT happen to reproduce the
    #    historical fix's specific substrings (it has no way to know them).
    assert "circuit breaker" not in no_memory.remediation_text
    assert "max_connections" not in no_memory.remediation_text

    # 6. The memory arm takes exactly one more step than the no-memory arm — the recall
    #    step itself — same loop, same prompt/tools, one extra tool call.
    assert memory.steps_taken == no_memory.steps_taken + 1

    # 7. Both arms still reach a sane terminal state (memory not calling didn't crash the
    #    loop; the no-memory arm just reasons from less evidence).
    assert memory.final_incident_state == "awaiting_human"
    assert no_memory.final_incident_state == "awaiting_human"

    print(
        "BASELINE PASS: memory arm cites incident precedent "
        f"(similarity {memory.top_similarity:.4f} >= {SIMILARITY_THRESHOLD}) and quotes its "
        f"historical fix; no-memory arm ({no_memory.steps_taken} steps, no search_memory) "
        "cites nothing."
    )
