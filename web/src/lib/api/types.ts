/**
 * DejaView API types.
 *
 * PLAN.md (§2.1, §3) fixes the endpoint *list* (`POST /incidents`, `GET /incidents`,
 * `GET /incidents/{id}`, `POST /incidents/{id}/resolve`) and the CockroachDB row shapes
 * (`memory/schema.sql`), but does not pin an exact request/response JSON contract. Where the
 * backend's own `api/schemas.py` / `api/ingest.py` (as of this build) give ground truth —
 * `x-api-key` header, `POST /incidents` request/response shape, `ResolveRequest`,
 * `AcknowledgeRequest` — these types match them exactly. Everything else (the list/detail GET
 * response shapes, the "apply suggested fix" mutation, which the backend hadn't implemented
 * yet at the time this was written) is inferred directly from `memory/schema.sql` field names
 * (snake_case, 1:1 with the DB columns) plus small dashboard-ergonomic aggregations
 * (`memory_matches`, `diagnosis`) the API layer is expected to compute server-side from
 * `incident_events`/`agent_run_steps`. If the deployed API diverges, only this file +
 * `lib/api/client.ts` need to change.
 */

/** `incidents.severity` check constraint. */
export type Severity = "sev1" | "sev2" | "sev3" | "sev4";

/** `incidents.state` check constraint (FR-4 state machine). */
export type IncidentState =
  | "open"
  | "diagnosing"
  | "awaiting_human"
  | "mitigated"
  | "resolved"
  | "failed"
  | "stale";

/** `incident_events.event_type`. `diagnosis`/`remediation` correspond to the agent's
 * `propose_diagnosis`/`propose_remediation` tool write-descriptors (PLAN.md §4.1). */
export type IncidentEventType =
  | "state_change"
  | "tool_call"
  | "agent_message"
  | "human_action"
  | "ingest"
  | "diagnosis"
  | "remediation";

/** `agent_runs.status`. */
export type AgentRunStatus = "running" | "awaiting_human" | "completed" | "failed";

/** `memories.kind`. */
export type MemoryKind = "episodic" | "procedural";

