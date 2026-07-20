"""DejaView chaos simulator: incident-class generators, a seed script for a believable past
corpus, and the SC-1 "resolve A -> fire similar B -> agent cites A" demo sequence (PLAN.md
§2.1 `chaos/`, FR-10, FR-11).

Every incident this package fires goes through the REAL ingest API (`chaos/client.py`) —
never a direct write into `memory/` — so a chaos run is indistinguishable, from the API's
point of view, from a real alerting tool.
"""

from __future__ import annotations

__all__: list[str] = []
