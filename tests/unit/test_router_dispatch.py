"""Unit tests for `api.router`'s pure request-shape logic (no DB — full dispatch is covered
by `tests/integration/test_api_*.py`).
"""

from __future__ import annotations

from api.agent_invoker import RecordingAgentInvoker
from api.router import _method, _path, build_response, route


def test_method_reads_function_url_v2_shape() -> None:
    event = {"requestContext": {"http": {"method": "post"}}}
    assert _method(event) == "POST"


def test_method_falls_back_to_http_method_key() -> None:
    assert _method({"httpMethod": "get"}) == "GET"


def test_method_defaults_to_get() -> None:
    assert _method({}) == "GET"


def test_path_reads_raw_path_or_path_key() -> None:
    assert _path({"rawPath": "/incidents"}) == "/incidents"
    assert _path({"path": "/incidents"}) == "/incidents"
    assert _path({}) == "/"


def test_build_response_includes_cors_and_content_type_headers() -> None:
    response = build_response(200, {"ok": True})
    assert response["statusCode"] == 200
    assert response["headers"]["content-type"] == "application/json"
    assert "access-control-allow-origin" in response["headers"]
    assert response["body"] == '{"ok": true}'


def test_build_response_with_none_body_produces_empty_string_body() -> None:
    response = build_response(204, None)
    assert response["body"] == ""


def test_options_request_short_circuits_to_204_without_touching_conn_or_db() -> None:
    event = {"requestContext": {"http": {"method": "OPTIONS"}}, "rawPath": "/incidents"}
    response = route(event, conn=None, agent_invoker=RecordingAgentInvoker(), llm_client=None)
    assert response["statusCode"] == 204


def test_unknown_route_returns_404_without_touching_conn() -> None:
    event = {"requestContext": {"http": {"method": "DELETE"}}, "rawPath": "/nope"}
    response = route(event, conn=None, agent_invoker=RecordingAgentInvoker(), llm_client=None)
    assert response["statusCode"] == 404


def test_health_check_route_returns_200_without_touching_conn() -> None:
    event = {"requestContext": {"http": {"method": "GET"}}, "rawPath": "/health"}
    response = route(event, conn=None, agent_invoker=RecordingAgentInvoker(), llm_client=None)
    assert response["statusCode"] == 200
