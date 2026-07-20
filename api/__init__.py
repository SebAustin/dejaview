"""DejaView ingest + read + human-action API (PLAN.md §2.1 `api/`).

`api/router.py::route` is the single dispatch point; `api/app.py::lambda_handler` is the
deployed Lambda Function URL entrypoint, `api/local_server.py` a local dev equivalent.
"""

from __future__ import annotations

__all__: list[str] = []
