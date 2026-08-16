"""Terminal pacing helpers for `make demo-video` — deliberately separate from the
evidence-collection beats (`beats_memory.py`/`beats_incident.py`/`beats_resilience.py`) so
those stay pure and testable without a sleeping/printing test suite.
"""

from __future__ import annotations

import contextlib
import logging
import time
from collections.abc import Iterator

BANNER_WIDTH = 88
DEFAULT_BEAT_PAUSE_SECONDS = 4.0


def banner(title: str) -> None:
    """Print a beat header wide enough to read clearly in a screen recording."""
    print()
    print("=" * BANNER_WIDTH)
    print(title)
    print("=" * BANNER_WIDTH)


def rule() -> None:
    print("-" * BANNER_WIDTH)


def pause(seconds: float) -> None:
    """Sleep for `seconds` so a recording can breathe between beats. A non-positive value
    (e.g. `--no-pause`'s `0`) is a no-op, not an error — CI/gate runs pass `0` explicitly."""
    if seconds > 0:
        time.sleep(seconds)


@contextlib.contextmanager
def quiet_logging(level: int = logging.INFO) -> Iterator[None]:
    """Suppress structured JSON log noise (NFR-4's per-module `aws_lambda_powertools.Logger`
    instances, each with its own stdout handler) for the duration of a beat's real work, so
    the terminal stays legible for screen capture, then restore normal logging.

    `logging.disable(level)` is a single global switch that suppresses every logger's every
    handler for calls AT OR BELOW `level`, regardless of how many `memory.logging_config`
    module-scoped loggers exist or where each one's handler points — simpler and more
    reliable than hunting down every powertools `Logger` instance individually. Defaults to
    `INFO` (NFR-4: normal operation never logs above INFO), so a genuine `WARNING`/`ERROR`
    still surfaces even mid-beat.
    """
    logging.disable(level)
    try:
        yield
    finally:
        logging.disable(logging.NOTSET)


__all__ = ["BANNER_WIDTH", "DEFAULT_BEAT_PAUSE_SECONDS", "banner", "pause", "quiet_logging", "rule"]
