"""Integration: the migration runner is idempotent and its job-fence actually gates.

The `crdb_dsn` session fixture already ran `run_migrations` once; these tests exercise
`memory.migrate` directly against that same live cluster.
"""

from __future__ import annotations

from collections.abc import Iterator
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest

from memory.migrate import apply_schema, run_migrations, wait_for_jobs

pytestmark = pytest.mark.integration


def _with_database(dsn: str, database: str) -> str:
    """Swap only the database-name path segment of `dsn`, keeping host/port/query intact —
    lets a test stand up a scratch database on the SAME cluster `crdb_dsn` already points
    at, without needing its own cluster process.
    """
    parsed = urlsplit(dsn)
    return urlunsplit((parsed.scheme, parsed.netloc, f"/{database}", parsed.query, parsed.fragment))


def test_run_migrations_is_idempotent(crdb_dsn: str) -> None:
    # schema.sql is entirely `IF NOT EXISTS` — re-running it must not raise.
    run_migrations(dsn=crdb_dsn)


def test_apply_schema_reports_the_statement_count(crdb_dsn: str) -> None:
    conn = psycopg.connect(crdb_dsn, autocommit=True)
    try:
        count = apply_schema(conn)
        assert count >= 10  # schema + 7 tables + 2 indexes, at minimum
    finally:
        conn.close()


def test_wait_for_jobs_settles_quickly_after_a_fresh_apply(crdb_dsn: str) -> None:
    conn = psycopg.connect(crdb_dsn, autocommit=True)
    try:
        # No new jobs were started by this test itself; waiting from "the epoch" must still
        # return promptly (every existing job is already `succeeded`), never time out.
        wait_for_jobs(conn, timeout_seconds=15.0, poll_interval_seconds=0.1)
    finally:
        conn.close()


def test_vector_index_exists_with_cosine_opclass(crdb_dsn: str) -> None:
    conn = psycopg.connect(crdb_dsn, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW CREATE TABLE dejaview.memories")
            row = cur.fetchone()
        create_sql = row[1]
        assert "memories_embedding_cos_idx" in create_sql
        assert "vector_cosine_ops" in create_sql
    finally:
        conn.close()


# --- Forward-only upgrade guard for incident_events.ordinal (verifier-flagged residual
# --- risk: a cluster migrated BEFORE commit 7000e62 has incident_events WITHOUT the
# --- ordinal column, and CREATE TABLE IF NOT EXISTS is a no-op against it). -----------------


_SCRATCH_DB = "dejaview_migrate_scratch_ordinal"

_PRE_ORDINAL_INCIDENT_EVENTS_DDL = """
    CREATE SCHEMA IF NOT EXISTS dejaview;
    CREATE TABLE dejaview.incident_events (
      id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      incident_id UUID NOT NULL,
      run_id      UUID NULL,
      step_index  INT8 NULL,
      seq         INT8 NOT NULL,
      event_type  STRING NOT NULL,
      payload     JSONB NOT NULL DEFAULT '{}',
      created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT incident_events_incident_seq_unique UNIQUE (incident_id, seq),
      CONSTRAINT incident_events_run_step_type_unique
        UNIQUE (run_id, step_index, event_type) WHERE run_id IS NOT NULL
    );
"""


@pytest.fixture
def _pre_ordinal_scratch_dsn(crdb_dsn: str) -> Iterator[str]:
    """A fresh scratch database, on the SAME cluster `crdb_dsn` points at, holding
    `incident_events` in its exact PRE-`ordinal` shape (no column, 3-column unique
    constraint) — reproducing exactly what a CockroachDB Cloud cluster migrated before
    commit 7000e62 looks like today.
    """
    admin_dsn = _with_database(crdb_dsn, "defaultdb")
    scratch_dsn = _with_database(crdb_dsn, _SCRATCH_DB)
    with psycopg.connect(admin_dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {_SCRATCH_DB} CASCADE")
        cur.execute(f"CREATE DATABASE {_SCRATCH_DB}")
    with psycopg.connect(scratch_dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(_PRE_ORDINAL_INCIDENT_EVENTS_DDL)
        cur.execute(
            "INSERT INTO dejaview.incident_events "
            "(incident_id, run_id, step_index, seq, event_type) "
            "VALUES (gen_random_uuid(), gen_random_uuid(), 0, 1, 'agent_message')"
        )
    yield scratch_dsn
    with psycopg.connect(admin_dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {_SCRATCH_DB} CASCADE")


def test_run_migrations_upgrades_a_pre_ordinal_incident_events_table_in_place(
    _pre_ordinal_scratch_dsn: str,
) -> None:
    run_migrations(dsn=_pre_ordinal_scratch_dsn)

    conn = psycopg.connect(_pre_ordinal_scratch_dsn, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM dejaview.incident_events")
            assert cur.fetchone()[0] == 1  # the pre-existing row survived the upgrade

            cur.execute("SHOW CREATE TABLE dejaview.incident_events")
            create_sql = cur.fetchone()[1]
    finally:
        conn.close()

    assert "ordinal" in create_sql
    assert "run_id ASC, step_index ASC, event_type ASC, ordinal ASC" in create_sql


def test_run_migrations_is_idempotent_against_an_already_upgraded_table(
    _pre_ordinal_scratch_dsn: str,
) -> None:
    run_migrations(dsn=_pre_ordinal_scratch_dsn)  # first upgrade
    run_migrations(dsn=_pre_ordinal_scratch_dsn)  # must not raise the second time

    conn = psycopg.connect(_pre_ordinal_scratch_dsn, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM dejaview.incident_events")
            assert cur.fetchone()[0] == 1  # still exactly the one original row
    finally:
        conn.close()
