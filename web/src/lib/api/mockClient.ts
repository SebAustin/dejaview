import { isValidTransition } from "../utils/state";
import {
  INCIDENT_B_ID,
  fixtureId,
  memoryFromA,
  memoryFromG,
  staticFixtures,
} from "./mockFixtures";
import { ApiError } from "./types";
import type {
  AbandonIncidentPayload,
  AbandonIncidentResponse,
  AgentRun,
  CreateIncidentPayload,
  CreateIncidentResponse,
  DejaViewApiClient,
  Diagnosis,
  Incident,
  IncidentDetailResponse,
  IncidentEvent,
  IncidentListResponse,
  IncidentState,
  MemoryMatch,
  ResolveIncidentPayload,
  ResolveIncidentResponse,
} from "./types";

/** Fixed run id for incident B's scripted loop — hoisted so both the timed schedule and the
 * deep-link fast-forward path (below) reference the same run. */
const INCIDENT_B_RUN_ID = "run-b-live";

/**
 * In-memory mock mode (`VITE_MOCK=1`). Simulates the full SC-1 demo story so the dashboard is
 * screenshot- and video-ready without a live backend: incident A was resolved in the past
 * (seed memory already exists); ~2s after load, incident B ("the same failure again") arrives
 * and its agent run progresses step by step over roughly 20 seconds — embedding, recall
 * (surfacing A and G with real similarity scores), diagnosis, remediation — exactly matching
 * the shapes `lib/api/types.ts` expects from the real API.
 */

interface Store {
  incidents: Map<string, Incident>;
  events: Map<string, IncidentEvent[]>;
  memoryMatches: Map<string, MemoryMatch[]>;
  agentRuns: Map<string, AgentRun | null>;
  diagnoses: Map<string, Diagnosis | null>;
  recallLatencyMs: Map<string, number | null>;
}

function seq(list: IncidentEvent[]): number {
  return list.length + 1;
}

function buildInitialStore(): Store {
  const incidents = new Map<string, Incident>();
  const events = new Map<string, IncidentEvent[]>();
  const memoryMatches = new Map<string, MemoryMatch[]>();
  const agentRuns = new Map<string, AgentRun | null>();
  const diagnoses = new Map<string, Diagnosis | null>();
  const recallLatencyMs = new Map<string, number | null>();

  const seedIncident = (incident: Incident, incidentEvents: IncidentEvent[] = []) => {
    incidents.set(incident.id, incident);
    events.set(incident.id, incidentEvents);
    memoryMatches.set(incident.id, []);
    agentRuns.set(incident.id, null);
    diagnoses.set(incident.id, null);
    recallLatencyMs.set(incident.id, null);
  };

  seedIncident(staticFixtures.incidentA, staticFixtures.incidentAEvents);
  seedIncident(staticFixtures.incidentG);
  seedIncident(staticFixtures.incidentAuthWorkerOpen);
  seedIncident(staticFixtures.incidentBillingMitigated);
  staticFixtures.closedFillerIncidents.forEach((incident) => seedIncident(incident));

  seedIncident(staticFixtures.incidentCertExpiryNovel, staticFixtures.certEvents);
  diagnoses.set(staticFixtures.incidentCertExpiryNovel.id, staticFixtures.certDiagnosis);
  agentRuns.set(staticFixtures.incidentCertExpiryNovel.id, staticFixtures.certAgentRun);
  recallLatencyMs.set(staticFixtures.incidentCertExpiryNovel.id, 180);

  return { incidents, events, memoryMatches, agentRuns, diagnoses, recallLatencyMs };
}

const store = buildInitialStore();

function pushEvent(incidentId: string, event: Omit<IncidentEvent, "id" | "incident_id" | "seq">) {
  const list = store.events.get(incidentId) ?? [];
  const withSeq: IncidentEvent = {
    ...event,
    id: fixtureId("evt"),
    incident_id: incidentId,
    seq: seq(list),
  };
  store.events.set(incidentId, [...list, withSeq]);
}

function setState(incidentId: string, next: IncidentState) {
  const incident = store.incidents.get(incidentId);
  if (!incident) return;
  if (!isValidTransition(incident.state, next)) return;
  const from = incident.state;
  store.incidents.set(incidentId, {
    ...incident,
    state: next,
    updated_at: new Date().toISOString(),
  });
  if (from !== next) {
    pushEvent(incidentId, {
      run_id: store.agentRuns.get(incidentId)?.id ?? null,
      step_index: null,
      event_type: "state_change",
      payload: { from, to: next },
      created_at: new Date().toISOString(),
    });
  }
}

/**
 * Creates incident B ("the same failure again") at `open`, with its `agent_runs` header.
 * Idempotent (a no-op if B already exists) so it's safe to call from both the timed schedule
 * below *and* the deep-link fast-forward path in {@link toDetailResponse} — whichever happens
 * first wins, and the other becomes a no-op.
 */
