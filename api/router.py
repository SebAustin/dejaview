"""Routes a Lambda Function URL-shaped event to a handler and back to a response (PLAN.md
§2.1/§2.4 — Function URL, not API Gateway, so routing is in-code).

Also the single place that maps every raised error (typed `ApiError`s, plus a few
`memory/`-layer exceptions that don't know about HTTP) to a status code — no handler needs
its own `try/except -> status` boilerplate (NFR-3 consistency).
"""

from __future__ import annotations

import json
import re
from typing import Any

from api import config
from api.actions import (
    handle_abandon_incident,
    handle_acknowledge_incident,
    handle_apply_fix,
    handle_resolve_incident,
)
from api.agent_invoker import AgentInvoker
from api.errors import ApiError, ConflictError, NotFoundError
from api.incidents import handle_get_incident, handle_list_incidents
from api.ingest import handle_create_incident
from memory.incident_store import IncidentNotFoundError
from memory.incident_store import ValidationError as IncidentValidationError
from memory.logging_config import get_logger
from memory.state_transitions import InvalidTransitionError, UnknownStateError

logger = get_logger(__name__)

_INCIDENT_ID_RE = r"(?P<incident_id>[^/]+)"
_COLLECTION_RE = re.compile(r"^/incidents/?$")
_DETAIL_RE = re.compile(rf"^/incidents/{_INCIDENT_ID_RE}/?$")
_RESOLVE_RE = re.compile(rf"^/incidents/{_INCIDENT_ID_RE}/resolve/?$")
_ACKNOWLEDGE_RE = re.compile(rf"^/incidents/{_INCIDENT_ID_RE}/acknowledge/?$")
_APPLY_FIX_RE = re.compile(rf"^/incidents/{_INCIDENT_ID_RE}/apply-fix/?$")
_ABANDON_RE = re.compile(rf"^/incidents/{_INCIDENT_ID_RE}/abandon/?$")


def _method(event: dict[str, Any]) -> str:
    """Extract the HTTP method from either a Function URL v2.0 event or a plain test dict."""
    http = event.get("requestContext", {}).get("http", {})
    return (http.get("method") or event.get("httpMethod") or "GET").upper()


def _path(event: dict[str, Any]) -> str:
    return event.get("rawPath") or event.get("path") or "/"


def build_response(
    status_code: int, body: Any, *, extra_headers: dict[str, str] | None = None
) -> dict[str, Any]:
    """Build a Lambda Function URL-shaped HTTP response."""
    headers = {
        "content-type": "application/json",
        "access-control-allow-origin": config.CORS_ALLOWED_ORIGIN,
        "access-control-allow-headers": "content-type,x-api-key",
        "access-control-allow-methods": "GET,POST,OPTIONS",
    }
    headers.update(extra_headers or {})
    return {
        "statusCode": status_code,
        "headers": headers,
        "body": "" if body is None else json.dumps(body),
        "isBase64Encoded": False,
    }


