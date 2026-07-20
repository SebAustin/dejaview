"""Unit tests for `api.serialization.to_jsonable`."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from uuid import uuid4

from api.serialization import to_json, to_jsonable


@dataclass(frozen=True, slots=True)
class _Point:
    x: int
    y: int


def test_to_jsonable_passes_through_primitives() -> None:
    assert to_jsonable(1) == 1
    assert to_jsonable("a") == "a"
    assert to_jsonable(None) is None
    assert to_jsonable(True) is True


def test_to_jsonable_converts_uuid_to_str() -> None:
    value = uuid4()
    assert to_jsonable(value) == str(value)


def test_to_jsonable_converts_datetime_and_date_to_isoformat() -> None:
    dt = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    d = date(2026, 1, 1)
    assert to_jsonable(dt) == dt.isoformat()
    assert to_jsonable(d) == d.isoformat()


def test_to_jsonable_recurses_into_dataclasses() -> None:
    assert to_jsonable(_Point(x=1, y=2)) == {"x": 1, "y": 2}


def test_to_jsonable_recurses_into_nested_dicts_and_lists() -> None:
    value = {"id": uuid4(), "points": [_Point(1, 2), _Point(3, 4)]}
    result = to_jsonable(value)
    assert result["points"] == [{"x": 1, "y": 2}, {"x": 3, "y": 4}]
    assert isinstance(result["id"], str)


def test_to_json_produces_valid_json_text() -> None:
    text = to_json({"a": uuid4(), "b": [1, 2, 3]})
    parsed = json.loads(text)
    assert parsed["b"] == [1, 2, 3]
