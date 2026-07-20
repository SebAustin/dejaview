import { describe, expect, test } from "vitest";
import type { Incident } from "../api/types";
import { groupAndSortIncidents, parseBoardFilters } from "./boardFilters";

function makeIncident(overrides: Partial<Incident>): Incident {
  return {
    id: "id",
    service: "svc",
    severity: "sev3",
    title: "title",
    description: "desc",
    state: "open",
    metadata: {},
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
    ...overrides,
  };
}

describe("parseBoardFilters", () => {
  test("defaults to all severities/states and severity sort when no params are set", () => {
    const filters = parseBoardFilters(new URLSearchParams());
    expect(filters.severities).toHaveLength(4);
    expect(filters.states).toHaveLength(7);
    expect(filters.sort).toBe("severity");
  });

  test("parses ?severity=1,2&state=open,diagnosing&sort=new", () => {
    const filters = parseBoardFilters(new URLSearchParams("severity=1,2&state=open,diagnosing&sort=new"));
    expect(filters.severities).toEqual(["sev1", "sev2"]);
    expect(filters.states).toEqual(["open", "diagnosing"]);
    expect(filters.sort).toBe("new");
  });
});

describe("groupAndSortIncidents", () => {
  const filters = parseBoardFilters(new URLSearchParams());

  test("groups active vs. recently-closed states", () => {
    const incidents = [
      makeIncident({ id: "a", state: "open" }),
      makeIncident({ id: "b", state: "resolved" }),
      makeIncident({ id: "c", state: "diagnosing" }),
    ];
    const grouped = groupAndSortIncidents(incidents, filters);
    expect(grouped.active.map((i) => i.id)).toEqual(expect.arrayContaining(["a", "c"]));
    expect(grouped.closed.map((i) => i.id)).toEqual(["b"]);
  });

  test("sorts active incidents by severity (sev1 first) then recency", () => {
    const older = new Date(Date.now() - 60_000).toISOString();
    const newer = new Date().toISOString();
    const incidents = [
      makeIncident({ id: "low", state: "open", severity: "sev4", created_at: newer }),
      makeIncident({ id: "high", state: "open", severity: "sev1", created_at: older }),
    ];
    const grouped = groupAndSortIncidents(incidents, filters);
    expect(grouped.active.map((i) => i.id)).toEqual(["high", "low"]);
  });

  test("excludes incidents that don't match the severity/state filters", () => {
    const incidents = [makeIncident({ id: "a", state: "open", severity: "sev2" })];
    const restrictive = parseBoardFilters(new URLSearchParams("severity=1"));
    const grouped = groupAndSortIncidents(incidents, restrictive);
    expect(grouped.active).toHaveLength(0);
  });
});
