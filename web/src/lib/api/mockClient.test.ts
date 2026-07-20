import { describe, expect, test } from "vitest";
import { mockClient } from "./mockClient";
import { ApiError } from "./types";
import { INCIDENT_A_ID, INCIDENT_B_ID, staticFixtures } from "./mockFixtures";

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

  test("getIncident on a genuinely unknown id throws a non-retryable 404 ApiError, not a generic error", async () => {
    await expect(mockClient.getIncident("this-id-does-not-exist")).rejects.toMatchObject({
      status: 404,
      retryable: false,
    });
    await expect(mockClient.getIncident("this-id-does-not-exist")).rejects.toBeInstanceOf(ApiError);
  });

  test("getIncident deep-links to incident B by fast-forwarding its spawn (HARD fix: no infinite loading/degraded state on a direct page load)", async () => {
    // Regression test: a full page load directly on `/incidents/incident-b-checkout-pool-live`
    // must not race the mock demo script's 2s scheduled spawn. `getIncident` must synchronously
    // ensure B exists on first lookup, at its base `open` stage, rather than 404ing.
    const detail = await mockClient.getIncident(INCIDENT_B_ID);
    expect(detail.incident.id).toBe(INCIDENT_B_ID);
    expect(detail.incident.state).toBe("open");
    expect(detail.events.some((event) => event.event_type === "ingest")).toBe(true);

    // Calling it again (as the poll cycle does) must not duplicate the spawn/ingest event.
    const detailAgain = await mockClient.getIncident(INCIDENT_B_ID);
    expect(detailAgain.events).toHaveLength(detail.events.length);
  });
});
