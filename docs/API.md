# DejaView API Reference

The ingest+read+action API (`api/router.py`). Runs as a Lambda Function URL when deployed;
identical routing/behavior locally via `api/local_server.py` (`make demo-local` /
`make api-local`). Base URL below assumes local (`http://127.0.0.1:8080`); substitute the
deployed Function URL / `<DEPLOYED_URL_PENDING>` once live.

## Auth

Every endpoint requires a single shared demo key in the `x-api-key` header (case-insensitive),
compared in constant time (`api/auth.py`). There is no per-user auth — this is a deliberate,
documented non-goal for a hackathon demo (`REQUIREMENTS.md` A-5/NFR-10).

```bash
curl -H "x-api-key: $API_KEY" http://127.0.0.1:8080/incidents
```

Missing/invalid key → `401 {"error": "missing or invalid x-api-key"}`.

## Errors

All error responses share one shape: `{"error": "<message>"}`, with the HTTP status code
indicating the category (`api/errors.py`):

| Status | Meaning |
|---|---|
| 401 | Missing/invalid `x-api-key` |
| 404 | Resource not found, or an invalid UUID in the path |
| 409 | Well-formed request, invalid for current state (e.g. an illegal state transition, applying a fix with no remediation proposed yet, or abandoning an already-terminal incident); body is `{"error": "<message>", "current_state": "<state>"}` for a state-transition conflict — see below |
| 422 | Body is not valid JSON, or parses as JSON but fails schema validation (Pydantic) — both are `BadRequestError` (`api/errors.py`), status 422. (Not 400 — despite the name "bad request", every malformed-body case in this API, including unparseable JSON, is mapped to 422, never 400.) |
| 429 | This API key's daily invocation ceiling is exhausted (only `POST /incidents` counts against it) |
| 500 | Unhandled server error (generic message; no stack trace or internals leaked) |

**The 409 envelope for state-transition conflicts** (`InvalidTransitionError`, e.g. an
`abandon`/`apply-fix`/`resolve` call against an incident that's already terminal) carries a
structured `current_state` field alongside `error`, so a caller/dashboard can branch on it
without parsing the message text:

```json
{"error": "incident is currently 'resolved'; it cannot be transitioned to 'stale' from there",
 "current_state": "resolved"}
```

Other 409s (e.g. `apply-fix` with no remediation proposed yet) and all other error statuses
use the plain `{"error": "<message>"}` shape with no extra fields.

## `GET /health`, `GET /healthz`, `GET /`

No auth required. Returns `200 {"status": "ok"}`. Used by `scripts/demo_local.py` to wait for
the server to come up.

## `POST /incidents`

Ingest a new incident (FR-1). Creates the incident in state `open`, creates its `agent_runs`
header, appends an `ingest` audit event, and asynchronously kicks off the triage agent —
**this call never itself calls Bedrock** and returns fast.

**Body:**

```json
{
  "service": "checkout-api",
  "severity": "sev2",
  "title": "checkout-api database connection pool exhausted again",
  "description": "max_connections limit of 100 reached, requests timing out...",
  "metadata": {"scenario": "db_connection_exhaustion"}
}
```

| Field | Type | Constraints |
|---|---|---|
| `service` | string | 1–200 chars, required |
| `severity` | string | one of `sev1`, `sev2`, `sev3`, `sev4`, required |
| `title` | string | 1–500 chars, required |
| `description` | string | 1–10,000 chars, required |
| `metadata` | object | optional, no size cap enforced yet (`SECURITY.md` F6) |

**Response `201`:**

```json
{"incident_id": "0a3f9609-...", "run_id": "6882b155-...", "state": "open"}
```

**Counts against the daily invocation ceiling** (429 if exceeded, checked before any DB
write or agent invoke).

## `GET /incidents`

List incidents (FR-8). Does **not** count against the daily ceiling (dashboard polling must
not exhaust a demo key).

**Query params:** `state` (optional, filters to one state), `limit` (optional, default 50).

**Response `200`:**

```json
{"incidents": [{"id": "...", "service": "...", "severity": "sev2", "title": "...",
                "state": "diagnosing", "created_at": "...", "updated_at": "..."}]}
```

## `GET /incidents/{id}`

Full detail view (FR-9): the incident row, its full event timeline, any resolutions, the
latest agent run and its checkpointed steps, plus three dashboard-ergonomic derived fields.

**Response `200`:**

```json
{
  "incident": {"...": "..."},
  "events": [{"...": "event rows, seq-ascending"}],
  "resolutions": [{"...": "..."}],
  "agent_run": {"...": "the latest agent_runs row, or null"},
  "agent_run_steps": [{"...": "..."}],
  "memory_matches": [
    {"id": "3bfe9cb6-...", "kind": "episodic", "source_incident_id": "f3d1604a-...",
     "content": "Database connection pool exhausted on checkout-api...",
     "similarity": 0.968325, "metadata": {"...": "..."}, "created_at": "..."}
  ],
  "diagnosis": {"text": "...", "remediation_text": "...",
                "cited_memory_ids": ["3bfe9cb6-..."], "confidence": 0.97},
  "recall_latency_ms": 3.089
}
```

`memory_matches` and `recall_latency_ms` come from the most recent `search_memory` tool call
in the run's checkpoints (empty list / `null` if the agent hasn't recalled anything yet — not
distinguished from "recall ran and found zero matches," which is also a real state the
dashboard renders explicitly). `diagnosis` is `null` until the agent has called
`propose_diagnosis` at least once.

