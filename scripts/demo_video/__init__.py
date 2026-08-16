"""`make demo-video` — a recording-paced presenter mode for the full DejaView hackathon story.

Run via `uv run python -m scripts.demo_video` (see `__main__.py`). The evidence-collection
beats (`beats_memory.py`, `beats_incident.py`, `beats_resilience.py`) are pure and importable
independently of the CLI/pacing — `tests/integration/test_demo_video_beats.py` exercises them
directly against a real local CockroachDB.
"""

from __future__ import annotations

from scripts.demo_video.evidence import DemoVideoEvidence
from scripts.demo_video.runner import DemoRunResult, DemoVideoError, run_full_demo

__all__ = ["DemoRunResult", "DemoVideoError", "DemoVideoEvidence", "run_full_demo"]
