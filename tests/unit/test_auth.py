"""Unit tests for `api.auth` (A-5/NFR-10)."""

from __future__ import annotations

import pytest

from api import auth
from api.errors import AuthError


@pytest.fixture(autouse=True)
def _set_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth.config, "API_KEY", "correct-horse-battery-staple")


def test_authenticate_accepts_the_correct_key() -> None:
    api_key_hash = auth.authenticate({"x-api-key": "correct-horse-battery-staple"})
    assert api_key_hash == auth.hash_api_key("correct-horse-battery-staple")


def test_authenticate_is_case_insensitive_on_header_name() -> None:
    auth.authenticate({"X-Api-Key": "correct-horse-battery-staple"})  # must not raise


def test_authenticate_rejects_missing_header() -> None:
    with pytest.raises(AuthError):
        auth.authenticate({})


def test_authenticate_rejects_wrong_key() -> None:
    with pytest.raises(AuthError):
        auth.authenticate({"x-api-key": "wrong-key"})


def test_authenticate_rejects_when_server_has_no_key_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(auth.config, "API_KEY", "")
    with pytest.raises(AuthError):
        auth.authenticate({"x-api-key": "anything"})


def test_hash_api_key_is_deterministic_and_never_equals_the_raw_key() -> None:
    hashed = auth.hash_api_key("some-key")
    assert hashed == auth.hash_api_key("some-key")
    assert hashed != "some-key"
    assert len(hashed) == 64  # sha256 hex digest
