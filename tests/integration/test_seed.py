"""Integration tests for `chaos.seed.seed_database`'s idempotent reset behavior.

Closes the corpus-duplication sensitivity `chaos/baseline.py` documented: re-seeding the
SAME database repeatedly used to accumulate duplicate near-identical incidents, which could
push a memory's true procedural fix out of a `search_memory` top-k recall window. These
tests assert the fix directly — row counts stay stable, the corpus is genuinely replaced
(not left in place), and a real (non-seeded) incident is never touched by the reset.
"""

from __future__ import annotations

import psycopg
import pytest

from chaos.seed import DEFAULT_SEED, seed_database
from memory import incident_store

pytestmark = pytest.mark.integration


def _incident_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM dejaview.incidents")
        return cur.fetchone()[0]


def _memory_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM dejaview.memories")
        return cur.fetchone()[0]


def test_seed_database_default_reset_existing_is_idempotent(db_conn: psycopg.Connection) -> None:
    first = seed_database(db_conn, seed=DEFAULT_SEED, corpus_size=6)
    first_incident_count = _incident_count(db_conn)
    first_memory_count = _memory_count(db_conn)
    assert len(first) == 6
    assert first_incident_count == 6
    assert first_memory_count == 12  # one episodic + one procedural memory per incident

    second = seed_database(db_conn, seed=DEFAULT_SEED, corpus_size=6)

    assert len(second) == 6
    # Replaced, not accumulated — the whole point of idempotent seeding.
    assert _incident_count(db_conn) == first_incident_count
    assert _memory_count(db_conn) == first_memory_count

    # The anchor is a genuinely fresh row (different id) each call — proof the prior corpus
    # was actually deleted and re-inserted, not left in place and merely re-reported.
    first_anchor = next(s for s in first if s.is_anchor)
    second_anchor = next(s for s in second if s.is_anchor)
    assert first_anchor.incident_id != second_anchor.incident_id


def test_seed_database_reset_existing_false_layers_instead_of_replacing(
    db_conn: psycopg.Connection,
) -> None:
    """`reset_existing=False` is an explicit opt-out for deliberately layering more history
    on top of an existing corpus — the old (pre-idempotent) behavior, still available.
    """
    seed_database(db_conn, seed=DEFAULT_SEED, corpus_size=4)
    first_count = _incident_count(db_conn)

    seed_database(db_conn, seed=DEFAULT_SEED, corpus_size=4, reset_existing=False)

    assert _incident_count(db_conn) == first_count * 2


def test_seed_database_reset_never_deletes_a_non_seeded_incident(
    db_conn: psycopg.Connection,
) -> None:
    """The reset targets ONLY rows `_seed_one` itself tagged via its private metadata
    marker — never a real ingested/human incident that happens to share service/wording.
    """
    real_incident = incident_store.create_incident(
        db_conn,
        service="checkout-api",
        severity="sev2",
        title="A real, non-seeded incident",
        description="Not part of any seed corpus — must survive repeated re-seeding.",
    )

    seed_database(db_conn, seed=DEFAULT_SEED, corpus_size=4)
    seed_database(db_conn, seed=DEFAULT_SEED, corpus_size=4)  # reset + reseed again

    assert incident_store.get_incident(db_conn, real_incident.id) is not None


def test_seed_database_on_a_fresh_database_does_not_error(db_conn: psycopg.Connection) -> None:
    """`reset_existing=True` against a database with no PRIOR seed corpus (the common case:
    the very first `seed_database` call) must be a clean no-op reset, not an error.
    """
    summaries = seed_database(db_conn, seed=DEFAULT_SEED, corpus_size=3)
    assert len(summaries) == 3
