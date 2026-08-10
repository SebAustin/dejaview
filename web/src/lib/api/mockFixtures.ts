import type { AgentRun, Diagnosis, Incident, IncidentEvent, MemoryMatch } from "./types";

let uuidCounter = 0;
/** Deterministic, readable fake UUIDs — real crypto randomness buys nothing in a fixture. */
export function fixtureId(kind: string): string {
  uuidCounter += 1;
  return `${kind}-${String(uuidCounter).padStart(4, "0")}`;
}

const now = Date.now();
const minutesAgo = (n: number) => new Date(now - n * 60_000).toISOString();
const daysAgo = (n: number) => new Date(now - n * 86_400_000).toISOString();

export const INCIDENT_A_ID = "incident-a-checkout-pool";
export const INCIDENT_B_ID = "incident-b-checkout-pool-live";
export const INCIDENT_G_ID = "incident-g-auth-pool";

/** Incident A: resolved 14 days ago. Its resolution is the procedural memory the live demo
 * incident (B) recalls at a high similarity score — the SC-1 "cites A" money shot. */
export const incidentA: Incident = {
  id: INCIDENT_A_ID,
  service: "checkout-api",
  severity: "sev1",
  title: "DB connection pool exhausted — 502s spiking on checkout",
  description:
    "checkout-api started returning 502s under normal traffic. Connection pool metrics show " +
    "saturation at 100/100 with no corresponding traffic spike, suggesting a leak rather than " +
    "genuine load.",
  state: "resolved",
  metadata: { region: "us-east-1" },
  created_at: daysAgo(14.2),
  updated_at: daysAgo(14),
};

const incidentAEvents: IncidentEvent[] = [
  {
    id: fixtureId("evt"),
    incident_id: INCIDENT_A_ID,
    run_id: null,
    step_index: null,
    seq: 1,
    event_type: "ingest",
    payload: { source: "chaos-simulator" },
    created_at: daysAgo(14.2),
  },
  {
    id: fixtureId("evt"),
    incident_id: INCIDENT_A_ID,
    run_id: "run-a",
    step_index: 0,
    seq: 2,
    event_type: "state_change",
    payload: { from: "open", to: "diagnosing" },
    created_at: daysAgo(14.2),
  },
  {
    id: fixtureId("evt"),
    incident_id: INCIDENT_A_ID,
    run_id: "run-a",
    step_index: 3,
    seq: 3,
    event_type: "diagnosis",
    payload: {
      text: "Connection pool exhaustion, likely leaked connections after the previous deploy.",
      confidence: 0.88,
    },
    created_at: daysAgo(14.19),
  },
  {
    id: fixtureId("evt"),
    incident_id: INCIDENT_A_ID,
    run_id: null,
    step_index: null,
    seq: 4,
    event_type: "human_action",
    payload: { actor: "demo-op", action: "Applied suggested fix" },
    created_at: daysAgo(14.15),
  },
  {
    id: fixtureId("evt"),
    incident_id: INCIDENT_A_ID,
    run_id: null,
    step_index: null,
    seq: 5,
    event_type: "state_change",
    payload: { from: "mitigated", to: "resolved" },
    created_at: daysAgo(14),
  },
];

const RESOLUTION_A_TEXT =
  "Restarted the connection pool, capped max connections to 80, and added a leak alert on " +
  "pool saturation > 90% for 5 minutes.";

/** Mirrors the real API contract (`api/incidents.py::_project_memory_matches`): ONE card per
 * recalled incident — A's own EPISODIC (symptom) memory, carrying the real recall similarity
 * — with A's PROCEDURAL (fix) memory projected onto it as `resolution`, never as a second,
 * same-similarity card. This is what B's recall returns; the SC-1 "cites A" money shot. */
export const memoryFromA: MemoryMatch = {
  id: fixtureId("mem"),
  kind: "episodic",
  source_incident_id: INCIDENT_A_ID,
  content: incidentA.description,
  metadata: {
    service: "checkout-api",
    severity: "sev1",
    resolved_at: daysAgo(14),
  },
  similarity: 0.92,
  created_at: daysAgo(14.2),
  resolution: { memory_id: fixtureId("mem"), text: RESOLUTION_A_TEXT },
};

/** Incident G: an older, less-similar precedent (a different service, same failure family) so
 * the demo shows the ConfidenceMeter's "possible match" band alongside the "strong match". */
export const incidentG: Incident = {
  id: INCIDENT_G_ID,
  service: "auth-worker",
  severity: "sev3",
  title: "Token-refresh worker pool starvation under burst load",
  description: "auth-worker connection pool exhausted during a token-refresh burst.",
  state: "resolved",
  metadata: {},
  created_at: daysAgo(51.1),
  updated_at: daysAgo(51),
};

const RESOLUTION_G_TEXT = "Increased pool size and added backpressure on the refresh queue.";

