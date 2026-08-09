import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

/**
 * `client.ts` reads `VITE_API_BASE_URL`/`VITE_API_KEY` into module-level constants at import
 * time, so each test stubs the env *before* a fresh dynamic import (`vi.resetModules()` first)
 * rather than after a static top-level import.
 */
async function importFreshApiClient() {
  vi.resetModules();
  vi.stubEnv("VITE_API_BASE_URL", "http://localhost:9999");
  vi.stubEnv("VITE_API_KEY", "test-demo-key");
  const mod = await import("./client");
  return mod.apiClient;
}

describe("apiClient", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    globalThis.fetch = vi.fn();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.unstubAllEnvs();
  });

  test("abandonIncident POSTs to /incidents/{id}/abandon with the reason payload", async () => {
    vi.mocked(globalThis.fetch).mockResolvedValue(
      new Response(JSON.stringify({ incident: { id: "incident-x", state: "stale" } }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );

    const apiClient = await importFreshApiClient();
    const response = await apiClient.abandonIncident("incident-x", { reason: "wedged run" });

    expect(response.incident.state).toBe("stale");
    expect(globalThis.fetch).toHaveBeenCalledWith(
      "http://localhost:9999/incidents/incident-x/abandon",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ reason: "wedged run" }),
      }),
    );
  });

  test("abandonIncident with no payload sends reason: null", async () => {
    vi.mocked(globalThis.fetch).mockResolvedValue(
      new Response(JSON.stringify({ incident: { id: "incident-x", state: "stale" } }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );

    const apiClient = await importFreshApiClient();
    await apiClient.abandonIncident("incident-x");

    expect(globalThis.fetch).toHaveBeenCalledWith(
      "http://localhost:9999/incidents/incident-x/abandon",
      expect.objectContaining({ body: JSON.stringify({ reason: null }) }),
    );
  });

  test("a 409 surfaces the backend's real `{\"error\": ...}` envelope message, not a generic failure", async () => {
    // `api/router.py::build_response` — this is the ACTUAL body shape the deployed backend
    // sends for an InvalidTransitionError, confirmed against `api/router.py` and
    // `api/errors.py`. Never `{"detail": ...}` or `{"message": ...}`.
    vi.mocked(globalThis.fetch).mockResolvedValue(
      new Response(
        JSON.stringify({
          error: "incident is currently 'resolved'; it cannot be transitioned to 'stale' from there",
          current_state: "resolved",
        }),
        { status: 409, headers: { "content-type": "application/json" } },
      ),
    );

    const apiClient = await importFreshApiClient();

    await expect(apiClient.abandonIncident("incident-x")).rejects.toMatchObject({
      name: "ApiError",
      status: 409,
      retryable: false,
      message: "incident is currently 'resolved'; it cannot be transitioned to 'stale' from there",
    });
  });

  test("a non-JSON error body falls back to statusText rather than throwing while parsing", async () => {
    vi.mocked(globalThis.fetch).mockResolvedValue(
      new Response("<html>gateway timeout</html>", {
        status: 504,
        statusText: "Gateway Timeout",
        headers: { "content-type": "text/html" },
      }),
    );

    const apiClient = await importFreshApiClient();

    await expect(apiClient.abandonIncident("incident-x")).rejects.toMatchObject({
      status: 504,
      retryable: true,
      message: "Gateway Timeout",
    });
  });
});
