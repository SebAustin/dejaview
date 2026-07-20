import { apiClient } from "./client";
import { mockClient } from "./mockClient";
import type { DejaViewApiClient } from "./types";

/** `VITE_MOCK=1` runs the dashboard entirely against the in-memory fixture dataset — no
 * network calls — for local dev, screenshots, and the demo-video fallback. */
export const isMockMode = import.meta.env.VITE_MOCK === "1";

export const api: DejaViewApiClient = isMockMode ? mockClient : apiClient;

export * from "./types";
