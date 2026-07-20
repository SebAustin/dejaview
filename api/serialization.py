"""JSON serialization helpers for API responses.

`memory/` returns typed dataclasses (`Incident`, `IncidentEvent`, ...) with `UUID`/
`datetime`/`date` fields — none of which are natively JSON-serializable. Every handler
response goes through `to_jsonable` so this conversion happens in exactly one place.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import date, datetime
from typing import Any
from uuid import UUID


def to_jsonable(value: Any) -> Any:
    """Recursively convert dataclasses / UUID / datetime / date into JSON-safe values."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_jsonable(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: to_jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [to_jsonable(v) for v in value]
    return value


def to_json(value: Any) -> str:
    """`json.dumps(to_jsonable(value))`, as a single call for handler bodies."""
    return json.dumps(to_jsonable(value))


__all__ = ["to_json", "to_jsonable"]
