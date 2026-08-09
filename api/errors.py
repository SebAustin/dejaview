"""API-boundary error types, each carrying the HTTP status code the router should return.

Centralizing this mapping keeps every handler's error handling declarative — raise the
right typed error, and `api/router.py` translates it to a response, instead of every
handler duplicating `try/except -> status code` logic (NFR-3, consistent 4xx behavior).
"""

from __future__ import annotations


class ApiError(Exception):
    """Base class for errors the router knows how to turn into an HTTP response."""

    status_code: int = 500

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class BadRequestError(ApiError):
    """422 — request body failed schema/business validation (NFR-3)."""

    status_code = 422


class AuthError(ApiError):
    """401 — missing/invalid `x-api-key`."""

    status_code = 401


class CeilingExceededError(ApiError):
    """429 — this API key's daily invocation ceiling is exhausted (§9). Raised BEFORE any
    Bedrock call, so a leaked key's blast radius stays bounded."""

    status_code = 429


class NotFoundError(ApiError):
    """404 — the requested resource doesn't exist."""

    status_code = 404


class ConflictError(ApiError):
    """409 — the request is well-formed but not valid given current state (e.g. no
    remediation has been proposed yet for `apply-fix` to accept).

    `current_state`, when given, is surfaced by `api/router.py`'s `ApiError` handler as an
    additional `current_state` field alongside `error` in the response body — the same
    shape `InvalidTransitionError`'s dedicated 409 handler already produces, so a caller
    doesn't need to special-case which kind of 409 it received to read the incident's
    current state out of it.
    """

    status_code = 409

    def __init__(self, message: str, *, current_state: str | None = None) -> None:
        super().__init__(message)
        self.current_state = current_state


__all__ = [
    "ApiError",
    "AuthError",
    "BadRequestError",
    "CeilingExceededError",
    "ConflictError",
    "NotFoundError",
]
