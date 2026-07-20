import type { Incident, IncidentState, Severity } from "../api/types";
import { isActiveState } from "./state";
import { severityWeight } from "./severity";

export type SortMode = "severity" | "new";

export interface BoardFilters {
  severities: Severity[];
  states: IncidentState[];
  sort: SortMode;
}

const ALL_SEVERITIES: Severity[] = ["sev1", "sev2", "sev3", "sev4"];
const ALL_STATES: IncidentState[] = [
  "open",
  "diagnosing",
  "awaiting_human",
  "mitigated",
  "resolved",
  "failed",
  "stale",
];

/** Reads `?severity=1,2&state=open,diagnosing&sort=severity` (UX-SPEC §2.2) — the board's
 * filter/sort state lives in the URL so it's shareable. */
export function parseBoardFilters(searchParams: URLSearchParams): BoardFilters {
  const severityParam = searchParams.get("severity");
  const stateParam = searchParams.get("state");
  const sortParam = searchParams.get("sort");

  const severities = severityParam
    ? severityParam
        .split(",")
        .map((level) => `sev${level}` as Severity)
        .filter((severity) => ALL_SEVERITIES.includes(severity))
    : ALL_SEVERITIES;

  const states = stateParam
    ? (stateParam.split(",") as IncidentState[]).filter((state) => ALL_STATES.includes(state))
    : ALL_STATES;

  return {
    severities,
    states,
    sort: sortParam === "new" ? "new" : "severity",
  };
}

export function boardFiltersToSearchParams(filters: BoardFilters): URLSearchParams {
  const params = new URLSearchParams();
  if (filters.severities.length < ALL_SEVERITIES.length) {
    params.set("severity", filters.severities.map((s) => s.replace("sev", "")).join(","));
  }
  if (filters.states.length < ALL_STATES.length) {
    params.set("state", filters.states.join(","));
  }
  if (filters.sort !== "severity") {
    params.set("sort", filters.sort);
  }
  return params;
}

function byRecencyDesc(a: Incident, b: Incident): number {
  return new Date(b.created_at).getTime() - new Date(a.created_at).getTime();
}

function bySeverityThenRecency(a: Incident, b: Incident): number {
  const severityDelta = severityWeight(a.severity) - severityWeight(b.severity);
  return severityDelta !== 0 ? severityDelta : byRecencyDesc(a, b);
}

export interface GroupedIncidents {
  active: Incident[];
  closed: Incident[];
}

/** Groups Active (open/diagnosing/mitigated/awaiting_human, always expanded) vs. Recently
 * Closed (resolved/failed/stale, collapsed by default) — UX-SPEC §2.2. Active sorts severity
 * desc then recency desc by default so the demo-relevant incident needs zero scrolling. */
export function groupAndSortIncidents(
  incidents: Incident[],
  filters: BoardFilters,
): GroupedIncidents {
  const filtered = incidents.filter(
    (incident) =>
      filters.severities.includes(incident.severity) && filters.states.includes(incident.state),
  );

  const active = filtered.filter((incident) => isActiveState(incident.state));
  const closed = filtered.filter((incident) => !isActiveState(incident.state));

  const activeSort = filters.sort === "new" ? byRecencyDesc : bySeverityThenRecency;
  return {
    active: [...active].sort(activeSort),
    closed: [...closed].sort(byRecencyDesc),
  };
}
