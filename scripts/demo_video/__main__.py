"""`make demo-video`: a recording-paced presenter mode for the full DejaView hackathon story.

Runs all 8 beats (seeded corpus -> vector-index proof -> new incident -> recall -> proposed
fix -> memory-vs-no-memory -> resumability -> the loop closes) against a real local
CockroachDB, with legible, paced terminal output suitable for screen capture, then leaves the
local API server running so a dashboard/browser can drive the visual half.

Run: `make demo-video` (wraps `uv run python -m scripts.demo_video`). Requires `DATABASE_URL`
and `API_KEY` in the environment (see `.env.example`) and a running, already-migrated
CockroachDB (`make migrate`) — same preconditions as `make demo-local`.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

from api.local_server import DEFAULT_HOST, DEFAULT_PORT
from chaos.seed import DEFAULT_CORPUS_SIZE, DEFAULT_SEED
from scripts.demo_video.pacing import DEFAULT_BEAT_PAUSE_SECONDS, banner
from scripts.demo_video.runner import DemoVideoError, run_full_demo


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Recording-paced presenter mode: runs the full DejaView hackathon story end to "
            "end against a real local CockroachDB, prints evidence for every beat, and "
            "leaves the local API server running for a dashboard/browser to drive."
        )
    )
    parser.add_argument(
        "--beat-pause",
        type=float,
        default=DEFAULT_BEAT_PAUSE_SECONDS,
        help=f"pause (seconds) after each beat's output (default: {DEFAULT_BEAT_PAUSE_SECONDS})",
    )
    parser.add_argument(
        "--no-pause",
        action="store_true",
        help="run with zero pacing pause between beats (CI/gate runs)",
    )
    parser.add_argument(
        "--json-out",
        default=None,
        help="write every beat's captured evidence to this path as JSON",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="deterministic RNG seed")
    parser.add_argument(
        "--corpus-size", type=int, default=DEFAULT_CORPUS_SIZE, help="seeded incident count"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    # Force line-buffered stdout even when piped/redirected (not a TTY), so paced output is
    # visible in real time instead of appearing all at once when the process exits/blocks —
    # same fix `scripts/demo_local.py` already needed.
    sys.stdout.reconfigure(line_buffering=True)
    args = _parse_args(argv)
    beat_pause = 0.0 if args.no_pause else args.beat_pause

    dsn = os.environ.get("DATABASE_URL")
    api_key = os.environ.get("API_KEY")
    if not dsn or not api_key:
        print("error: DATABASE_URL and API_KEY must be set (see .env.example)", file=sys.stderr)
        return 2

    host = os.environ.get("API_LOCAL_HOST", DEFAULT_HOST)
    port = int(os.environ.get("API_LOCAL_PORT", str(DEFAULT_PORT)))

    banner("DejaView — demo-video (recording-paced presenter mode)")

    try:
        result = run_full_demo(
            dsn=dsn,
            api_key=api_key,
            seed=args.seed,
            corpus_size=args.corpus_size,
            beat_pause=beat_pause,
            host=host,
            port=port,
        )
    except DemoVideoError as exc:
        print(f"\n!!! {exc}", file=sys.stderr)
        if args.json_out:
            exc.partial_evidence.write_json(args.json_out)
            print(f"(partial evidence written to {args.json_out})", file=sys.stderr)
        return 1

    if args.json_out:
        result.evidence.write_json(args.json_out)
        print(f"\nWrote full beat evidence to {args.json_out}")

    banner("Demo complete")
    print(f"API base URL:    {result.base_url}")
    print(f"Dashboard URL:   {result.dashboard_incident_url}  (via the API; point web/'s dev")
    print("                 server at this base URL, e.g.")
    print(f"                 `VITE_API_BASE_URL={result.base_url} VITE_API_KEY=*** npm run dev`)")
    print(f"Fire more chaos: uv run python -m chaos.cli --base-url {result.base_url} --api-key ***")
    print()
    print("Server is running — press Ctrl+C to stop.")

    try:
        while True:
            time.sleep(1)
            if not result.server_thread.is_alive():
                print(
                    "error: local API server thread exited unexpectedly — see the traceback "
                    "above (printed by Python's default thread excepthook) for the cause.",
                    file=sys.stderr,
                )
                return 1
    except KeyboardInterrupt:
        print("\nStopping.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