## `POST /incidents/{id}/resolve`

Human resolution (FR-12 → FR-6). Transitions the incident to `resolved`, records the
resolution, and embeds the resolution text as a new **procedural** memory — immediately
recallable by the next similar incident.

**Body:**

```json
{"resolution_text": "Raised max_connections from 100 to 400 and added a circuit breaker..."}
```

`resolution_text`: 1–10,000 chars, required.

**Response `200`:**

```json
{"incident": {"...": "state now resolved"}, "resolution": {"...": "..."},
 "memory_id": "509f7ea1-...", "memory_linked": true}
```

If the embedding call fails, the resolution is still durably recorded (`memory_linked:
false`, `memory_id: null`) — an embedding hiccup degrades future recall, it does not roll
back the human's resolution.

Does **not** count against the daily invocation ceiling (human-gated, low-frequency).

## `POST /incidents/{id}/acknowledge`

A lightweight audit-trail entry — does not transition incident state.

**Body (optional):** `{"note": "looking into it"}` (`note` optional, max 2,000 chars).

**Response `200`:** `{"incident": {"...": "..."}, "event": {"...": "the new event row"}}`

## `POST /incidents/{id}/apply-fix`

The dashboard's "Apply Suggested Fix" action: a human accepts the agent's most recent
proposed remediation. Transitions the incident to `mitigated` and records a `human_action`
event referencing the accepted remediation text and its cited memory ids.

**No body.** Fails with `409` if no remediation has been proposed yet.

**Response `200`:** the same full detail shape as `GET /incidents/{id}`.

## `POST /incidents/{id}/abandon`

H5 (docs/COCKROACHDB_REVIEW.md robustness review): a human's escape hatch for a run wedged
by an agent-loop bug, a crashed/orphaned lease, or a triage nobody is finishing. Force-
transitions the incident straight to `stale` — bypassing the agent entirely — from ANY
non-terminal state (`open`, `diagnosing`, `awaiting_human`, `mitigated`; all already allow
`-> stale` in the state machine, so this never needs a bespoke transition rule).

**Body (optional):** `{"reason": "nobody is chasing this anymore"}` (`reason` optional, max
2,000 chars).

**Response `200`:** `{"incident": {"...": "state now stale"}}`

Fails with `409` if the incident is already terminal (`resolved`/`failed`/`stale`) — the
error body names the current state explicitly (`{"error": "...", "current_state": "..."}`).

## Tool contract used internally (not a public HTTP endpoint)

The agent's Bedrock Converse `toolConfig` (`agent/tools.py::TOOL_SPECS`) exposes six tools to
the model — documented here because it's the other "public interface" in this system (what
the LLM itself can call):

| Tool | Effect |
|---|---|
| `search_memory` | Pure read. Embeds `query_text`, runs the vector recall, returns matches with `similarity` scores and `recall_latency_ms`. |
| `get_incident` | Pure read. Returns the current incident row. |
| `append_event` | Emits a free-form `incident_events` write (kept append-only). |
| `propose_diagnosis` | Emits a diagnosis event; requires `cited_memory_ids` and a `confidence` in `[0, 1]`. |
| `propose_remediation` | Emits a remediation event; requires `cited_memory_ids`. |
| `mark_state` | Transitions the incident to one of `diagnosing`, `awaiting_human`, `mitigated`, `failed` — validated against the explicit state-transition map; `resolved` is deliberately **not** reachable by the model (only `POST /resolve`, a human action, can resolve an incident). |

All six are reads or append-only/validated writes — no tool executes shell commands, arbitrary
SQL, or has network egress (`SECURITY.md` §3).
