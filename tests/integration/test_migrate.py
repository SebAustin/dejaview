"""Integration: the migration runner is idempotent and its job-fence actually gates.

The `crdb_dsn` session fixture already ran `run_migrations` once; these tests exercise
`memory.migrate` directly against that same live cluster.
"""

from __future__ import annotations

import psycopg
import pytest

from memory.migrate import apply_schema, run_migrations, wait_for_jobs

pytestmark = pytest.mark.integration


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
