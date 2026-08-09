"""Robustness tests for `agent.loop.run_agent_loop` (SECURITY.md §8 robustness
review — C1/H2/H3). The review's key finding was that this surface had ZERO coverage: every
existing test scripts a well-formed, one-tool-per-turn `FakeLLMClient` response, so a
malformed model response or a non-lease exception never had a chance to escape unnoticed.
These tests exercise exactly the failure modes the review called out.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg
import pytest

from agent.fake_client import FakeLLMClient, end_turn, tool_use_turn
from agent.loop import run_agent_loop
from memory import event_store, incident_store, run_step_store, run_store

pytestmark = pytest.mark.integration


def _make_incident_and_run(conn: psycopg.Connection):
    incident = incident_store.create_incident(
        conn,
        service="checkout-api",
        severity="sev2",
        title="DB pool exhausted",
        description="Database connection pool exhausted, requests timing out",
    )
    run = run_store.create_run(conn, incident_id=incident.id)
    return incident, run


class _AgingLLMClient:
    """Wraps a real `LLMClient`; every `converse()` call ages the run's lease into the past
    immediately after the inner call returns — simulating "the Converse call itself took so
    long the lease expired while it was in flight", the exact H2 failure mode, WITHOUT a
    real multi-minute sleep in the test.
    """

    def __init__(self, inner: FakeLLMClient, conn: psycopg.Connection, run_id: UUID) -> None:
        self._inner = inner
        self._conn = conn
        self._run_id = run_id

    def embed(self, text: str) -> list[float]:
        return self._inner.embed(text)

    def converse(self, **kwargs: Any):
        result = self._inner.converse(**kwargs)
        with self._conn.cursor() as cur:
            cur.execute(
                "UPDATE dejaview.agent_runs SET locked_until = now() - INTERVAL '1 second' "
                "WHERE id = %s",
                (self._run_id,),
            )
        self._conn.commit()
        return result


# --- C1b (via the loop, not just the tools unit tests): malformed tool input never wedges
# --- the run — the model gets an error tool result and the loop keeps going. -----------------


def test_missing_required_tool_input_key_survives_and_run_does_not_wedge(
    db_conn: psycopg.Connection,
) -> None:
    _incident, run = _make_incident_and_run(db_conn)
    script = [
        tool_use_turn([("propose_diagnosis", {})]),  # missing required "text"
        tool_use_turn([("mark_state", {"new_state": "failed", "reason": "bad tool input"})]),
    ]
    llm = FakeLLMClient(script)

    outcome = run_agent_loop(db_conn, run.id, llm_client=llm, holder="h1")

    assert outcome.status == "finalized"
    assert outcome.final_incident_state == "failed"
    final_run = run_store.get_run(db_conn, run.id)
    assert final_run.status != "running"
    assert final_run.locked_by is None

    steps = run_step_store.get_run_steps(db_conn, run.id)
    first_result = steps[0].tool_result
    first_result = first_result[0] if isinstance(first_result, list) else first_result
    assert first_result["error"] is True


def test_non_integer_top_k_survives_and_run_does_not_wedge(db_conn: psycopg.Connection) -> None:
    _incident, run = _make_incident_and_run(db_conn)
    script = [
        tool_use_turn([("search_memory", {"query_text": "pool exhausted", "top_k": "five"})]),
        tool_use_turn([("mark_state", {"new_state": "failed", "reason": "no precedent found"})]),
    ]
    llm = FakeLLMClient(script)

    outcome = run_agent_loop(db_conn, run.id, llm_client=llm, holder="h1")

    # M6: an unparseable top_k falls back to the default rather than erroring the tool call —
    # so this step succeeds normally (unlike the missing-key case above).
    assert outcome.status == "finalized"
    assert outcome.final_incident_state == "failed"
    final_run = run_store.get_run(db_conn, run.id)
    assert final_run.status != "running"


def test_unknown_tool_name_survives_and_run_does_not_wedge(db_conn: psycopg.Connection) -> None:
    _incident, run = _make_incident_and_run(db_conn)
    script = [
        tool_use_turn([("delete_everything", {"target": "prod"})]),
        tool_use_turn([("mark_state", {"new_state": "failed", "reason": "confused model"})]),
    ]
    llm = FakeLLMClient(script)

    outcome = run_agent_loop(db_conn, run.id, llm_client=llm, holder="h1")

    assert outcome.status == "finalized"
    assert outcome.final_incident_state == "failed"
    final_run = run_store.get_run(db_conn, run.id)
    assert final_run.status != "running"
    assert final_run.locked_by is None

    steps = run_step_store.get_run_steps(db_conn, run.id)
    first_result = steps[0].tool_result
    first_result = first_result[0] if isinstance(first_result, list) else first_result
    assert first_result["error"] is True
    assert "delete_everything" in first_result["message"]


# --- `tool_names` withholding is a REAL control, not a structural one: the schema is
# --- genuinely absent from toolConfig, and a model that calls the withheld tool anyway gets
# --- an error result with NO vector recall performed (defense in depth, C1b). --------------


def test_run_agent_loop_rejects_unknown_tool_names(db_conn: psycopg.Connection) -> None:
    _incident, run = _make_incident_and_run(db_conn)
    llm = FakeLLMClient([end_turn("should never be called")])

    with pytest.raises(ValueError, match="unknown tool_names"):
        run_agent_loop(
            db_conn, run.id, llm_client=llm, holder="h1", tool_names=frozenset({"not_a_tool"})
        )

    # Nothing was claimed/mutated — the boundary check fails before any lease is taken.
    assert llm.call_count == 0
    assert run_store.get_run(db_conn, run.id).locked_by is None


def test_search_memory_withheld_from_tool_config_and_a_model_calling_it_anyway_gets_an_error(
    db_conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The genuine no-memory control `chaos/baseline.py` now relies on: `tool_names` must
    actually narrow what's offered to `llm_client.converse()` (not just rely on a
    well-behaved fake client never emitting the call), AND `execute_tool` must refuse the
    tool even if a model calls it anyway — a real Bedrock model doesn't have to respect
    `toolConfig` any more than these deterministic fakes do.
    """
    _incident, run = _make_incident_and_run(db_conn)

    def _recall_must_not_be_called(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("vector_store.recall must never run when search_memory is withheld")

    # Proves "no vector recall occurred" directly, rather than just inferring it from the
    # tool result shape.
    monkeypatch.setattr("agent.tools.vector_store.recall", _recall_must_not_be_called)

    # A model that (wrongly) tries to call search_memory anyway, despite it being withheld.
    inner = FakeLLMClient(
        [
            tool_use_turn([("search_memory", {"query_text": "connection pool exhausted"})]),
            tool_use_turn([("mark_state", {"new_state": "failed", "reason": "withheld tool"})]),
        ]
    )
    recording = _ToolConfigRecordingClient(inner)
    no_memory_tools = frozenset(
        {"get_incident", "append_event", "propose_diagnosis", "propose_remediation", "mark_state"}
    )

    outcome = run_agent_loop(
        db_conn, run.id, llm_client=recording, holder="h1", tool_names=no_memory_tools
    )

    # 1. search_memory's schema was genuinely never offered to the model.
    assert recording.tools_offered
    for offered in recording.tools_offered:
        assert "search_memory" not in {spec["toolSpec"]["name"] for spec in offered}

    # 2. The run does not wedge — it finalizes cleanly despite the withheld-tool attempt.
    assert outcome.status == "finalized"
    assert outcome.final_incident_state == "failed"
    final_run = run_store.get_run(db_conn, run.id)
    assert final_run.status != "running"
    assert final_run.locked_by is None

    # 3. The model's search_memory attempt got an error tool result, not a real recall.
    steps = run_step_store.get_run_steps(db_conn, run.id)
    first_result = steps[0].tool_result
    first_result = first_result[0] if isinstance(first_result, list) else first_result
    assert first_result["error"] is True
    assert "search_memory" in first_result["message"]
    assert "matches" not in first_result


class _ToolConfigRecordingClient:
    """Wraps a real `LLMClient`; records the `tools` argument every `converse()` call
    actually received, so a test can assert on what `toolConfig` a model was genuinely
    offered — not just on the fake client's own choice of what to call.
    """

    def __init__(self, inner: FakeLLMClient) -> None:
        self._inner = inner
        self.tools_offered: list[list[dict[str, Any]]] = []

    def embed(self, text: str) -> list[float]:
        return self._inner.embed(text)

    def converse(self, *, tools: list[dict[str, Any]], **kwargs: Any):
        self.tools_offered.append(tools)
        return self._inner.converse(tools=tools, **kwargs)


# --- C1a: a genuine infrastructure failure (Bedrock, DB) ends the run `failed`, never
# --- leaves it `running`. ---------------------------------------------------------------


def test_bedrock_converse_exception_ends_run_failed_with_lease_released(
    db_conn: psycopg.Connection,
) -> None:
    """The CRITICAL defect a solution-verifier live-reproduced: `llm_client.converse()`
    itself raising (a Bedrock `ThrottlingException`, a connect/read timeout, M8's own
    `BedrockResponseError`) was UNGUARDED — the exception escaped `run_agent_loop`
    entirely, leaving `status='running'` with a still-held lease and no recovery path. The
    verifier's exact repro: a real local CockroachDB, an `LLMClient` whose `converse()`
    raises `RuntimeError("Bedrock ThrottlingException: rate exceeded")` -> "exception
    escaped run_agent_loop", "final run status: running", "final locked_by: h1". This test
    asserts the opposite of every one of those three observations.
    """
    _incident, run = _make_incident_and_run(db_conn)
    llm = FakeLLMClient(
        raise_on_converse=RuntimeError("Bedrock ThrottlingException: rate exceeded")
    )

    outcome = run_agent_loop(db_conn, run.id, llm_client=llm, holder="h1")  # must not raise

    assert outcome.status == "failed"
    final_run = run_store.get_run(db_conn, run.id)
    assert final_run.status == "failed"
    assert final_run.status != "running"
    assert final_run.locked_by is None  # lease released, not left dangling

    events = event_store.list_events(db_conn, run.incident_id)
    error_events = [e for e in events if e.payload.get("kind") == "step_error"]
    assert len(error_events) == 1
    assert "ThrottlingException" in error_events[0].payload["message"]


def test_missing_incident_ends_run_failed_with_lease_released(
    db_conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`agent/loop.py` treats `incident_store.get_incident` returning `None` (a
    data-integrity boundary that should be unreachable through this app's own code paths —
    incidents are never deleted, and `agent_runs.incident_id` has its own DB-level FK) as
    another failure surface the run must never be left `running` for. Monkeypatches
    `get_incident` directly rather than bypassing the real FK constraint, since defeating
    `agent_runs.incident_id`'s own FK isn't something this app ever legitimately needs to
    do to exercise this path.
    """
    _incident, run = _make_incident_and_run(db_conn)
    monkeypatch.setattr("agent.loop.incident_store.get_incident", lambda *_a, **_k: None)
    llm = FakeLLMClient([])

    outcome = run_agent_loop(db_conn, run.id, llm_client=llm, holder="h1")  # must not raise

    assert outcome.status == "failed"
    final_run = run_store.get_run(db_conn, run.id)
    assert final_run.status == "failed"
    assert final_run.locked_by is None
    assert llm.call_count == 0  # never reached Converse


def test_failure_rebuilding_messages_before_first_converse_ends_run_failed(
    db_conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A genuine infra failure in the pre-loop setup (fetching checkpointed steps,
    rebuilding message history, building the system prompt) — all BEFORE the first
    Converse call and previously outside any try/except — must also never leave the run
    `running`.
    """
    _incident, run = _make_incident_and_run(db_conn)

    def _boom(*_args: Any, **_kwargs: Any) -> None:
        raise psycopg.OperationalError("simulated connection reset rebuilding messages")

    monkeypatch.setattr("agent.loop.run_step_store.get_run_steps", _boom)
    llm = FakeLLMClient([])

    outcome = run_agent_loop(db_conn, run.id, llm_client=llm, holder="h1")  # must not raise

    assert outcome.status == "failed"
    final_run = run_store.get_run(db_conn, run.id)
    assert final_run.status == "failed"
    assert final_run.locked_by is None
    assert llm.call_count == 0  # never reached Converse


def test_bedrock_embed_exception_mid_loop_ends_run_failed_with_lease_released(
    db_conn: psycopg.Connection,
) -> None:
    _incident, run = _make_incident_and_run(db_conn)
    llm = FakeLLMClient(
        [tool_use_turn([("search_memory", {"query_text": "pool exhausted"})])],
        raise_on_embed=RuntimeError("Bedrock ThrottlingException: rate exceeded"),
    )

    outcome = run_agent_loop(db_conn, run.id, llm_client=llm, holder="h1")

    assert outcome.status == "failed"
    final_run = run_store.get_run(db_conn, run.id)
    assert final_run.status == "failed"
    assert final_run.locked_by is None  # lease released, not left dangling

    events = event_store.list_events(db_conn, run.incident_id)
    error_events = [e for e in events if e.payload.get("kind") == "step_error"]
    assert len(error_events) == 1
    assert "ThrottlingException" in error_events[0].payload["message"]


def test_persist_step_infra_failure_ends_run_failed_not_wedged(
    db_conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A genuine DB failure (e.g. SQLSTATE 57014 statement_timeout, or a dropped connection)
    while COMMITTING a step must not leave the run `running` forever (C1a). The FIRST
    `persist_step` attempt (the real step commit, inside
    `agent.loop_recovery.persist_step_or_state_conflict`) is made to raise; the SECOND
    attempt (`abandon_run_on_error`'s own failure checkpoint) is allowed through to the real
    implementation, so the failure checkpoint genuinely lands via the real store code.
    """
    from agent.persist import persist_step as real_persist_step

    incident, run = _make_incident_and_run(db_conn)
    llm = FakeLLMClient([tool_use_turn([("get_incident", {"incident_id": str(incident.id)})])])

    call_count = {"n": 0}

    def _fail_once_then_real(*args: Any, **kwargs: Any) -> Any:
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise psycopg.OperationalError("simulated connection reset mid-commit")
        return real_persist_step(*args, **kwargs)

    monkeypatch.setattr("agent.loop_recovery.persist_step", _fail_once_then_real)

    outcome = run_agent_loop(db_conn, run.id, llm_client=llm, holder="h1")

    assert outcome.status == "failed"
    final_run = run_store.get_run(db_conn, run.id)
    assert final_run.status == "failed"
    assert final_run.locked_by is None
    assert call_count["n"] == 2  # the failed real attempt + the successful recovery checkpoint


# --- C1c: a human-driven state change concurrent with the agent's own mark_state finalizes
# --- gracefully rather than raising. -----------------------------------------------------


def test_human_advances_incident_mid_run_agent_mark_state_finalizes_gracefully(
    db_conn: psycopg.Connection,
) -> None:
    """The exact C1 scenario: a human clicks "Apply Suggested Fix" (-> `mitigated`) while
    the agent is mid-turn; the agent then calls `mark_state("awaiting_human")`, which is no
    longer a valid transition from `mitigated`. No exception may escape `run_agent_loop`.
    """
    incident, run = _make_incident_and_run(db_conn)
    # Simulate the human having already driven the incident forward via the API, concurrent
    # with (but committed before) the agent's own step.
    incident_store.update_incident_state(db_conn, incident.id, "diagnosing")
    incident_store.update_incident_state(db_conn, incident.id, "mitigated")

    llm = FakeLLMClient(
        [tool_use_turn([("mark_state", {"new_state": "awaiting_human", "reason": "ready"})])]
    )

    outcome = run_agent_loop(db_conn, run.id, llm_client=llm, holder="h1")

    assert outcome.status == "finalized"
    # The run reports the incident's ACTUAL current state, not the agent's attempted target.
    assert outcome.final_incident_state == "mitigated"

    final_incident = incident_store.get_incident(db_conn, incident.id)
    assert final_incident.state == "mitigated"  # untouched by the agent's failed attempt

    final_run = run_store.get_run(db_conn, run.id)
    assert final_run.status == "completed"
    assert final_run.locked_by is None

    events = event_store.list_events(db_conn, incident.id)
    conflict_events = [e for e in events if e.payload.get("kind") == "state_conflict"]
    assert len(conflict_events) == 1
    assert conflict_events[0].payload["current_state"] == "mitigated"


# --- H3: two same-event-type descriptors in ONE step both persist. -----------------------


def test_parallel_diagnosis_and_remediation_tool_calls_both_persist(
    db_conn: psycopg.Connection,
) -> None:
    """The concrete H3 bug: Claude emits `propose_diagnosis` AND `propose_remediation` as
    parallel tool use in a single turn — both write `event_type='agent_message'`. Before the
    ordinal fix, the second insert silently no-oped and `remediation_text` stayed null,
    permanently 409-ing the dashboard's "Apply Suggested Fix" button for a run that DID
    produce a remediation.
    """
    from api.incidents import _extract_diagnosis

    _incident, run = _make_incident_and_run(db_conn)
    script = [
        tool_use_turn(
            [
                (
                    "propose_diagnosis",
                    {"text": "pool exhaustion", "cited_memory_ids": [], "confidence": 0.8},
                ),
                (
                    "propose_remediation",
                    {"text": "raise max_connections", "cited_memory_ids": []},
                ),
            ]
        ),
        tool_use_turn([("mark_state", {"new_state": "awaiting_human", "reason": "ready"})]),
    ]
    llm = FakeLLMClient(script)

    outcome = run_agent_loop(db_conn, run.id, llm_client=llm, holder="h1")

    assert outcome.status == "finalized"
    events = event_store.list_events(db_conn, run.incident_id)
    diagnosis_events = [e for e in events if e.payload.get("kind") == "diagnosis"]
    remediation_events = [e for e in events if e.payload.get("kind") == "remediation"]
    assert len(diagnosis_events) == 1  # NOT dropped
    assert len(remediation_events) == 1  # NOT dropped by the same-step-same-type collision

    # The read path the dashboard's "Apply Suggested Fix" button depends on.
    diagnosis = _extract_diagnosis(list(events))
    assert diagnosis is not None
    assert diagnosis["remediation_text"] == "raise max_connections"


# --- H2: an expired lease with NO contention hands off via invoke_continuation instead of
# --- orphaning the run, and reclaiming it afterward makes real forward progress. ---------


def test_lease_expiry_without_contention_invokes_continuation_and_is_reclaimable(
    db_conn: psycopg.Connection,
) -> None:
    incident, run = _make_incident_and_run(db_conn)
    turn = tool_use_turn([("mark_state", {"new_state": "mitigated", "reason": "fixed"})])
    aging_client = _AgingLLMClient(FakeLLMClient([turn]), db_conn, run.id)
    continuations: list[UUID] = []

    outcome = run_agent_loop(
        db_conn,
        run.id,
        llm_client=aging_client,
        holder="h1",
        lease_seconds=90,
        invoke_continuation=continuations.append,
    )

    assert outcome.status == "lease_lost"
    assert continuations == [run.id]  # H2: hand-off happens even with no real contention
    # Nothing was silently discarded into a half-committed state.
    assert run_step_store.get_run_steps(db_conn, run.id) == []

    # No other container ever contested the lease — it must still be reclaimable, and a
    # fresh invocation (the continuation) makes real forward progress.
    fresh_client = FakeLLMClient([turn])
    resumed = run_agent_loop(db_conn, run.id, llm_client=fresh_client, holder="h2")

    assert resumed.status == "finalized"
    assert resumed.final_incident_state == "mitigated"
    assert incident_store.get_incident(db_conn, incident.id).state == "mitigated"
