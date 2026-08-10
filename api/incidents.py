"""`GET /incidents` and `GET /incidents/{id}` — dashboard read endpoints (FR-8, FR-9).

Authenticated like every other handler, but NEVER counted against the daily invocation
ceiling (§9) — polling the dashboard must not be able to exhaust a demo key; only
`POST /incidents` (which actually triggers an agent run) does.

`build_incident_detail` is also reused by `api/actions.py::handle_apply_fix`, which returns
the same detail shape after mutating state (per the frontend contract in
`web/src/lib/api/types.ts`: `applySuggestedFix` -> `Promise<IncidentDetailResponse>`).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

from agent.memory_selection import best_procedural_fix
from api.auth import authenticate
from api.errors import BadRequestError, NotFoundError
from api.serialization import to_jsonable
from memory import event_store, incident_store, resolution_store, run_step_store, run_store

_DEFAULT_LIST_LIMIT = 50
#: M7 (SECURITY.md §8 robustness review): a hard ceiling on `?limit=` so a
#: careless/hostile huge value can't force an unbounded table scan + sort.
_MAX_LIST_LIMIT = 500


def _parse_limit(raw: str | None) -> int:
    """Parse and clamp `?limit=` (M7): a non-integer is a clear 400, not an unhandled 500 —
    and any positive integer is clamped to `_MAX_LIST_LIMIT` rather than rejected outright,
    since "you asked for too many, here's the max" is friendlier than a hard error for an
    otherwise well-formed request.

    Raises:
        BadRequestError: `raw` isn't a parseable integer, or is non-positive.
    """
    if not raw:
        return _DEFAULT_LIST_LIMIT
    try:
        limit = int(raw)
    except ValueError as exc:
        raise BadRequestError(f"limit must be an integer, got {raw!r}") from exc
    if limit < 1:
        raise BadRequestError(f"limit must be positive, got {limit}")
    return min(limit, _MAX_LIST_LIMIT)


def handle_list_incidents(
    conn: psycopg.Connection, *, headers: dict[str, str], query_params: dict[str, str] | None
) -> dict[str, Any]:
    """Handle `GET /incidents?state=&limit=` (FR-8).

    Raises:
        BadRequestError: `limit` isn't a parseable positive integer (422).
    """
    authenticate(headers)
    query_params = query_params or {}
    state = query_params.get("state") or None
    limit = _parse_limit(query_params.get("limit"))

    incidents = incident_store.list_incidents(conn, state=state, limit=limit)
    return {"status_code": 200, "body": to_jsonable({"incidents": list(incidents)})}


def _latest_search_memory_result(steps: list[Any]) -> dict[str, Any] | None:
    """Return the most recent `search_memory` tool call's raw result dict (FR-9's "recalled
    memories" panel) out of the step checkpoints — `search_memory` is a pure read
    (PLAN.md §4.1), so its results only ever live in `agent_run_steps.tool_result`, not in
    `incident_events`. `None` when no run has called `search_memory` yet.
    """
    for step in reversed(steps):
        tool_names = (step.tool_name or "").split(",")
        if "search_memory" not in tool_names:
            continue
        index = tool_names.index("search_memory")
        results = step.tool_result if isinstance(step.tool_result, list) else [step.tool_result]
        if index < len(results) and isinstance(results[index], dict):
            return results[index]
    return None


def _project_memory_matches(raw_matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse `search_memory`'s raw `matches` list into one dashboard card per RECALLED
    INCIDENT (FR-9's "Recalled Memories" panel), pulling each card's "what fixed it last
    time" text from its linked PROCEDURAL sibling rather than its own (often episodic/
    symptom) content.

    Live-observed regression this fixes: `agent/tools.py::_search_memory` legitimately
    returns a procedural memory as its OWN separate entry in `matches` (labeled
    `retrieved_via: "linked_to_match"`, `memory/vector_store.py::find_procedural_siblings`)
    so the AGENT can ground a remediation on a real fix — see that module's docstring for why
    fix text can't be found by vector search alone. Projecting that list 1:1 into dashboard
    cards rendered EVERY recognized incident TWICE (its episodic and procedural memories as
    two same-similarity cards — a linked entry has no cosine distance of its own, so the pair
    look like duplicates) and showed the SYMPTOM as the episodic card's "what fixed it"
    callout, because that callout used to fall back to the card's own `content`.

    The dashboard (unlike the agent) wants a different shape: one card per incident, with the
    genuine cosine similarity of whichever match in that group came from a real vector search
    (never a fabricated one for a linked entry), plus a `resolution` field populated from
    `agent.memory_selection.best_procedural_fix` — the SAME "is there an actual recorded fix"
    policy the agent itself uses to avoid grounding on a symptom. `resolution` is `None` when
    no procedural sibling was recalled for that incident; callers MUST NOT fall back to the
    card's own `content` in that case (that fallback is precisely the defect being fixed).

    `agent/tools.py`'s tool-result shape (what the MODEL sees) is untouched — this function
    only reshapes the copy `api/incidents.py` hands to the dashboard.

    Args:
        raw_matches: The `matches` list exactly as persisted by `agent.tools._search_memory`.

    Returns:
        One dict per recalled incident (plus one per memory with no `source_incident_id`,
        which can't be grouped), each `raw_matches` entry's fields plus `resolution`: either
        `{"memory_id": str, "text": str}` (the procedural sibling) or `None`.
    """
    grouped: dict[str, list[dict[str, Any]]] = {}
    ungrouped: list[dict[str, Any]] = []
    for match in raw_matches:
        source_id = match.get("source_incident_id")
        if source_id:
            grouped.setdefault(source_id, []).append(match)
        else:
            ungrouped.append(match)

    projected: list[dict[str, Any]] = []
    for group in grouped.values():
        # The card's own similarity/content must come from a match a vector search actually
        # found (never a `linked_to_match` entry, whose "similarity" is copied from whichever
        # match linked it in — honest for that purpose, but not this incident's own score).
        # Every group is guaranteed at least one such match: a `linked_to_match` entry only
        # exists because SOME vector-search match in this group had this `source_incident_id`
        # (`agent.tools._procedural_sibling_matches_json`).
        vector_search_matches = [m for m in group if m.get("retrieved_via") == "vector_search"]
        candidates = vector_search_matches or group
        primary = max(candidates, key=lambda m: m.get("similarity", 0.0))

        fix = best_procedural_fix(group, primary)
        resolution = (
            {"memory_id": fix["id"], "text": fix["content"]}
            if fix is not None and fix.get("id") != primary.get("id")
            else None
        )
        projected.append({**primary, "resolution": resolution})

    for match in ungrouped:
        projected.append({**match, "resolution": None})

    return projected