function spawnIncidentB(): void {
  if (store.incidents.has(INCIDENT_B_ID)) return;

  const incident: Incident = {
    id: INCIDENT_B_ID,
    service: "checkout-api",
    severity: "sev1",
    title: "DB connection pool exhausted — 502s spiking on checkout",
    description:
      "checkout-api returning 502s again. Pool saturation at 100/100, no matching " +
      "traffic spike — looks like the same failure class as before.",
    state: "open",
    metadata: { region: "us-east-1" },
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  };
  store.incidents.set(incident.id, incident);
  store.events.set(incident.id, []);
  store.memoryMatches.set(incident.id, []);
  store.diagnoses.set(incident.id, null);
  store.recallLatencyMs.set(incident.id, null);
  store.agentRuns.set(incident.id, {
    id: INCIDENT_B_RUN_ID,
    incident_id: incident.id,
    status: "running",
    step_index: 0,
    created_at: incident.created_at,
    updated_at: incident.created_at,
  });
  pushEvent(incident.id, {
    run_id: null,
    step_index: null,
    event_type: "ingest",
    payload: { source: "chaos-simulator" },
    created_at: incident.created_at,
  });
}

/** Runs incident B's ~20s scripted agent loop. Idempotent: only fires once per module load. */
let demoStarted = false;
function startDemoScript() {
  if (demoStarted) return;
  demoStarted = true;

  const schedule: Array<[delayMs: number, action: () => void]> = [
    [2_000, spawnIncidentB],
    [3_500, () => setState(INCIDENT_B_ID, "diagnosing")],
    [
      5_500,
      () =>
        pushEvent(INCIDENT_B_ID, {
          run_id: INCIDENT_B_RUN_ID,
          step_index: 1,
          event_type: "tool_call",
          payload: { tool: "embed_incident", durationMs: 812 },
          created_at: new Date().toISOString(),
        }),
    ],
    [
      8_000,
      () => {
        const start = performance.now();
        store.memoryMatches.set(INCIDENT_B_ID, [memoryFromA, memoryFromG]);
        store.recallLatencyMs.set(INCIDENT_B_ID, 240);
        pushEvent(INCIDENT_B_ID, {
          run_id: INCIDENT_B_RUN_ID,
          step_index: 2,
          event_type: "tool_call",
          payload: {
            tool: "search_memory",
            durationMs: Math.round(performance.now() - start) || 240,
            matches: 2,
          },
          created_at: new Date().toISOString(),
        });
      },
    ],
    [
      10_500,
      () =>
        pushEvent(INCIDENT_B_ID, {
          run_id: INCIDENT_B_RUN_ID,
          step_index: 3,
          event_type: "agent_message",
          payload: { text: "This matches a pool-exhaustion pattern seen 14 days ago." },
          created_at: new Date().toISOString(),
        }),
    ],
    [
      13_000,
      () => {
        const diagnosis: Diagnosis = {
          text: "Connection pool exhaustion, likely leaked connections after the last deploy.",
          remediation_text: "Restart pool, cap max connections to 80, add leak alert.",
          cited_memory_ids: [memoryFromA.id],
          confidence: 0.86,
        };
        store.diagnoses.set(INCIDENT_B_ID, diagnosis);
        pushEvent(INCIDENT_B_ID, {
          run_id: INCIDENT_B_RUN_ID,
          step_index: 4,
          event_type: "diagnosis",
          payload: { ...diagnosis },
          created_at: new Date().toISOString(),
        });
      },
    ],
    [
      15_500,
      () =>
        pushEvent(INCIDENT_B_ID, {
          run_id: INCIDENT_B_RUN_ID,
          step_index: 5,
          event_type: "remediation",
          payload: {
            text: "Restart pool, cap max connections to 80, add leak alert.",
            cited_memory_ids: [memoryFromA.id],
          },
          created_at: new Date().toISOString(),
        }),
    ],
    [
      18_000,
      () => {
        const run = store.agentRuns.get(INCIDENT_B_ID);
        if (run) {
          store.agentRuns.set(INCIDENT_B_ID, {
            ...run,
            status: "completed",
            step_index: 6,
            updated_at: new Date().toISOString(),
          });
        }
      },
    ],
  ];

  schedule.forEach(([delayMs, action]) => setTimeout(action, delayMs));
}

startDemoScript();

/**
 * Looks up an incident's detail, first fast-forwarding a deep link to incident B into
 * existence if the page loaded before its 2s scheduled spawn had fired (HARD fix: a full page
 * load directly on `/incidents/incident-b-checkout-pool-live` must not race the timer). Any
 * other unrecognized id returns `null` — a genuinely unknown incident, not a connection
 * failure — so the caller can render NotFound instead of spinning forever.
 */
