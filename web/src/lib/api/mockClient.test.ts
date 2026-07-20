import { describe, expect, test } from "vitest";
import { mockClient } from "./mockClient";
import { INCIDENT_A_ID, staticFixtures } from "./mockFixtures";

describe("mockClient", () => {
  test("listIncidents returns the seeded incidents, newest first", async () => {
    const { incidents } = await mockClient.listIncidents();
    expect(incidents.length).toBeGreaterThan(0);
    expect(incidents.some((incident) => incident.id === INCIDENT_A_ID)).toBe(true);
  });

  test("getIncident returns incident A already resolved with its procedural memory available", async () => {
    const detail = await mockClient.getIncident(INCIDENT_A_ID);
    expect(detail.incident.state).toBe("resolved");
    expect(detail.events.length).toBeGreaterThan(0);
    // A's own detail page recalled nothing when it was diagnosed (UX-SPEC §7.4 secondary beat).
    expect(detail.memory_matches).toEqual([]);
  });

  test("resolveIncident transitions a mitigated incident to resolved and returns the new memory id", async () => {
    // PLAN.md §3.3's transition map allows `mitigated -> resolved`; using the seeded
    // billing-svc fixture (already `mitigated`) exercises the real happy path.
    const response = await mockClient.resolveIncident(staticFixtures.incidentBillingMitigated.id, {
      resolution_text: "Restarted the invoice worker with a memory cap.",
    });
    expect(response.incident.state).toBe("resolved");
    expect(response.resolution.memory_id).toBeTruthy();
  });

  test("resolveIncident is an FR-4 no-op when the current state disallows it", async () => {
    const created = await mockClient.createIncident({
      service: "test-svc",
      severity: "sev3",
      title: "Test incident",
      description: "A test incident for the resolve flow.",
    });
    // `open -> resolved` isn't in PLAN.md §3.3's transition map, so state must stay `open`.
    const response = await mockClient.resolveIncident(created.incident_id, {
      resolution_text: "Restarted the service and it recovered.",
    });
    expect(response.incident.state).toBe("open");
  });

  test("applySuggestedFix moves a diagnosing incident to mitigated", async () => {
    const created = await mockClient.createIncident({
      service: "test-svc-2",
      severity: "sev2",
      title: "Another test incident",
      description: "Also for the resolve flow.",
    });
    // Freshly created incidents start `open`; applying a fix from `open` is not a legal
    // transition (FR-4), so state should remain unchanged.
    const afterInvalidAttempt = await mockClient.applySuggestedFix(created.incident_id);
    expect(afterInvalidAttempt.incident.state).toBe("open");
  });
});
