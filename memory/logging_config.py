"""Structured JSON logging for the memory layer (NFR-4).

Uses ``aws_lambda_powertools.Logger``, which emits structured JSON on every log call and
works identically inside and outside a Lambda runtime (it only special-cases Lambda context
enrichment when one is present). Callers correlate logs by passing ``incident_id`` /
``run_id`` as keyword args to the log call rather than string-formatting them into the
message, so every field stays queryable in CloudWatch Logs Insights.

Per PLAN.md §9: never log incident description text or secrets at INFO — only ids, states,
similarity scores, token counts, and timing.
"""

from __future__ import annotations

import os

from aws_lambda_powertools import Logger

_LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")


def get_logger(name: str) -> Logger:
    """Return a structured JSON logger scoped to ``name`` (typically ``__name__``).

    Args:
        name: Logical service/module name attached to every emitted record.

    Returns:
        A configured :class:`aws_lambda_powertools.Logger` instance.
    """
    return Logger(service=name, level=_LOG_LEVEL)
