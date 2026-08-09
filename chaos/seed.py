"""Seed script (FR-11): populates a believable ~14-day corpus of past RESOLVED incidents
plus their embedded resolutions, so vector recall has real matches from the very first demo
run — before any live incident is ever fired.

Includes one specific, load-bearing seed — `ANCHOR_INCIDENT` / `ANCHOR_RESOLUTION_TEXT`, the
checkout-api database-connection-pool-exhaustion incident — which is exactly what the SC-1
demo scenario (`chaos/demo_scenario.py`, `tests/e2e/test_demo_scenario.py`) recalls when a
similarly-worded incident B is fired. Every OTHER seeded incident exists to make the corpus
feel real (a judge browsing the dashboard should see a plausible incident history), not to be
specifically recalled by name.

Embeds via the deterministic fake (`agent.fake_client.fake_embed`) by default, so seeding is
free, offline, and reproducible. Set `AWS_LIVE=1` to embed via real Titan instead — Titan
access is verified working (PLAN.md §11); Claude/Anthropic access is NOT required to seed.

**Idempotent by default.** `seed_database` tags every incident it creates with a private
metadata marker and, by default (`reset_existing=True`), first removes any corpus a PRIOR
call already inserted before seeding fresh (`_reset_seed_corpus`). Repeated calls against the
SAME already-migrated database therefore replace the corpus 1:1 rather than accumulating
duplicate near-identical incidents — duplicates were observed (while building
`chaos/baseline.py`) to push a memory's true procedural fix out of a `search_memory` top-k
recall window, degrading the memory arm's remediation to quoting the symptom instead of the
historical fix.
"""

from __future__ import annotations

import argparse
import os
import random
import sys
from dataclasses import dataclass
from uuid import UUID

import psycopg

from chaos.scenarios import SCENARIOS, ChaosIncident
from memory import connection as connection_module
from memory import incident_store, resolution_store, vector_store
from memory.logging_config import get_logger
from memory.retry import run_in_txn

logger = get_logger(__name__)

#: Today's date as the default deterministic seed — fixed, memorable, reproducible.
DEFAULT_SEED = 20260720
DEFAULT_CORPUS_SIZE = 12
MAX_HISTORY_DAYS = 14
ANCHOR_DAYS_AGO = 9

#: Private metadata marker `_seed_one` stamps on every incident it creates, so a later
#: `seed_database` call can find and remove ITS OWN prior corpus (`_reset_seed_corpus`)
#: without touching incidents a human or the agent created through the real ingest path.
_SEED_MARKER_KEY = "seeded_by"
_SEED_MARKER_VALUE = "chaos.seed.seed_database"

# The load-bearing anchor: this exact wording is what `chaos/demo_scenario.py`'s "incident
# B" is worded to closely match (validated in tests/unit/test_fake_client.py's similarity
# test — ~0.94 cosine under the deterministic fake for this pairing style).
ANCHOR_INCIDENT = ChaosIncident(
    service="checkout-api",
    severity="sev2",
    title="checkout-api database connection pool exhausted",
    description=(
        "Database connection pool exhausted on checkout-api: max_connections limit of 100 "
        "reached, requests timing out, latency spiking. p99 latency up 8x in the last 10 "
        "minutes."
    ),
    metadata={"scenario": "db_connection_exhaustion"},
)
ANCHOR_RESOLUTION_TEXT = (
    "Raised max_connections from 100 to 400 on the checkout-api connection pool and added a "
    "circuit breaker with exponential backoff on the connection-acquire path so exhaustion "
    "fails fast instead of cascading. Root cause was a slow downstream query holding "
    "connections open under load."
)

_RESOLUTION_TEMPLATES: dict[str, str] = {
    "db_connection_exhaustion": (
        "Raised the connection pool's max_connections and added a circuit breaker with "
        "exponential backoff on the connection-acquire path."
    ),
    "memory_leak": (
        "Found an unbounded in-memory cache with no eviction policy; added an LRU cap and "
        "rolled a fixed build, resolving the steady heap growth."
    ),
    "cert_expiry": (
        "Renewed the TLS certificate and added a 30-day-before-expiry alert so this class of "
        "incident pages the on-call before it becomes an outage."
    ),
    "disk_space_exhaustion": (
        "Cleared old log segments and tightened the log-rotation policy; added a disk-usage "
        "alert at 85% so this doesn't page as an emergency again."
    ),
    "api_latency_spike": (
        "Traced the spike to a missing index on a hot query path introduced by a recent "
        "schema change; added the index and latency returned to baseline within minutes."
    ),
    "dependency_outage": (
        "Added a fallback path and a shorter circuit-breaker timeout for the upstream "
        "dependency so a single provider outage no longer cascades into user-facing errors."
    ),
}


@dataclass(frozen=True, slots=True)
class SeedIncident:
    incident: ChaosIncident
    resolution_text: str
    days_ago: int
    is_anchor: bool = False


