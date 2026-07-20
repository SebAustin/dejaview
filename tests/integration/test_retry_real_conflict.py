"""Integration: `run_in_txn` transparently survives REAL SQLSTATE 40001 conflicts (NFR-5).

Complements `tests/unit/test_retry.py` (which injects a mocked `SerializationFailure`) with
genuine concurrent writers against a live CockroachDB cluster — each on its own connection,
racing to update the same row, so CockroachDB itself produces real 40001s for the retry
helper to absorb. No lost updates is the pass condition.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from memory import connection as connection_module
from memory import usage_store

pytestmark = pytest.mark.integration

CONCURRENT_WRITERS = 8


def _increment_once(dsn: str, api_key_hash: str) -> int:
    conn = connection_module.connect(dsn=dsn, autocommit=False)
    try:
        return usage_store.increment_and_get_usage(conn, api_key_hash=api_key_hash)
    finally:
        conn.close()


def test_concurrent_increments_survive_real_serialization_conflicts_with_no_lost_updates(
    crdb_dsn: str,
) -> None:
    api_key_hash = "concurrent-test-key"

    with ThreadPoolExecutor(max_workers=CONCURRENT_WRITERS) as pool:
        futures = [
            pool.submit(_increment_once, crdb_dsn, api_key_hash) for _ in range(CONCURRENT_WRITERS)
        ]
        results = [f.result() for f in futures]

    assert sorted(results) == list(range(1, CONCURRENT_WRITERS + 1))

    verify_conn = connection_module.connect(dsn=crdb_dsn, autocommit=True)
    try:
        final_count = usage_store.get_usage(verify_conn, api_key_hash=api_key_hash)
    finally:
        verify_conn.close()
    assert final_count == CONCURRENT_WRITERS
