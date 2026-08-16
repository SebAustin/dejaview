"""Pure evidence-collection for B6 (memory vs no-memory), B7 (it survives failure), and B8
(the loop closes).

No printing, no sleeping — see `scripts/demo_video/beats_memory.py`'s module docstring for
the pattern this follows.
"""

from __future__ import annotations

import json
from uuid import UUID

import psycopg

from agent.fake_client import FakeLLMClient, SimulatedCrashError, fake_embed, tool_use_turn
from agent.loop import run_agent_loop
from chaos.baseline import format_comparison, run_baseline_comparison
from memory import event_store, incident_store, run_step_store, run_store, vector_store
from scripts.demo_video.evidence import BaselineEvidence, LoopClosesEvidence, ResumabilityEvidence

#: The scripted turn sequence B7 replays — search memory, diagnose, remediate, hand off to a
#: human — the same shape `tests/integration/test_resumability.py` uses, so this beat's
#: honesty rests on the same, already-reviewed mechanics.
_RESUMABILITY_SCRIPT = [
    tool_use_turn([("search_memory", {"query_text": "connection pool exhausted"})]),
    tool_use_turn(
        [
            (
                "propose_diagnosis",
                {"text": "pool exhaustion", "cited_memory_ids": [], "confidence": 0.6},
            )
        ]
    ),
    tool_use_turn(
        [("propose_remediation", {"text": "raise max_connections", "cited_memory_ids": []})]
    ),
    tool_use_turn([("mark_state", {"new_state": "awaiting_human", "reason": "ready"})]),
]

_RESUMABILITY_CRASH_AFTER = 2

_RESUMABILITY_METHOD_NOTE = (
    "In-process simulated crash (a scripted exception raised mid-converse(), never caught by "
    "agent/loop.py's own error handling by design) plus a SQL lease-expiry fast-forward — the "
    "exact mechanics tests/integration/test_resumability.py already gates on, not an OS-level "
    "kill -9 of a separate process. The resumed invocation uses a FRESH holder id and reads "
    "state from CockroachDB alone (agent_run_steps), the same property a real killed Lambda "
    "container relies on when a new one picks up the lease."
)


def collect_baseline(conn: psycopg.Connection, *, api_key: str) -> BaselineEvidence:
    """B6: run the SC-1 incident through the real agent loop twice — memory offered, then
    memory genuinely withheld from `toolConfig` — against the same seeded database."""
    result = run_baseline_comparison(conn, api_key=api_key)
    return BaselineEvidence(
        comparison=result.to_dict(),
        formatted_table=format_comparison(result),
        memory_arm_cited_precedent=result.memory_arm.cited_prior_incident,
        no_memory_arm_cited_nothing=not result.no_memory_arm.cited_prior_incident,
    )


def collect_resumability(
    conn: psycopg.Connection, *, holder_prefix: str = "demo-video"
) -> ResumabilityEvidence:
    """B7: kill a run mid-flight (a scripted exception, see `_RESUMABILITY_METHOD_NOTE`),
    show the checkpoint rows, resume, and prove zero duplicate side-effects by event count."""
    incident = incident_store.create_incident(
        conn,
        service="checkout-api",
        severity="sev2",
        title="checkout-api connection pool exhausted (resumability demo)",
        description="Database connection pool exhausted, requests timing out.",
    )
    run = run_store.create_run(conn, incident_id=incident.id)
    llm = FakeLLMClient(_RESUMABILITY_SCRIPT, crash_after=_RESUMABILITY_CRASH_AFTER)

    crashed = False
    try:
        run_agent_loop(conn, run.id, llm_client=llm, holder=f"{holder_prefix}-crashed")
    except SimulatedCrashError:
        crashed = True

    steps_before_crash = [s.step_index for s in run_step_store.get_run_steps(conn, run.id)]
    calls_before_resume = llm.call_count

    with conn.cursor() as cur:
        cur.execute(
            "UPDATE dejaview.agent_runs SET locked_until = now() - INTERVAL '1 second' "
            "WHERE id = %s",
            (run.id,),
        )
    conn.commit()

    llm.crash_after = None  # this "fresh container" doesn't crash again
    outcome = run_agent_loop(conn, run.id, llm_client=llm, holder=f"{holder_prefix}-resumed")

    steps_after_resume = [s.step_index for s in run_step_store.get_run_steps(conn, run.id)]
    events = event_store.list_events(conn, incident.id)
    diagnosis_events = [e for e in events if e.payload.get("kind") == "diagnosis"]
    remediation_events = [e for e in events if e.payload.get("kind") == "remediation"]

    return ResumabilityEvidence(
        incident_id=incident.id,
        run_id=run.id,
        crashed_as_expected=crashed,
        crash_after_step=_RESUMABILITY_CRASH_AFTER,
        steps_before_crash=steps_before_crash,
        llm_calls_before_crash=calls_before_resume,
        steps_after_resume=steps_after_resume,
        llm_calls_total=llm.call_count,
        diagnosis_event_count=len(diagnosis_events),
        remediation_event_count=len(remediation_events),
        resumed_successfully=(outcome.status == "finalized"),
        final_incident_state=outcome.final_incident_state,
        no_duplicate_side_effects=(len(diagnosis_events) == 1 and len(remediation_events) == 1),
        method_note=_RESUMABILITY_METHOD_NOTE,
    )


def collect_loop_closes(
    conn: psycopg.Connection, *, incident_id: UUID, api_key: str, resolution_text: str
) -> LoopClosesEvidence:
    """B8: resolve the incident through the real `resolve` endpoint and prove the memory it
    just created is immediately recallable (top match on its own text)."""
    from api.router import route

    event = {
        "requestContext": {"http": {"method": "POST"}},
        "rawPath": f"/incidents/{incident_id}/resolve",
        "headers": {"x-api-key": api_key},
        "body": json.dumps({"resolution_text": resolution_text}),
    }
    response = route(event, conn=conn, agent_invoker=None, llm_client=FakeLLMClient())
    body = json.loads(response["body"]) if response["body"] else {}
    if response["statusCode"] != 200:
        raise RuntimeError(f"resolve failed with {response['statusCode']}: {body}")

    memory_id = body.get("memory_id")
    memory_linked = bool(body.get("memory_linked"))

    matches = vector_store.recall(conn, query_embedding=fake_embed(resolution_text), top_k=5)
    new_match = next((m for m in matches if str(m.id) == str(memory_id)), None)

    return LoopClosesEvidence(
        incident_id=incident_id,
        resolution_text=resolution_text,
        new_memory_id=UUID(memory_id) if memory_id else None,
        memory_linked=memory_linked,
        newly_recallable=(new_match is not None),
        recall_similarity=new_match.similarity if new_match else None,
    )


__all__ = ["collect_baseline", "collect_loop_closes", "collect_resumability"]