@dataclass(frozen=True, slots=True)
class SeededSummary:
    """What `seed_database` reports back per incident, for the CLI/demo script to print."""

    incident_id: UUID
    service: str
    title: str
    days_ago: int
    is_anchor: bool


def _generate_corpus(*, seed: int, corpus_size: int) -> list[SeedIncident]:
    if corpus_size < 1:
        raise ValueError("corpus_size must be at least 1 (the anchor incident)")
    rng = random.Random(seed)
    scenario_names = list(SCENARIOS)
    seeds: list[SeedIncident] = [
        SeedIncident(
            incident=ANCHOR_INCIDENT,
            resolution_text=ANCHOR_RESOLUTION_TEXT,
            days_ago=ANCHOR_DAYS_AGO,
            is_anchor=True,
        )
    ]
    for _ in range(corpus_size - 1):
        scenario_name = rng.choice(scenario_names)
        incident = SCENARIOS[scenario_name](rng)
        seeds.append(
            SeedIncident(
                incident=incident,
                resolution_text=_RESOLUTION_TEMPLATES[scenario_name],
                days_ago=rng.randint(1, MAX_HISTORY_DAYS),
            )
        )
    return seeds


def _embed(text: str, *, live: bool) -> list[float]:
    if not live:
        from agent.fake_client import fake_embed

        return fake_embed(text)
    from agent.bedrock_client import BedrockLLMClient  # local import: avoid boto3 unless live

    return BedrockLLMClient().embed(text)


def _backdate(
    cur: psycopg.Cursor, *, incident_id: UUID, resolution_id: UUID, days_ago: int
) -> None:
    """Push an incident's/resolution's/its memories' timestamps into the past so the
    dashboard shows a believable history instead of everything created "now" (coordinator
    request: "the 14 days of history the demo needs").
    """
    cur.execute(
        "UPDATE dejaview.incidents SET created_at = now() - (%s * INTERVAL '1 day'), "
        "updated_at = now() - (%s * INTERVAL '1 day') WHERE id = %s",
        (days_ago, days_ago, incident_id),
    )
    cur.execute(
        "UPDATE dejaview.resolutions SET created_at = now() - (%s * INTERVAL '1 day') "
        "WHERE id = %s",
        (days_ago, resolution_id),
    )
    cur.execute(
        "UPDATE dejaview.memories SET created_at = now() - (%s * INTERVAL '1 day') "
        "WHERE source_incident_id = %s",
        (days_ago, incident_id),
    )


def _seed_one(
    conn: psycopg.Connection, seed_incident: SeedIncident, *, live_embeddings: bool
) -> SeededSummary:
    payload = seed_incident.incident
    incident = incident_store.create_incident(
        conn,
        service=payload.service,
        severity=payload.severity,
        title=payload.title,
        description=payload.description,
        # Tag with the seed marker (new dict — never mutate payload.metadata in place) so a
        # later seed_database call can find and reset exactly this corpus (_reset_seed_corpus).
        metadata={**payload.metadata, _SEED_MARKER_KEY: _SEED_MARKER_VALUE},
    )
    # Walk the real FR-4 state machine to `resolved` — seed data is honest history, not a
    # backdoor row (open -> diagnosing -> awaiting_human -> resolved).
    incident_store.update_incident_state(conn, incident.id, "diagnosing")
    incident_store.update_incident_state(conn, incident.id, "awaiting_human")
    incident_store.update_incident_state(conn, incident.id, "resolved")

    resolution = resolution_store.create_resolution(
        conn,
        incident_id=incident.id,
        resolution_text=seed_incident.resolution_text,
        resolved_by="human",
    )
    resolution_memory_id = vector_store.insert_memory(
        conn,
        kind="procedural",
        content=seed_incident.resolution_text,
        embedding=_embed(seed_incident.resolution_text, live=live_embeddings),
        source_incident_id=incident.id,
        metadata={"service": payload.service, "resolution_id": str(resolution.id)},
    )
    resolution_store.link_memory(conn, resolution.id, resolution_memory_id)

    # Also seed an EPISODIC memory of the incident's own symptom text (FR-3/FR-6 cover both
    # kinds), so recall can match on "what it looked like" as well as "what fixed it".
    vector_store.insert_memory(
        conn,
        kind="episodic",
        content=payload.description,
        embedding=_embed(payload.description, live=live_embeddings),
        source_incident_id=incident.id,
        metadata={"service": payload.service, "severity": payload.severity},
    )

    with conn.cursor() as cur:
        _backdate(
            cur,
            incident_id=incident.id,
            resolution_id=resolution.id,
            days_ago=seed_incident.days_ago,
        )
    conn.commit()

    logger.info(
        "seed_incident_created",
        incident_id=str(incident.id),
        service=payload.service,
        days_ago=seed_incident.days_ago,
        is_anchor=seed_incident.is_anchor,
    )
    return SeededSummary(
        incident_id=incident.id,
        service=payload.service,
        title=payload.title,
        days_ago=seed_incident.days_ago,
        is_anchor=seed_incident.is_anchor,
    )