def _extract_memory_matches(steps: list[Any]) -> list[dict[str, Any]]:
    """The recalled-memory matches from the most recent `search_memory` call, collapsed to one
    dashboard card per recognized incident (`_project_memory_matches`), or `[]` if no run has
    called `search_memory` yet.
    """
    result = _latest_search_memory_result(steps)
    raw_matches = result.get("matches", []) if result else []
    return _project_memory_matches(raw_matches)


def _extract_recall_latency_ms(steps: list[Any]) -> float | None:
    """Wall-clock milliseconds the most recent `search_memory` recall took (bug fix: this
    used to be hardcoded `None`, which left the dashboard's "Recalled Memories" panel stuck
    in its skeleton state forever — `agent/tools.py::_search_memory` now times the recall
    and persists it in the same tool-result payload `_extract_memory_matches` already reads).
    `None` when no run has called `search_memory` yet (never recalled, not "recalled in 0ms").
    """
    result = _latest_search_memory_result(steps)
    return result.get("recall_latency_ms") if result else None


def _extract_diagnosis(events: list[Any]) -> dict[str, Any] | None:
    """Aggregate the latest `propose_diagnosis`/`propose_remediation` write-descriptors
    (`agent_message` events tagged `kind: diagnosis`/`kind: remediation`) into the
    dashboard-ergonomic shape the frontend expects (`web/src/lib/api/types.ts::Diagnosis`).
    """
    latest_diagnosis: dict[str, Any] | None = None
    latest_remediation: dict[str, Any] | None = None
    for event in events:  # `events` is seq-ascending; later entries win.
        payload = event.payload if isinstance(event.payload, dict) else {}
        if event.event_type != "agent_message":
            continue
        if payload.get("kind") == "diagnosis":
            latest_diagnosis = payload
        elif payload.get("kind") == "remediation":
            latest_remediation = payload
    if latest_diagnosis is None:
        return None
    return {
        "text": latest_diagnosis.get("text"),
        "remediation_text": latest_remediation.get("text") if latest_remediation else None,
        "cited_memory_ids": latest_diagnosis.get("cited_memory_ids", []),
        "confidence": latest_diagnosis.get("confidence"),
    }


def build_incident_detail(conn: psycopg.Connection, incident_id: UUID) -> dict[str, Any] | None:
    """Assemble the full FR-9 detail view for one incident, or `None` if it doesn't exist.

    Superset of the frontend's inferred `IncidentDetailResponse` (`memory_matches`,
    `diagnosis`, `agent_run`, `recall_latency_ms`) plus additional fields (`resolutions`,
    `agent_run_steps`) that aren't in that speculative type but are useful/harmless for any
    caller that reads by field name.
    """
    incident = incident_store.get_incident(conn, incident_id)
    if incident is None:
        return None

    events = list(event_store.list_events(conn, incident_id))
    resolutions = resolution_store.get_resolutions_for_incident(conn, incident_id)
    latest_run = run_store.get_latest_run_for_incident(conn, incident_id)
    steps = list(run_step_store.get_run_steps(conn, latest_run.id)) if latest_run else []

    return {
        "incident": incident,
        "events": events,
        "resolutions": list(resolutions),
        "agent_run": latest_run,
        "agent_run_steps": steps,
        "memory_matches": _extract_memory_matches(steps),
        "diagnosis": _extract_diagnosis(events),
        "recall_latency_ms": _extract_recall_latency_ms(steps),
    }


def handle_get_incident(
    conn: psycopg.Connection, *, headers: dict[str, str], incident_id: str
) -> dict[str, Any]:
    """Handle `GET /incidents/{id}` — full detail view (FR-9).

    Raises:
        NotFoundError: no incident with that id (404).
    """
    authenticate(headers)
    try:
        parsed_id = UUID(incident_id)
    except ValueError as exc:
        raise NotFoundError(f"invalid incident id: {incident_id}") from exc

    body = build_incident_detail(conn, parsed_id)
    if body is None:
        raise NotFoundError(f"incident {incident_id} not found")
    return {"status_code": 200, "body": to_jsonable(body)}


__all__ = [
    "_extract_diagnosis",
    "build_incident_detail",
    "handle_get_incident",
    "handle_list_incidents",
]
