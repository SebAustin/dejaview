"""CLI: fire chaos-generated incidents at a running DejaView API (FR-10).

HTTP mode only — this CLI targets an already-running server (local `api/local_server.py` or
a live deployment). For in-process posting (needed to hold an open DB connection alongside
the fired incidents, e.g. for the scripted demo), see `chaos.client.DirectFunctionPoster`
and `chaos/demo_scenario.py`.

Run: `uv run python -m chaos.cli --count 5 --seed 42 --base-url http://127.0.0.1:8080`
(reads `API_BASE_URL`/`API_KEY` from the environment if the flags are omitted).
"""

from __future__ import annotations

import argparse
import os
import sys
import time

from chaos.client import ChaosPostError, HttpPoster
from chaos.scenarios import SCENARIOS, generate_incidents

DEFAULT_COUNT = 5
DEFAULT_SEED = 20260720
DEFAULT_BASE_URL = "http://127.0.0.1:8080"


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fire chaos incidents at the DejaView ingest API (FR-10)."
    )
    parser.add_argument(
        "--count", type=int, default=DEFAULT_COUNT, help="How many incidents to fire"
    )
    parser.add_argument(
        "--seed", type=int, default=DEFAULT_SEED, help="RNG seed for a reproducible run"
    )
    parser.add_argument(
        "--base-url", default=os.environ.get("API_BASE_URL", DEFAULT_BASE_URL), help="API base URL"
    )
    parser.add_argument("--api-key", default=os.environ.get("API_KEY"), help="x-api-key value")
    parser.add_argument(
        "--scenario", choices=sorted(SCENARIOS), default=None, help="Restrict to one scenario class"
    )
    parser.add_argument(
        "--interval-seconds", type=float, default=0.0, help="Delay between posts (default: none)"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if not args.api_key:
        print("error: --api-key or the API_KEY environment variable is required", file=sys.stderr)
        return 2

    scenario_names = [args.scenario] if args.scenario else None
    incidents = generate_incidents(args.count, seed=args.seed, scenario_names=scenario_names)
    poster = HttpPoster(base_url=args.base_url, api_key=args.api_key)

    for index, incident in enumerate(incidents, start=1):
        try:
            result = poster.post(incident)
        except ChaosPostError as exc:
            print(f"[{index}/{len(incidents)}] FAILED: {exc}", file=sys.stderr)
            return 1
        print(
            f"[{index}/{len(incidents)}] {incident.service} — {incident.title} "
            f"-> incident {result.incident_id} (run {result.run_id})"
        )
        if args.interval_seconds and index < len(incidents):
            time.sleep(args.interval_seconds)
    return 0


if __name__ == "__main__":
    sys.exit(main())