def _reset_seed_corpus(conn: psycopg.Connection) -> int:
    """Delete every incident (and its resolutions + memories) a PRIOR `seed_database` call
    inserted into `conn`'s database — identified via the `_SEED_MARKER_KEY` metadata tag
    `_seed_one` stamps on every seeded incident, never by content matching, so this can never
    touch a real ingested/human incident that merely happens to share wording.

    This is what makes `seed_database(reset_existing=True)` idempotent: repeated calls
    against the SAME already-seeded database replace the prior corpus 1:1 instead of
    layering a second near-identical copy on top of it. Layered duplicates were observed
    (while building `chaos/baseline.py`) to push a memory's true procedural fix out of a
    `search_memory` top-k recall window, degrading the memory arm's remediation to quoting
    the symptom text instead of the historical fix.

    Returns:
        How many previously-seeded incidents were removed (0 on a fresh database).
    """

    def _txn(cur: psycopg.Cursor) -> int:
        cur.execute(
            "SELECT id FROM dejaview.incidents WHERE metadata->>%s = %s",
            (_SEED_MARKER_KEY, _SEED_MARKER_VALUE),
        )
        seeded_ids = [row[0] for row in cur.fetchall()]
        if not seeded_ids:
            return 0
        cur.execute("DELETE FROM dejaview.resolutions WHERE incident_id = ANY(%s)", (seeded_ids,))
        cur.execute(
            "DELETE FROM dejaview.memories WHERE source_incident_id = ANY(%s)", (seeded_ids,)
        )
        cur.execute("DELETE FROM dejaview.incidents WHERE id = ANY(%s)", (seeded_ids,))
        return len(seeded_ids)

    return run_in_txn(conn, _txn)


def seed_database(
    conn: psycopg.Connection,
    *,
    seed: int = DEFAULT_SEED,
    corpus_size: int = DEFAULT_CORPUS_SIZE,
    live_embeddings: bool = False,
    reset_existing: bool = True,
) -> list[SeededSummary]:
    """Populate the memory layer with a believable resolved-incident corpus (FR-11).

    Args:
        conn: An open psycopg connection.
        seed: RNG seed — same seed always produces the same corpus (minus the anchor, which
            is fixed).
        corpus_size: Total incidents to seed, INCLUDING the fixed anchor (must be >= 1).
        live_embeddings: Embed via real Titan instead of the deterministic fake.
        reset_existing: When True (the default), first removes any corpus a PRIOR
            `seed_database` call already inserted into `conn`'s database (`_reset_seed_corpus`)
            before seeding fresh, so repeated calls against the SAME database are idempotent
            rather than accumulating duplicate near-identical incidents (see
            `_reset_seed_corpus`'s docstring for why that matters for recall quality). Pass
            False only if deliberately layering additional history onto an existing corpus.

    Returns:
        One `SeededSummary` per seeded incident, in seed order (anchor first).
    """
    if reset_existing:
        removed = _reset_seed_corpus(conn)
        if removed:
            logger.info("seed_corpus_reset", incidents_removed=removed)
    seeds = _generate_corpus(seed=seed, corpus_size=corpus_size)
    return [
        _seed_one(conn, seed_incident, live_embeddings=live_embeddings) for seed_incident in seeds
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Seed the DejaView memory layer with a believable incident history."
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--count", type=int, default=DEFAULT_CORPUS_SIZE)
    parser.add_argument("--dsn", default=None, help="Override DATABASE_URL")
    args = parser.parse_args(argv)

    live = os.environ.get("AWS_LIVE") == "1"
    conn = connection_module.connect(dsn=args.dsn, autocommit=False)
    try:
        summaries = seed_database(
            conn, seed=args.seed, corpus_size=args.count, live_embeddings=live
        )
    finally:
        conn.close()

    embedding_source = "Titan (live, AWS_LIVE=1)" if live else "deterministic fake"
    print(f"Seeded {len(summaries)} historical incidents (embeddings: {embedding_source}):")
    for summary in summaries:
        anchor_tag = "  [anchor — the SC-1 demo precedent]" if summary.is_anchor else ""
        age = f"{summary.days_ago}d ago"
        print(f"  - {summary.incident_id} {summary.service}: {summary.title} ({age}){anchor_tag}")
    return 0


__all__ = [
    "ANCHOR_INCIDENT",
    "ANCHOR_RESOLUTION_TEXT",
    "DEFAULT_CORPUS_SIZE",
    "DEFAULT_SEED",
    "SeededSummary",
    "seed_database",
]

if __name__ == "__main__":
    sys.exit(main())
