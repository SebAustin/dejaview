"""API configuration, read once from the environment (PLAN.md §9)."""

from __future__ import annotations

import os

#: Single shared demo key (A-5/NFR-10). Constant-time-compared in `api/auth.py`; never
#: logged. Deployed: read from SSM at cold start (§9); local: from `.env`.
API_KEY = os.environ.get("API_KEY", "")

#: Per-key daily invocation ceiling (§9) — only endpoints that trigger an agent run (i.e.
#: ingest) count against it; read-only GETs never do.
DAILY_INVOCATION_CEILING = int(os.environ.get("DAILY_INVOCATION_CEILING", "200"))

#: CORS origin allow-list — locked to the CloudFront dashboard origin in production; `*`
#: only as a permissive local-dev default (never set this way in `.env` for a deployment).
CORS_ALLOWED_ORIGIN = os.environ.get("CORS_ALLOWED_ORIGIN", "*")
