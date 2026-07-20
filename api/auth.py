"""API-key authentication (A-5/NFR-10, PLAN.md §9).

A single shared demo `x-api-key` header, constant-time compared — deliberately not a full
auth system (Non-goal). `hash_api_key` produces the value stored/looked-up in
`dejaview.api_usage` so the raw key is never persisted or logged (NFR-4 spirit).
"""

from __future__ import annotations

import hashlib
import hmac

from api import config
from api.errors import AuthError

_HEADER_NAME = "x-api-key"


def hash_api_key(api_key: str) -> str:
    """A stable, non-reversible identifier for an API key (used as `api_usage.api_key_hash`).

    SHA-256 is sufficient here: the input space is a single high-entropy shared secret, not
    a low-entropy user password, so we're not defending against offline brute force of a
    guessable key — only avoiding storing/logging the raw key.
    """
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def _extract_header(headers: dict[str, str], name: str) -> str | None:
    """Case-insensitive header lookup (Lambda Function URL headers are typically lower-cased,
    but callers/local dev servers aren't guaranteed to normalize case)."""
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return value
    return None


def authenticate(headers: dict[str, str]) -> str:
    """Validate the request's `x-api-key` header against the configured `API_KEY`.

    Args:
        headers: The request's headers (case-insensitive lookup).

    Returns:
        `hash_api_key(provided_key)` — callers use this directly as the `api_usage` key,
        so the raw key never has to be threaded further through the request pipeline.

    Raises:
        AuthError: the header is missing, or doesn't match (constant-time compare).
    """
    if not config.API_KEY:
        raise AuthError("server misconfigured: no API_KEY set")
    provided = _extract_header(headers, _HEADER_NAME)
    if not provided or not hmac.compare_digest(provided, config.API_KEY):
        raise AuthError("missing or invalid x-api-key")
    return hash_api_key(provided)


__all__ = ["authenticate", "hash_api_key"]