function toDetailResponse(id: string): IncidentDetailResponse | null {
  if (id === INCIDENT_B_ID) {
    spawnIncidentB();
  }

  const incident = store.incidents.get(id);
  if (!incident) return null;
  return {
    incident,
    events: store.events.get(id) ?? [],
    memory_matches: store.memoryMatches.get(id) ?? [],
    agent_run: store.agentRuns.get(id) ?? null,
    diagnosis: store.diagnoses.get(id) ?? null,
    recall_latency_ms: store.recallLatencyMs.get(id) ?? null,
  };
}

/** Throws a proper 404 `ApiError` (non-retryable) for an unknown id — never a generic `Error`,
 * so callers/`usePolling` never conflate "not found" with a retryable connectivity failure. */
function requireDetail(id: string): IncidentDetailResponse {
  const detail = toDetailResponse(id);
  if (!detail) throw new ApiError(`Incident not found: ${id}`, 404, false);
  return detail;
}

export const mockClient: DejaViewApiClient = {
  listIncidents: async (): Promise<IncidentListResponse> => ({
    incidents: Array.from(store.incidents.values()).sort(
      (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
    ),
  }),

  getIncident: async (id: string) => requireDetail(id),

  createIncident: async (payload: CreateIncidentPayload): Promise<CreateIncidentResponse> => {
    const id = fixtureId("incident-user");
    const incident: Incident = {
      id,
      service: payload.service,
      severity: payload.severity,
      title: payload.title,
      description: payload.description,
      state: "open",
      metadata: payload.metadata ?? {},
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    };
    store.incidents.set(id, incident);
    store.events.set(id, []);
    store.memoryMatches.set(id, []);
    store.agentRuns.set(id, null);
    store.diagnoses.set(id, null);
    store.recallLatencyMs.set(id, null);
    pushEvent(id, {
      run_id: null,
      step_index: null,
      event_type: "ingest",
      payload: { source: "manual" },
      created_at: incident.created_at,
    });
    const runId = fixtureId("run");
    store.agentRuns.set(id, {
      id: runId,
      incident_id: id,
      status: "running",
      step_index: 0,
      created_at: incident.created_at,
      updated_at: incident.created_at,
    });
    // Matches `api/ingest.py::handle_create_incident`'s real 201 body shape exactly.
    return { incident_id: id, run_id: runId, state: incident.state };
  },

  acknowledgeIncident: async (id: string, note?: string) => {
    pushEvent(id, {
      run_id: null,
      step_index: null,
      event_type: "human_action",
      payload: { actor: "demo-op", action: "Acknowledged", note: note ?? null },
      created_at: new Date().toISOString(),
    });
    return requireDetail(id);
  },

  applySuggestedFix: async (id: string) => {
    setState(id, "mitigated");
    pushEvent(id, {
      run_id: null,
      step_index: null,
      event_type: "human_action",
      payload: { actor: "demo-op", action: "Applied suggested fix" },
      created_at: new Date().toISOString(),
    });
    return requireDetail(id);
  },

  resolveIncident: async (
    id: string,
    payload: ResolveIncidentPayload,
  ): Promise<ResolveIncidentResponse> => {
    setState(id, "resolved");
    pushEvent(id, {
      run_id: null,
      step_index: null,
      event_type: "human_action",
      payload: { actor: "demo-op", action: "Resolved with notes" },
      created_at: new Date().toISOString(),
    });
    // FR-6: the resolution becomes a new procedural memory, immediately recallable by future
    // incidents. This fixture assigns it an id but doesn't need to simulate a *future* recall.
    const memoryId = fixtureId("mem");
    return {
      incident: requireDetail(id).incident,
      resolution: {
        id: fixtureId("res"),
        incident_id: id,
        resolution_text: payload.resolution_text,
        resolved_by: "human",
        memory_id: memoryId,
        created_at: new Date().toISOString(),
      },
    };
  },

  abandonIncident: async (
    id: string,
    payload?: AbandonIncidentPayload,
  ): Promise<AbandonIncidentResponse> => {
    const incident = store.incidents.get(id);
    if (!incident) throw new ApiError(`Incident not found: ${id}`, 404, false);

    // Mirrors `api/router.py`'s `InvalidTransitionError` -> 409 handling exactly (H5): a
    // self-transition (already `stale`) is always an allowed no-op; any other terminal state
    // (`resolved`/`failed`) can't reach `stale` and 409s with the same message shape the real
    // backend sends.
    if (!isValidTransition(incident.state, "stale")) {
      throw new ApiError(
        `incident is currently '${incident.state}'; it cannot be transitioned to 'stale' from there`,
        409,
        false,
      );
    }

    setState(id, "stale");
    pushEvent(id, {
      run_id: null,
      step_index: null,
      event_type: "human_action",
      payload: { actor: "demo-op", action: "Abandoned", reason: payload?.reason ?? null },
      created_at: new Date().toISOString(),
    });
    return { incident: requireDetail(id).incident };
  },
};
