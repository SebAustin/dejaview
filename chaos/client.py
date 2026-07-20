"""Posts chaos-generated incidents through the REAL ingest API path (FR-10) — never by
inserting rows directly into `memory/`. Two modes behind one `IncidentPoster` protocol:

  - `DirectFunctionPoster` — in-process, calls `api.router.route` directly. Used by tests
    and `chaos/demo_scenario.py` (which need an open DB connection in the same process).
  - `HttpPoster` — real HTTP, for `chaos/cli.py` firing at a running local server or a live
    deployment by base URL.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from chaos.scenarios import ChaosIncident


class ChaosPostError(RuntimeError):
    """Raised when posting a chaos incident through the ingest API fails."""


@dataclass(frozen=True, slots=True)
class IngestResult:
    """The `POST /incidents` response, parsed (matches `api/ingest.py`'s 201 body)."""

    incident_id: UUID
    run_id: UUID
    state: str


class IncidentPoster(Protocol):
    def post(self, incident: ChaosIncident) -> IngestResult:
        """POST one incident through the real ingest API. Raises `ChaosPostError` on any
        non-201 response."""
        ...


def _payload(incident: ChaosIncident) -> dict[str, Any]:
    return {
        "service": incident.service,
        "severity": incident.severity,
        "title": incident.title,
        "description": incident.description,
        "metadata": incident.metadata,
    }


def _parse_ingest_body(body: dict[str, Any]) -> IngestResult:
    return IngestResult(
        incident_id=UUID(body["incident_id"]), run_id=UUID(body["run_id"]), state=body["state"]
    )


class DirectFunctionPoster:
    """In-process posting via `api.router.route` — no HTTP, no separate server process.

    Exercises the exact same handler code (auth, the daily ceiling, pydantic validation)
    real HTTP would, just without a socket — used by tests and `chaos/demo_scenario.py`.
    """

    def __init__(self, *, conn: Any, agent_invoker: Any, llm_client: Any, api_key: str) -> None:
        self._conn = conn
        self._agent_invoker = agent_invoker
        self._llm_client = llm_client
        self._api_key = api_key

    def post(self, incident: ChaosIncident) -> IngestResult:
        from api.router import route  # local import: keep `chaos` import-light for the CLI

        event = {
            "requestContext": {"http": {"method": "POST"}},
            "rawPath": "/incidents",
            "headers": {"x-api-key": self._api_key},
            "body": json.dumps(_payload(incident)),
        }
        response = route(
            event, conn=self._conn, agent_invoker=self._agent_invoker, llm_client=self._llm_client
        )
        if response["statusCode"] != 201:
            raise ChaosPostError(
                f"POST /incidents failed with {response['statusCode']}: {response['body']}"
            )
        return _parse_ingest_body(json.loads(response["body"]))


class HttpPoster:
    """Real HTTP posting against a deployed (or locally running, `api/local_server.py`)
    API, by base URL — what a live demo / `chaos/cli.py` uses.
    """

    def __init__(self, *, base_url: str, api_key: str, timeout_seconds: float = 10.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout = timeout_seconds

    def post(self, incident: ChaosIncident) -> IngestResult:
        body = json.dumps(_payload(incident)).encode("utf-8")
        request = urllib.request.Request(
            f"{self._base_url}/incidents",
            data=body,
            method="POST",
            headers={"content-type": "application/json", "x-api-key": self._api_key},
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise ChaosPostError(
                f"POST {self._base_url}/incidents failed with {exc.code}: {detail}"
            ) from exc
        except urllib.error.URLError as exc:
            raise ChaosPostError(f"POST {self._base_url}/incidents failed: {exc.reason}") from exc
        return _parse_ingest_body(payload)


__all__ = ["ChaosPostError", "DirectFunctionPoster", "HttpPoster", "IncidentPoster", "IngestResult"]
