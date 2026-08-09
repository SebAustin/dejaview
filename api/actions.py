"""Human-action endpoints (FR-12/FR-6): `POST /incidents/{id}/resolve`,
`POST /incidents/{id}/acknowledge`, and `POST /incidents/{id}/apply-fix`.

None count against the daily invocation ceiling (§9 — only agent-run-triggering calls do);
`resolve` does make one embedding call, but that's a human-gated, low-frequency action, not
the abuse surface the ceiling defends against (a hammered `POST /incidents`).
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import psycopg
import pydantic

from api.auth import authenticate
from api.errors import BadRequestError, ConflictError, NotFoundError
from api.incidents import _extract_diagnosis, build_incident_detail
from api.schemas import AbandonRequest, AcknowledgeRequest, ResolveRequest
from api.serialization import to_jsonable
from memory import event_store, incident_store, resolution_store, vector_store
from memory.logging_config import get_logger

logger = get_logger(__name__)


def _parse_body[T: pydantic.BaseModel](raw_body: str | None, model: type[T]) -> T:
    if not raw_body:
        raise BadRequestError("request body is required")
    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise BadRequestError(f"request body is not valid JSON: {exc}") from exc
    try:
        return model.model_validate(payload)
    except pydantic.ValidationError as exc:
        raise BadRequestError(f"request body failed validation: {exc.errors()}") from exc


def _parse_incident_id(incident_id: str) -> UUID:
    try:
        return UUID(incident_id)
    except ValueError as exc:
        raise NotFoundError(f"invalid incident id: {incident_id}") from exc


def handle_resolve_incident(
    conn: psycopg.Connection,
    *,
    headers: dict[str, str],
    incident_id: str,
    body: str | None,
    llm_client: Any,
) -> dict[str, Any]:
    """Handle `POST /incidents/{id}/resolve` (FR-12): records the resolution, transitions
    the incident to `resolved`, and embeds the resolution text as a new recallable memory
    (FR-6 — "immediately eligible for recall by future incidents").

    Raises:
        NotFoundError: no such incident (404).
        ConflictError: the incident's current state can't transition to `resolved`
            (bubbles up from `incident_store.InvalidTransitionError`, mapped in the router).
        BadRequestError: malformed body (422).
    """
    authenticate(headers)
    parsed_id = _parse_incident_id(incident_id)
    request = _parse_body(body, ResolveRequest)

    incident = incident_store.get_incident(conn, parsed_id)
    if incident is None:
        raise NotFoundError(f"incident {incident_id} not found")

    # Fail fast on the state machine before spending an embedding call.
    incident, _changed = incident_store.update_incident_state(conn, parsed_id, "resolved")

    resolution = resolution_store.create_resolution(
        conn, incident_id=parsed_id, resolution_text=request.resolution_text, resolved_by="human"
    )

    memory_linked = False
    memory_id = None
    try:
        embedding = llm_client.embed(request.resolution_text)
        memory_id = vector_store.insert_memory(
            conn,
            kind="procedural",
            content=request.resolution_text,
            embedding=embedding,
            source_incident_id=parsed_id,
            metadata={"resolution_id": str(resolution.id)},
        )
        resolution = resolution_store.link_memory(conn, resolution.id, memory_id)
        memory_linked = True
    except Exception:
        # The resolution itself is already durably recorded — an embedding hiccup degrades
        # FR-6 (this fix won't be recallable yet) but must not roll back FR-12 (the human
        # resolution is still honestly on the record either way).
        logger.exception(
            "resolution_embed_failed", incident_id=str(parsed_id), resolution_id=str(resolution.id)
        )

    event_store.append_event(
        conn,
        incident_id=parsed_id,
        event_type="human_action",
        payload={"action": "resolve", "resolution_id": str(resolution.id)},
    )

    logger.info(
        "incident_resolved",
        incident_id=str(parsed_id),
        resolution_id=str(resolution.id),
        memory_linked=memory_linked,
    )
    return {
        "status_code": 200,
        "body": to_jsonable(
            {
                "incident": incident,
                "resolution": resolution,
                "memory_id": memory_id,
                "memory_linked": memory_linked,
            }
        ),
    }


def handle_acknowledge_incident(
    conn: psycopg.Connection, *, headers: dict[str, str], incident_id: str, body: str | None
) -> dict[str, Any]:
    """Handle `POST /incidents/{id}/acknowledge` — a lightweight human audit-trail entry.
    Does not transition incident state (an ack isn't a resolution or a diagnosis).

    Raises:
        NotFoundError: no such incident (404).
    """
    authenticate(headers)
    parsed_id = _parse_incident_id(incident_id)
    request = _parse_body(body, AcknowledgeRequest) if body else AcknowledgeRequest()

    incident = incident_store.get_incident(conn, parsed_id)
    if incident is None:
        raise NotFoundError(f"incident {incident_id} not found")

    event = event_store.append_event(
        conn,
        incident_id=parsed_id,
        event_type="human_action",
        payload={"action": "acknowledge", "note": request.note},
    )

    logger.info("incident_acknowledged", incident_id=str(parsed_id))
    return {"status_code": 200, "body": to_jsonable({"incident": incident, "event": event})}


def handle_apply_fix(
    conn: psycopg.Connection, *, headers: dict[str, str], incident_id: str
) -> dict[str, Any]:
    """Handle `POST /incidents/{id}/apply-fix` — the dashboard ActionBar's "Apply Suggested
    Fix": a human accepts the agent's proposed remediation. Transitions the incident
    `diagnosing`/`awaiting_human` -> `mitigated` and records a `human_action` event
    referencing the accepted remediation text + its cited memory ids.

    Returns the full FR-9 detail body (matching the frontend's `applySuggestedFix() ->
    Promise<IncidentDetailResponse>` contract, `web/src/lib/api/types.ts`).

    Raises:
        NotFoundError: no such incident (404).
        ConflictError: no remediation has been proposed yet (409, carries the incident's
            current state as `current_state`), or the current state can't transition to
            `mitigated` (409, via `incident_store.update_incident_state`'s own
            `InvalidTransitionError`, mapped separately in the router).
    """
    authenticate(headers)
    parsed_id = _parse_incident_id(incident_id)

    incident = incident_store.get_incident(conn, parsed_id)
    if incident is None:
        raise NotFoundError(f"incident {incident_id} not found")

    events = list(event_store.list_events(conn, parsed_id))
    diagnosis = _extract_diagnosis(events)
    if diagnosis is None or not diagnosis.get("remediation_text"):
        raise ConflictError("no proposed remediation to apply yet", current_state=incident.state)

    incident_store.update_incident_state(conn, parsed_id, "mitigated")
    event_store.append_event(
        conn,
        incident_id=parsed_id,
        event_type="human_action",
        payload={
            "action": "apply_fix",
            "remediation_text": diagnosis["remediation_text"],
            "cited_memory_ids": diagnosis.get("cited_memory_ids", []),
        },
    )

    logger.info("incident_fix_applied", incident_id=str(parsed_id))
    body = build_incident_detail(conn, parsed_id)
    return {"status_code": 200, "body": to_jsonable(body)}


def handle_abandon_incident(
    conn: psycopg.Connection, *, headers: dict[str, str], incident_id: str, body: str | None
) -> dict[str, Any]:
    """Handle `POST /incidents/{id}/abandon` (H5, SECURITY.md §8 robustness
    review): a human's way out of a run wedged by an agent-loop bug, a crashed/orphaned
    lease, or a triage nobody is going to finish. Force-transitions the incident straight to
    `stale` — "no longer being pursued" — bypassing the agent entirely.

    Distinct from `resolve` (a confirmed fix, FR-12) and from the agent's own `mark_state`
    enum (which can never reach `resolved`, by design): `stale` is deliberately the ONE
    target already reachable from every non-terminal state
    (`memory/state_transitions.py::ALLOWED_TRANSITIONS` — `open`, `diagnosing`,
    `awaiting_human`, and `mitigated` all already allow `-> stale`), so this endpoint never
    needs its own bespoke transition rule. VERIFIED live: abandoning an ALREADY-`stale`
    incident is a 200, not a 409 — `stale -> stale` is a self-transition, and
    `memory/state_transitions.py::is_noop_transition` treats a self-transition as an
    idempotent no-op even from a terminal state (that's what makes replaying a checkpointed
    `mark_state` step safe, and it applies here too, deliberately or not). This endpoint can
    only itself 409 when the incident is already `resolved` or `failed` — the two terminal
    states `stale` is NOT one of.

    Raises:
        NotFoundError: no such incident (404).
        ConflictError: the incident is already `resolved` or `failed` — bubbles up from
            `memory.state_transitions.InvalidTransitionError`, mapped in the router (409).
            Abandoning an already-`stale` incident is NOT an error (200, no-op — see above).
    """
    authenticate(headers)
    parsed_id = _parse_incident_id(incident_id)
    request = _parse_body(body, AbandonRequest) if body else AbandonRequest()

    incident = incident_store.get_incident(conn, parsed_id)
    if incident is None:
        raise NotFoundError(f"incident {incident_id} not found")

    incident, _changed = incident_store.update_incident_state(conn, parsed_id, "stale")
    event_store.append_event(
        conn,
        incident_id=parsed_id,
        event_type="human_action",
        payload={"action": "abandon", "reason": request.reason},
    )

    logger.info("incident_abandoned", incident_id=str(parsed_id))
    return {"status_code": 200, "body": to_jsonable({"incident": incident})}


__all__ = [
    "handle_abandon_incident",
    "handle_acknowledge_incident",
    "handle_apply_fix",
    "handle_resolve_incident",
]
