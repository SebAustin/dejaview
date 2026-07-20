"""Unit tests for app-layer input validation across store modules (no DB).

Each store validates its inputs BEFORE opening a transaction (NFR-3), so these paths are
exercised with `conn=None` — if a bug ever made validation touch the connection first, these
tests would fail with an `AttributeError` instead of the expected `ValidationError`.
"""

from __future__ import annotations

import pytest

from memory import event_store, incident_store, resolution_store, run_store, usage_store


def test_create_incident_rejects_invalid_severity() -> None:
    with pytest.raises(incident_store.ValidationError, match="severity"):
        incident_store.create_incident(
            conn=None,  # type: ignore[arg-type]
            service="api",
            severity="sev9",
            title="t",
            description="d",
        )


def test_create_incident_rejects_empty_title() -> None:
    with pytest.raises(incident_store.ValidationError, match="title"):
        incident_store.create_incident(
            conn=None,  # type: ignore[arg-type]
            service="api",
            severity="sev1",
            title="   ",
            description="d",
        )


def test_list_incidents_rejects_non_positive_limit() -> None:
    with pytest.raises(incident_store.ValidationError, match="limit"):
        incident_store.list_incidents(conn=None, limit=0)  # type: ignore[arg-type]


def test_append_event_rejects_unknown_event_type() -> None:
    with pytest.raises(event_store.ValidationError, match="event_type"):
        event_store.append_event(
            conn=None,  # type: ignore[arg-type]
            incident_id="00000000-0000-0000-0000-000000000000",  # type: ignore[arg-type]
            event_type="not_a_real_type",
        )


def test_append_event_rejects_run_id_without_step_index() -> None:
    with pytest.raises(event_store.ValidationError, match="run_id and step_index"):
        event_store.append_event(
            conn=None,  # type: ignore[arg-type]
            incident_id="00000000-0000-0000-0000-000000000000",  # type: ignore[arg-type]
            event_type="tool_call",
            run_id="00000000-0000-0000-0000-000000000000",  # type: ignore[arg-type]
            step_index=None,
        )


def test_create_resolution_rejects_unknown_resolved_by() -> None:
    with pytest.raises(resolution_store.ValidationError, match="resolved_by"):
        resolution_store.create_resolution(
            conn=None,  # type: ignore[arg-type]
            incident_id="00000000-0000-0000-0000-000000000000",  # type: ignore[arg-type]
            resolution_text="fixed it",
            resolved_by="robot",
        )


def test_claim_lease_rejects_empty_holder() -> None:
    with pytest.raises(run_store.ValidationError, match="holder"):
        run_store.claim_lease(
            conn=None,  # type: ignore[arg-type]
            run_id="00000000-0000-0000-0000-000000000000",  # type: ignore[arg-type]
            holder="",
        )


def test_advance_step_rejects_unknown_status() -> None:
    with pytest.raises(run_store.ValidationError, match="status"):
        run_store.advance_step(
            conn=None,  # type: ignore[arg-type]
            run_id="00000000-0000-0000-0000-000000000000",  # type: ignore[arg-type]
            step_index=1,
            status="not_a_real_status",
        )


def test_increment_and_get_usage_rejects_empty_key_hash() -> None:
    with pytest.raises(usage_store.ValidationError, match="api_key_hash"):
        usage_store.increment_and_get_usage(conn=None, api_key_hash="")  # type: ignore[arg-type]