export interface Incident {
  id: string;
  service: string;
  severity: Severity;
  title: string;
  description: string;
  state: IncidentState;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface IncidentEvent {
  id: string;
  incident_id: string;
  run_id: string | null;
  step_index: number | null;
  seq: number;
  event_type: IncidentEventType;
  payload: Record<string, unknown>;
  created_at: string;
}

/** The recorded fix for a recalled incident — a PROCEDURAL memory linked to the episodic
 * match by `source_incident_id` (`agent/tools.py::_search_memory`,
 * `memory/vector_store.py::find_procedural_siblings`), projected server-side onto its
 * episodic sibling's dashboard card (`api/incidents.py::_project_memory_matches`) rather than
 * rendered as a separate card. `null` when no procedural memory is on file for that incident
 * — the dashboard must render "no recorded fix" in that case, never fall back to the card's
 * own (symptom) `content`. */
export interface MemoryResolution {
  memory_id: string;
  text: string;
}

/** A `memories` row joined with the cosine similarity computed for this incident's recall
 * (PLAN.md §3.2: `similarity = 1 - cosine_distance`, in [0, 1]) — one entry per RECALLED
 * INCIDENT (not one per underlying `memories` row: `api/incidents.py::_project_memory_matches`
 * collapses an episodic match and its linked procedural sibling into a single card so the
 * "Recalled Memories" panel never renders the same incident twice). */
export interface MemoryMatch {
  id: string;
  kind: MemoryKind;
  source_incident_id: string | null;
  content: string;
  metadata: {
    service?: string;
    severity?: Severity;
    resolved_at?: string;
    [key: string]: unknown;
  };
  similarity: number;
  created_at: string;
  /** The recorded fix for this incident, or `null` if none is on file (see
   * {@link MemoryResolution}). Populates `MemoryMatchCard`'s "What fixed it last time"
   * callout — never derived from `content`, which may be a symptom, not a fix. */
  resolution: MemoryResolution | null;
}

export interface AgentRun {
  id: string;
  incident_id: string;
  status: AgentRunStatus;
  step_index: number;
  created_at: string;
  updated_at: string;
}

/** Aggregated latest `propose_diagnosis`/`propose_remediation` write-descriptors for the
 * incident's current run, computed server-side from `incident_events`. */
export interface Diagnosis {
  text: string;
  remediation_text: string | null;
  cited_memory_ids: string[];
  confidence: number | null;
}

export interface IncidentListResponse {
  incidents: Incident[];
}

export interface IncidentDetailResponse {
  incident: Incident;
  events: IncidentEvent[];
  memory_matches: MemoryMatch[];
  agent_run: AgentRun | null;
  diagnosis: Diagnosis | null;
  /** Wall-clock milliseconds the `search_memory` recall took, for the latency chip (§3, §8). */
  recall_latency_ms: number | null;
}

export interface CreateIncidentPayload {
  service: string;
  severity: Severity;
  title: string;
  description: string;
  metadata?: Record<string, unknown>;
}

/** Matches `api/ingest.py::handle_create_incident`'s real `201` body exactly. */
export interface CreateIncidentResponse {
  incident_id: string;
  run_id: string;
  state: IncidentState;
}

/** Matches `api/schemas.py::ResolveRequest` exactly — no `resolved_by` field; the backend
 * always attributes a `POST /resolve` call to a human (FR-12). */
export interface ResolveIncidentPayload {
  resolution_text: string;
}

export interface ResolveIncidentResponse {
  incident: Incident;
  resolution: {
    id: string;
    incident_id: string;
    resolution_text: string;
    resolved_by: "agent" | "human";
    memory_id: string | null;
    created_at: string;
  };
}

/** Matches `api/schemas.py::AbandonRequest` exactly — the field is `reason`, not `note` (the
 * two are easy to confuse: `AcknowledgeRequest` above uses `note` for the same "optional free
 * text" shape, `AbandonRequest` doesn't). Both optional, max 2000 chars. */
export interface AbandonIncidentPayload {
  reason?: string;
}

/** Matches `api/actions.py::handle_abandon_incident`'s real `200` body exactly — just the
 * force-transitioned incident, no event/resolution payload. */
export interface AbandonIncidentResponse {
  incident: Incident;
}

/** Thrown by the API client on non-2xx responses or network failure; the polling hook and
 * degraded banner key off `retryable`. */
export class ApiError extends Error {
  readonly status: number | null;
  readonly retryable: boolean;

  constructor(message: string, status: number | null, retryable: boolean) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.retryable = retryable;
  }
}

export interface DejaViewApiClient {
  listIncidents: () => Promise<IncidentListResponse>;
  getIncident: (id: string) => Promise<IncidentDetailResponse>;
  createIncident: (payload: CreateIncidentPayload) => Promise<CreateIncidentResponse>;
  /** Matches `api/schemas.py::AcknowledgeRequest` — `note` is optional, doesn't transition
   * state (it's a human audit-trail entry only). */
  acknowledgeIncident: (id: string, note?: string) => Promise<IncidentDetailResponse>;
  /** Matches `api/actions.py::handle_apply_fix` — `POST /incidents/{id}/apply-fix` transitions
   * `diagnosing`/`awaiting_human` -> `mitigated` and 409s if no remediation has been proposed
   * yet (UX-SPEC §6.9). */
  applySuggestedFix: (id: string) => Promise<IncidentDetailResponse>;
  resolveIncident: (
    id: string,
    payload: ResolveIncidentPayload,
  ) => Promise<ResolveIncidentResponse>;
  /** Matches `api/actions.py::handle_abandon_incident` (H5, SECURITY.md §8
   * robustness review) — a human's escape hatch for an incident stuck in a non-terminal
   * state (a wedged agent run, an abandoned triage). Force-transitions to `stale`. Rejects
   * with a 409 `ApiError` (via {@link ApiError.status}) if the incident is already terminal
   * (`resolved`/`failed`/`stale`). */
  abandonIncident: (
    id: string,
    payload?: AbandonIncidentPayload,
  ) => Promise<AbandonIncidentResponse>;
}
