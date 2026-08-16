"""Unit tests for `scripts/demo_video/evidence.py`'s pure serialization — no DB, no sleeping."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from scripts.demo_video.evidence import (
    DemoVideoEvidence,
    ExampleResolution,
    MemoryBeforeEvidence,
    NewIncidentEvidence,
)


def test_to_dict_converts_uuids_to_strings_recursively() -> None:
    incident_id = uuid4()
    anchor_id = uuid4()
    evidence = DemoVideoEvidence(
        seed=123,
        b1_memory_before=MemoryBeforeEvidence(
            seed=123,
            total_incidents=1,
            total_memories=2,
            resolved_incidents=1,
            anchor_incident_id=anchor_id,
            examples=[
                ExampleResolution(
                    incident_id=incident_id,
                    service="checkout-api",
                    title="pool exhausted",
                    resolution_text="raised max_connections",
                    days_ago=9,
                    is_anchor=True,
                )
            ],
        ),
    )

    result = evidence.to_dict()

    assert result["b1_memory_before"]["anchor_incident_id"] == str(anchor_id)
    assert result["b1_memory_before"]["examples"][0]["incident_id"] == str(incident_id)
    # A round-trip through json.dumps must not raise (no UUID/bytes left un-jsonable).
    json.dumps(result)


def test_to_dict_is_none_for_beats_not_yet_captured() -> None:
    evidence = DemoVideoEvidence(seed=1)

    result = evidence.to_dict()

    assert result["b1_memory_before"] is None
    assert result["b8_loop_closes"] is None
    assert result["errors"] == []


def test_write_json_round_trips_to_a_readable_file(tmp_path: Path) -> None:
    evidence = DemoVideoEvidence(
        seed=42,
        b3_new_incident=NewIncidentEvidence(incident_id=uuid4(), run_id=uuid4(), state="open"),
    )
    out_path = tmp_path / "evidence.json"

    evidence.write_json(str(out_path))

    loaded = json.loads(out_path.read_text())
    assert loaded["seed"] == 42
    assert loaded["b3_new_incident"]["state"] == "open"


def test_partial_evidence_records_errors() -> None:
    evidence = DemoVideoEvidence(seed=7, errors=["B4 FAILED: boom"])

    result = evidence.to_dict()

    assert result["errors"] == ["B4 FAILED: boom"]
