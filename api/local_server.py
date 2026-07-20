"""Local dev HTTP server — so the dashboard (and `chaos/`) can hit the API before any Lambda
exists (PLAN.md milestone note: "Local dev server entrypoint... so the dashboard can hit it
before Lambda exists"). NOT the deployed runtime; `api/app.py::lambda_handler` is.

Run: `uv run python -m api.local_server` (reads `DATABASE_URL`/`API_KEY`/etc. from the
environment — see `.env.example`).
"""

from __future__ import annotations

import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from api.agent_invoker import ThreadAgentInvoker
from api.router import route
from memory.connection import connect
from memory.logging_config import get_logger

logger = get_logger(__name__)

DEFAULT_PORT = int(os.environ.get("API_LOCAL_PORT", "8080"))
DEFAULT_HOST = os.environ.get("API_LOCAL_HOST", "127.0.0.1")


def _llm_client_factory() -> Any:
    from agent.bedrock_client import BedrockLLMClient

    return BedrockLLMClient()


class _Handler(BaseHTTPRequestHandler):
    """Translates a raw HTTP request into a Lambda Function URL-shaped event and back."""

    dsn: str = ""
    agent_invoker: ThreadAgentInvoker | None = None

    def _handle(self, method: str) -> None:
        length = int(self.headers.get("content-length") or 0)
        raw_body = self.rfile.read(length).decode("utf-8") if length else None
        split = urlsplit(self.path)
        query_params = dict(parse_qsl(split.query))
        event = {
            "requestContext": {"http": {"method": method}},
            "rawPath": split.path,
            "headers": dict(self.headers.items()),
            "queryStringParameters": query_params or None,
            "body": raw_body,
        }
        conn = connect(dsn=self.dsn, autocommit=False)
        try:
            assert self.agent_invoker is not None  # set by run_server before serving
            response = route(
                event, conn=conn, agent_invoker=self.agent_invoker, llm_client=_llm_client_factory()
            )
        finally:
            conn.close()
        self.send_response(response["statusCode"])
        for key, value in response["headers"].items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write((response["body"] or "").encode("utf-8"))

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_OPTIONS(self) -> None:
        self._handle("OPTIONS")

    def log_message(self, log_format: str, *args: Any) -> None:
        logger.info("http_request", detail=log_format % args)


def run_server(*, dsn: str, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    """Start the blocking local dev server. Ctrl+C to stop."""
    _Handler.dsn = dsn
    _Handler.agent_invoker = ThreadAgentInvoker(dsn=dsn, llm_client_factory=_llm_client_factory)
    server = ThreadingHTTPServer((host, port), _Handler)
    logger.info("api_local_server_starting", host=host, port=port)
    server.serve_forever()


if __name__ == "__main__":
    run_server(dsn=os.environ["DATABASE_URL"])