export const memoryFromG: MemoryMatch = {
  id: fixtureId("mem"),
  kind: "episodic",
  source_incident_id: INCIDENT_G_ID,
  content: incidentG.description,
  metadata: {
    service: "auth-worker",
    severity: "sev3",
    resolved_at: daysAgo(51),
  },
  similarity: 0.67,
  created_at: daysAgo(51.1),
  resolution: { memory_id: fixtureId("mem"), text: RESOLUTION_G_TEXT },
};

/** Static board variety mirroring UX-SPEC §2.2's wireframe verbatim. */
export const incidentAuthWorkerOpen: Incident = {
  id: "incident-auth-open",
  service: "auth-worker",
  severity: "sev3",
  title: "Elevated p99 latency on token refresh",
  description: "p99 latency on the token-refresh endpoint has climbed steadily over 20 minutes.",
  state: "open",
  metadata: {},
  created_at: minutesAgo(14),
  updated_at: minutesAgo(14),
};

export const incidentBillingMitigated: Incident = {
  id: "incident-billing-mitigated",
  service: "billing-svc",
  severity: "sev2",
  title: "Memory leak in invoice worker — fix applied, monitoring",
  description: "invoice-worker RSS grew unbounded over 6 hours; restarted with a memory cap.",
  state: "mitigated",
  metadata: {},
  created_at: minutesAgo(41),
  updated_at: minutesAgo(12),
};

/** Diagnosing incident with a genuinely novel failure pattern — zero memory matches — to
 * demonstrate the "first encounter" narrative (UX-SPEC §6.8/§7.4) without waiting on a timer. */
export const incidentCertExpiryNovel: Incident = {
  id: "incident-cert-novel",
  service: "cert-manager",
  severity: "sev2",
  title: "TLS certificate renewal job failing silently",
  description: "cert-manager's renewal CronJob has failed 3 consecutive runs with no alert.",
  state: "diagnosing",
  metadata: {},
  created_at: minutesAgo(6),
  updated_at: minutesAgo(1),
};

const certEvents: IncidentEvent[] = [
  {
    id: fixtureId("evt"),
    incident_id: incidentCertExpiryNovel.id,
    run_id: null,
    step_index: null,
    seq: 1,
    event_type: "ingest",
    payload: { source: "chaos-simulator" },
    created_at: minutesAgo(6),
  },
  {
    id: fixtureId("evt"),
    incident_id: incidentCertExpiryNovel.id,
    run_id: "run-cert",
    step_index: 0,
    seq: 2,
    event_type: "state_change",
    payload: { from: "open", to: "diagnosing" },
    created_at: minutesAgo(5.5),
  },
  {
    id: fixtureId("evt"),
    incident_id: incidentCertExpiryNovel.id,
    run_id: "run-cert",
    step_index: 1,
    seq: 3,
    event_type: "tool_call",
    payload: { tool: "search_memory", query: "TLS certificate renewal failing" },
    created_at: minutesAgo(5.2),
  },
];

const certDiagnosis: Diagnosis = {
  text: "Renewal job is failing before any prior incident of this class was recorded.",
  remediation_text:
    "Check the ACME account rate limit and CronJob RBAC permissions; renewal jobs commonly " +
    "fail silently after a namespace RBAC change.",
  cited_memory_ids: [],
  confidence: 0.4,
};

const certAgentRun: AgentRun = {
  id: "run-cert",
  incident_id: incidentCertExpiryNovel.id,
  status: "completed",
  step_index: 2,
  created_at: minutesAgo(6),
  updated_at: minutesAgo(1),
};

/** A handful of resolved/failed/stale rows purely to populate the "Recently closed" count. */
function closedFiller(index: number): Incident {
  const services = ["payments-svc", "search-index", "notification-svc", "image-resizer"];
  const titles = [
    "Elevated 5xx after canary deploy",
    "Index rebuild stalled overnight",
    "Delivery queue backlog cleared",
    "Thumbnail worker OOM-killed",
  ];
  return {
    id: `incident-closed-${index}`,
    service: services[index % services.length],
    severity: (["sev2", "sev3", "sev4"] as const)[index % 3],
    title: titles[index % titles.length],
    description: "Resolved during routine on-call rotation.",
    state: index % 5 === 0 ? "failed" : index % 4 === 0 ? "stale" : "resolved",
    metadata: {},
    created_at: daysAgo(2 + index),
    updated_at: daysAgo(1 + index),
  };
}

export const closedFillerIncidents: Incident[] = Array.from({ length: 4 }, (_, i) =>
  closedFiller(i),
);

export const staticFixtures = {
  incidentA,
  incidentAEvents,
  memoryFromA,
  incidentG,
  memoryFromG,
  incidentAuthWorkerOpen,
  incidentBillingMitigated,
  incidentCertExpiryNovel,
  certEvents,
  certDiagnosis,
  certAgentRun,
  closedFillerIncidents,
};
