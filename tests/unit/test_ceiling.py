"""Unit tests for `api.ceiling` — the §9 daily invocation ceiling (mocked `usage_store`)."""

from __future__ import annotations

import pytest

from api import ceiling
from api.errors import CeilingExceededError


def test_enforce_daily_ceiling_allows_under_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ceiling.usage_store, "increment_and_get_usage", lambda conn, **kw: 5)
    count = ceiling.enforce_daily_ceiling(conn=None, api_key_hash="h", ceiling=10)
    assert count == 5


def test_enforce_daily_ceiling_rejects_over_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ceiling.usage_store, "increment_and_get_usage", lambda conn, **kw: 11)
    with pytest.raises(CeilingExceededError):
        ceiling.enforce_daily_ceiling(conn=None, api_key_hash="h", ceiling=10)


def test_enforce_daily_ceiling_allows_exactly_at_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ceiling.usage_store, "increment_and_get_usage", lambda conn, **kw: 10)
    count = ceiling.enforce_daily_ceiling(conn=None, api_key_hash="h", ceiling=10)
    assert count == 10


def test_enforce_daily_ceiling_defaults_to_configured_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ceiling, "config", ceiling.config)
    monkeypatch.setattr(ceiling.config, "DAILY_INVOCATION_CEILING", 3)
    monkeypatch.setattr(ceiling.usage_store, "increment_and_get_usage", lambda conn, **kw: 4)
    with pytest.raises(CeilingExceededError):
        ceiling.enforce_daily_ceiling(conn=None, api_key_hash="h")