def route(
    event: dict[str, Any], *, conn: Any, agent_invoker: AgentInvoker, llm_client: Any
) -> dict[str, Any]:
    """Dispatch one request event to the matching handler.

    Args:
        event: A Lambda Function URL v2.0 event (or an equivalent plain dict — see
            `api/local_server.py`).
        conn: An open psycopg connection.
        agent_invoker: How to kick off the agent loop after `POST /incidents`.
        llm_client: Used for the embedding call in `POST /incidents/{id}/resolve`.

    Returns:
        A Lambda Function URL-shaped response dict (`statusCode`/`headers`/`body`).
    """
    method = _method(event)
    path = _path(event)
    headers = {k: v for k, v in (event.get("headers") or {}).items() if v is not None}
    query_params = event.get("queryStringParameters") or {}
    body = event.get("body")

    if method == "OPTIONS":
        return build_response(204, None)

    try:
        result = _dispatch(
            method, path, headers, query_params, body, conn, agent_invoker, llm_client
        )
    except ApiError as exc:
        logger.warning(
            "api_error",
            status_code=exc.status_code,
            error_detail=exc.message,
            path=path,
            method=method,
        )
        body: dict[str, Any] = {"error": exc.message}
        if isinstance(exc, ConflictError) and exc.current_state is not None:
            # Matches the InvalidTransitionError 409 handler's shape below — SECURITY.md
            # §8 H5's "409s carry a structured current_state field" now holds for every
            # ConflictError raise site that has a current state to report, not just the
            # state-transition one (api/actions.py::handle_apply_fix, at least, does).
            body["current_state"] = exc.current_state
        return build_response(exc.status_code, body)
    except InvalidTransitionError as exc:
        # H5 (SECURITY.md §8 robustness review): build an explicit, friendly
        # message from the exception's OWN `current`/`target` attributes rather than
        # forwarding `str(exc)`'s raw internal wording — still names the current state (so a
        # human/dashboard sees exactly why the action 409'd), just not as "leaked Python
        # exception text".
        message = (
            f"incident is currently {exc.current!r}; it cannot be transitioned to "
            f"{exc.target!r} from there"
        )
        return build_response(409, {"error": message, "current_state": exc.current})
    except UnknownStateError as exc:
        return build_response(409, {"error": str(exc)})
    except IncidentNotFoundError as exc:
        # Must be checked BEFORE IncidentValidationError: IncidentNotFoundError subclasses
        # it, and a genuine "this id doesn't exist" case is a 404, not a 422 (M7).
        return build_response(NotFoundError(str(exc)).status_code, {"error": str(exc)})
    except IncidentValidationError as exc:
        # M7 (SECURITY.md §8 robustness review): bad input shape (invalid
        # severity, empty title, non-positive limit, ...) is a 422, never a 404 — the old
        # blanket "any ValidationError -> 404" mapping made unrelated validation failures
        # masquerade as "not found".
        return build_response(422, {"error": str(exc)})
    except Exception:
        logger.exception("unhandled_api_error", path=path, method=method)
        return build_response(500, {"error": "internal server error"})

    return build_response(result["status_code"], result["body"])


def _dispatch(
    method: str,
    path: str,
    headers: dict[str, str],
    query_params: dict[str, str],
    body: str | None,
    conn: Any,
    agent_invoker: AgentInvoker,
    llm_client: Any,
) -> dict[str, Any]:
    if method == "POST" and _COLLECTION_RE.match(path):
        return handle_create_incident(conn, headers=headers, body=body, agent_invoker=agent_invoker)
    if method == "GET" and _COLLECTION_RE.match(path):
        return handle_list_incidents(conn, headers=headers, query_params=query_params)
    # Order matters: the more specific `/incidents/{id}/...` action routes must be checked
    # before the bare `/incidents/{id}` detail route, since `{id}` matches greedily.
    if method == "POST" and (match := _RESOLVE_RE.match(path)):
        return handle_resolve_incident(
            conn,
            headers=headers,
            incident_id=match["incident_id"],
            body=body,
            llm_client=llm_client,
        )
    if method == "POST" and (match := _ACKNOWLEDGE_RE.match(path)):
        return handle_acknowledge_incident(
            conn, headers=headers, incident_id=match["incident_id"], body=body
        )
    if method == "POST" and (match := _APPLY_FIX_RE.match(path)):
        return handle_apply_fix(conn, headers=headers, incident_id=match["incident_id"])
    if method == "POST" and (match := _ABANDON_RE.match(path)):
        return handle_abandon_incident(
            conn, headers=headers, incident_id=match["incident_id"], body=body
        )
    if method == "GET" and (match := _DETAIL_RE.match(path)):
        return handle_get_incident(conn, headers=headers, incident_id=match["incident_id"])
    if method == "GET" and path in ("/", "/health", "/healthz"):
        return {"status_code": 200, "body": {"status": "ok"}}
    raise NotFoundError(f"no route for {method} {path}")


__all__ = ["build_response", "route"]
