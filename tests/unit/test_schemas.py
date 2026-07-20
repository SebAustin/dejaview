"""Unit tests for `api.schemas` — the NFR-3 input-validation boundary."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from api.schemas import AcknowledgeRequest, IncidentCreateRequest, ResolveRequest


def test_incident_create_request_accepts_a_valid_payload() -> None:
    request = IncidentCreateRequest(
        service="checkout-api", severity="sev2", title="t", description="d"
    )
    assert request.metadata == {}


def test_incident_create_request_rejects_invalid_severity() -> None:
    with pytest.raises(ValidationError):
        IncidentCreateRequest(service="api", severity="sev9", title="t", description="d")


def test_incident_create_request_rejects_empty_title() -> None:
    with pytest.raises(ValidationError):
        IncidentCreateRequest(service="api", severity="sev1", title="", description="d")


def test_incident_create_request_accepts_arbitrary_metadata() -> None:
    request = IncidentCreateRequest(
        service="api", severity="sev1", title="t", description="d", metadata={"region": "us-east-1"}
    )
    assert request.metadata == {"region": "us-east-1"}


def test_resolve_request_rejects_empty_text() -> None:
    with pytest.raises(ValidationError):
        ResolveRequest(resolution_text="")


def test_resolve_request_accepts_text() -> None:
    assert ResolveRequest(resolution_text="fixed it").resolution_text == "fixed it"


def test_acknowledge_request_note_is_optional() -> None:
    assert AcknowledgeRequest().note is None
    assert AcknowledgeRequest(note="looking into it").note == "looking into it"
