"""Orchestrates the 8 `make demo-video` beats: banner, collect evidence, print it, pause.

Deliberately thin — all real work lives in `beats_memory.py`/`beats_incident.py`/
`beats_resilience.py` (pure, testable) and `printing.py` (pure formatting); this module only
sequences them with `pacing.py`'s banners/pauses/log-quieting.
"""

from __future__ import annotations

import dataclasses
import threading
from typing import Any

from agent.fake_client import RuleBasedLLMClient
from api.local_server import run_server
from chaos.demo_scenario import INCIDENT_B
from chaos.seed import DEFAULT_CORPUS_SIZE, DEFAULT_SEED
from memory import connection as connection_module
from scripts.demo_video import beats_incident, beats_memory, beats_resilience
from scripts.demo_video.evidence import DemoVideoEvidence
from scripts.demo_video.pacing import banner, pause, quiet_logging
from scripts.demo_video.printing import (
    print_baseline,
    print_loop_closes,
    print_memory_before,
    print_new_incident,
    print_recall,
    print_remediation,
    print_resumability,
    print_vector_index,
)
from scripts.local_server_utils import wait_for_health

#: What B8 records as the human's resolution notes for the SC-1 incident — distinct wording
#: from `chaos/seed.py::ANCHOR_RESOLUTION_TEXT` so it's obviously a NEW memory, not a replay
#: of the seeded one, while still confirming the agent's own suggested fix.
DEFAULT_RESOLUTION_NOTE = (
    "Confirmed the agent's suggested fix: raised max_connections on checkout-api and verified "
    "the circuit breaker now trips before the pool exhausts again. Closing as resolved."
)


class DemoVideoError(RuntimeError):
    """Raised when a beat's real work fails — carries whatever evidence WAS captured before
    the failure, so `--json-out` still gets a partial, honest record instead of nothing.
    """

    def __init__(self, message: str, *, partial_evidence: DemoVideoEvidence) -> None:
        super().__init__(message)
        self.partial_evidence = partial_evidence


@dataclasses.dataclass(frozen=True, slots=True)
class DemoRunResult:
    """What `run_full_demo` hands back to `__main__.py` on success."""

    evidence: DemoVideoEvidence
    server_thread: threading.Thread
    base_url: str
    dashboard_incident_url: str


def _server_llm_client_factory() -> Any:
    return RuleBasedLLMClient()


def _start_server(*, dsn: str, host: str, port: int) -> tuple[threading.Thread, str]:
    base_url = f"http://{host}:{port}"
    server_thread = threading.Thread(
        target=run_server,
        kwargs={
            "dsn": dsn,
            "host": host,
            "port": port,
            "llm_client_factory": _server_llm_client_factory,
        },
        daemon=True,
    )
    server_thread.start()
    wait_for_health(base_url, server_thread)
    return server_thread, base_url


def run_full_demo(
    *,
    dsn: str,
    api_key: str,
    seed: int = DEFAULT_SEED,
    corpus_size: int = DEFAULT_CORPUS_SIZE,
    beat_pause: float,
    host: str,
    port: int,
) -> DemoRunResult:
    """Run every beat in order against a real local CockroachDB and a real local API server.

    Raises:
        DemoVideoError: a beat's real work raised — `.partial_evidence` carries every beat
            that DID complete before the failure.
    """
    print()
    print(f"seed used for this run: {seed}")

    conn = connection_module.connect(dsn=dsn, autocommit=False)
    captured: dict[str, Any] = {}
    server_thread: threading.Thread | None = None
    base_url = ""

    try:
        banner("B1 — Memory before")
        with quiet_logging():
            b1 = beats_memory.collect_memory_before(conn, seed=seed, corpus_size=corpus_size)
        print_memory_before(b1)
        captured["b1_memory_before"] = b1
        pause(beat_pause)

        banner("B2 — The vector index is real")
        with quiet_logging():
            b2 = beats_memory.collect_vector_index_proof(conn, query_text=INCIDENT_B.description)
        print_vector_index(b2)
        captured["b2_vector_index"] = b2
        pause(beat_pause)

        print(f"\nStarting the local API server at http://{host}:{port} ...")
        with quiet_logging():
            server_thread, base_url = _start_server(dsn=dsn, host=host, port=port)
        print("server is up.")

        banner("B3 — A new incident arrives")
        with quiet_logging():
            b3 = beats_incident.collect_new_incident(conn, api_key=api_key)
        print_new_incident(b3)
        captured["b3_new_incident"] = b3
        pause(beat_pause)

        with quiet_logging():
            triage = beats_incident.run_triage(
                conn,
                incident_id=b3.incident_id,
                run_id=b3.run_id,
                incident_a_id=b1.anchor_incident_id,
            )

        banner("B4 — The agent recalls")
        with quiet_logging():
            b4 = beats_incident.collect_recall(conn, triage)
        print_recall(b4)
        captured["b4_recall"] = b4
        pause(beat_pause)

        banner("B5 — The fix it proposes is the fix that worked")
        with quiet_logging():
            b5 = beats_incident.collect_remediation(conn, triage)
        print_remediation(b5)
        captured["b5_remediation"] = b5
        pause(beat_pause)

        banner("B6 — Memory vs no-memory, side by side")
        with quiet_logging():
            b6 = beats_resilience.collect_baseline(conn, api_key=api_key)
        print_baseline(b6)
        captured["b6_baseline"] = b6
        pause(beat_pause)

        banner("B7 — It survives failure")
        with quiet_logging():
            b7 = beats_resilience.collect_resumability(conn)
        print_resumability(b7)
        captured["b7_resumability"] = b7
        pause(beat_pause)

        banner("B8 — The loop closes")
        with quiet_logging():
            b8 = beats_resilience.collect_loop_closes(
                conn,
                incident_id=b3.incident_id,
                api_key=api_key,
                resolution_text=DEFAULT_RESOLUTION_NOTE,
            )
        print_loop_closes(b8)
        captured["b8_loop_closes"] = b8
        pause(beat_pause)
    except Exception as exc:
        partial = DemoVideoEvidence(seed=seed, errors=[repr(exc)], **captured)
        raise DemoVideoError(f"demo-video failed: {exc}", partial_evidence=partial) from exc
    finally:
        conn.close()

    evidence = DemoVideoEvidence(seed=seed, **captured)
    assert server_thread is not None  # the try block always reaches _start_server before B3
    dashboard_incident_url = f"{base_url}/incidents/{b3.incident_id}"
    return DemoRunResult(
        evidence=evidence,
        server_thread=server_thread,
        base_url=base_url,
        dashboard_incident_url=dashboard_incident_url,
    )


__all__ = ["DemoRunResult", "DemoVideoError", "run_full_demo"]
