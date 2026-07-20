"""Migration runner: applies `memory/schema.sql` and waits for background schema-change
jobs — in particular the vector-index build (PLAN.md §3.1) — to settle before returning.

`CREATE VECTOR INDEX` builds its index as a background job (`NOTICE: waiting for job(s)`).
CockroachDB's session normally blocks the DDL statement itself until that job finishes, but
this runner additionally polls `crdb_internal.jobs` as an explicit, independently-verifiable
fence: a fresh, still-building index can still make a cosine recall full-scan, so nothing
downstream (EXPLAIN assertions, real recall) may proceed until every schema-change job this
run touched is `succeeded`.

Run directly: `uv run python -m memory.migrate` (reads `DATABASE_URL` from the environment,
or pass `--dsn`). Also exposed as `make migrate`.
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import psycopg

from memory.connection import connect
from memory.logging_config import get_logger

logger = get_logger(__name__)

SCHEMA_PATH = Path(__file__).parent / "schema.sql"
DEFAULT_JOB_POLL_TIMEOUT_SECONDS = 60.0
DEFAULT_JOB_POLL_INTERVAL_SECONDS = 0.5

# GC jobs ("SCHEMA CHANGE GC") run indefinitely in the background waiting for MVCC GC and
# must NOT be waited on; only the schema-change job types that gate index/table usability.
_FENCED_JOB_TYPES = ("SCHEMA CHANGE", "NEW SCHEMA CHANGE", "TYPEDESC SCHEMA CHANGE")
_TERMINAL_JOB_STATUSES = frozenset({"succeeded"})
_FAILED_JOB_STATUSES = frozenset({"failed", "canceled"})


def _strip_line_comments(sql_text: str) -> str:
    """Drop everything from `--` to end-of-line on every line.

    `schema.sql`'s comments themselves contain illustrative semicolons (e.g. "gen_random_
    uuid(); TIMESTAMPTZ ..."), so comments must be removed BEFORE splitting on `;` — the
    schema has no `--` inside any string/identifier literal, so a line-oriented strip is
    safe here without a full SQL tokenizer.
    """
    return "\n".join(line.split("--", 1)[0] for line in sql_text.splitlines())


def _split_statements(sql_text: str) -> list[str]:
    """Split `schema.sql` into individual statements on top-level semicolons.

    The schema contains no semicolons inside string/identifier literals, so a plain split
    of the comment-stripped text is safe and avoids pulling in a full SQL parser for a
    handful of DDL statements.
    """
    without_comments = _strip_line_comments(sql_text)
    statements: list[str] = []
    for raw in without_comments.split(";"):
        stripped = raw.strip()
        if stripped:
            statements.append(stripped)
    return statements


def apply_schema(conn: psycopg.Connection, schema_path: Path = SCHEMA_PATH) -> int:
    """Execute every statement in `schema_path` against `conn` (expects autocommit=True).

    Returns:
        The number of statements executed.
    """
    sql_text = schema_path.read_text()
    statements = _split_statements(sql_text)
    with conn.cursor() as cur:
        for statement in statements:
            preview = statement.splitlines()[0][:80]
            logger.info("migration_statement_executing", preview=preview)
            cur.execute(statement)
    return len(statements)


def wait_for_jobs(
    conn: psycopg.Connection,
    *,
    since: datetime | None = None,
    timeout_seconds: float = DEFAULT_JOB_POLL_TIMEOUT_SECONDS,
    poll_interval_seconds: float = DEFAULT_JOB_POLL_INTERVAL_SECONDS,
) -> None:
    """Poll `SHOW JOBS` until every schema-change job since `since` is `succeeded`.

    Uses the public `SHOW JOBS` statement rather than `crdb_internal.jobs` — the latter is
    access-restricted on recent CockroachDB versions unless `allow_unsafe_internals` is set,
    which this runner must not require. Filtering by job type/creation time happens
    client-side since `SHOW JOBS` doesn't support arbitrary `WHERE` pushdown reliably
    across versions.

    Args:
        conn: An open psycopg connection.
        since: Only consider jobs created at/after this time (defaults to "the epoch",
            i.e. all jobs) — callers pass the time just before `apply_schema` to scope the
            fence to this migration run.
        timeout_seconds: How long to poll before giving up.
        poll_interval_seconds: Delay between polls.

    Raises:
        TimeoutError: a fenced job is still running after `timeout_seconds`.
        RuntimeError: any fenced job reached status `failed`/`canceled`.
    """
    since = since or datetime.fromtimestamp(0, tz=UTC)
    deadline = time.monotonic() + timeout_seconds
    while True:
        with conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute("SHOW JOBS")
            all_jobs = cur.fetchall()

        fenced = [
            job
            for job in all_jobs
            if job["job_type"] in _FENCED_JOB_TYPES and job["created"] >= since
        ]

        failed = [job for job in fenced if job["status"] in _FAILED_JOB_STATUSES]
        if failed:
            raise RuntimeError(f"schema-change job(s) failed: {failed}")

        pending = [job for job in fenced if job["status"] not in _TERMINAL_JOB_STATUSES]
        if not pending:
            logger.info("migration_jobs_settled", job_count=len(fenced))
            return
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"schema-change job(s) still running after {timeout_seconds}s: {pending}"
            )
        time.sleep(poll_interval_seconds)


def run_migrations(dsn: str | None = None) -> None:
    """Apply `schema.sql` and wait for its background schema-change jobs to settle."""
    conn = connect(dsn=dsn, autocommit=True)
    try:
        started_at = datetime.now(tz=UTC)
        count = apply_schema(conn)
        logger.info("migration_statements_applied", count=count)
        wait_for_jobs(conn, since=started_at)
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: `uv run python -m memory.migrate [--dsn ...]`."""
    parser = argparse.ArgumentParser(
        description="Apply memory/schema.sql to a CockroachDB cluster."
    )
    parser.add_argument("--dsn", default=None, help="Override DATABASE_URL")
    args = parser.parse_args(argv)
    run_migrations(dsn=args.dsn)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
