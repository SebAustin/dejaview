"""`POST /incidents` — ingest webhook (FR-1, PLAN.md §2.1).

Auth -> daily-ceiling check (429 BEFORE any Bedrock call, §9) -> validate -> create the
`incidents` row (state `open`) -> create its `agent_runs` header -> async-invoke the agent
-> return fast. The agent loop runs entirely out-of-band; this handler never calls Bedrock.
"""

from __future__ import annotations

import json
from typing import Any

import psycopg
import pydantic

from api.agent_invoker import AgentInvoker
from api.auth import authenticate
from api.ceiling import enforce_daily_ceiling
from api.errors import BadRequestError
from api.schemas import IncidentCreateRequest
from api.serialization import to_jsonable
from memory import event_store, incident_store, run_store
from memory.logging_config import get_logger

logger = get_logger(__name__)


def _parse_body(raw_body: str | None) -> IncidentCreateRequest:
    if not raw_body:
        raise BadRequestError("request body is required")
    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise BadRequestError(f"request body is not valid JSON: {exc}") from exc
    try:
        return IncidentCreateRequest.model_validate(payload)
    except pydantic.ValidationError as exc:
        raise BadRequestError(f"request body failed validation: {exc.errors()}") from exc


def handle_create_incident(
    conn: psycopg.Connection,
    *,
    headers: dict[str, str],
    body: str | None,
    agent_invoker: AgentInvoker,
) -> dict[str, Any]:
    """Handle `POST /incidents`.

    Returns:
        A dict with `status_code` and `body` (already `to_jsonable`'d) — see
        `api/router.py::build_response` for how this becomes an HTTP response.

    Raises:
        AuthError: bad/missing API key (401).
        CeilingExceededError: this key is over its daily ingest ceiling (429).
        BadRequestError: malformed body (422).
    """
    api_key_hash = authenticate(headers)
    enforce_daily_ceiling(conn, api_key_hash)
    request = _parse_body(body)

    incident = incident_store.create_incident(
        conn,
        service=request.service,
        severity=request.severity,
        title=request.title,
        description=request.description,
        metadata=request.metadata,
    )
    run = run_store.create_run(conn, incident_id=incident.id)
    event_store.append_event(
        conn,
        incident_id=incident.id,
        event_type="ingest",
        payload={"service": request.service, "severity": request.severity},
    )

    try:
        agent_invoker.invoke(run.id)
    except Exception:
        # The incident row is already durably created — a failed async trigger is a
        # degraded-but-visible failure (surfaced in logs / retriable by re-POSTing), not a
        # reason to fail a request whose primary guarantee (FR-1: the incident now exists)
        # already succeeded.
        logger.exception("agent_invoke_failed", incident_id=str(incident.id), run_id=str(run.id))

    logger.info(
        "incident_ingested",
        incident_id=str(incident.id),
        run_id=str(run.id),
        service=request.service,
        severity=request.severity,
    )
    return {
        "status_code": 201,
        "body": to_jsonable(
            {"incident_id": incident.id, "run_id": run.id, "state": incident.state}
        ),
    }


__all__ = ["handle_create_incident"]
