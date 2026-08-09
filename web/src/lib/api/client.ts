import type {
  AbandonIncidentPayload,
  AbandonIncidentResponse,
  CreateIncidentPayload,
  CreateIncidentResponse,
  DejaViewApiClient,
  IncidentDetailResponse,
  IncidentListResponse,
  ResolveIncidentPayload,
  ResolveIncidentResponse,
} from "./types";
import { ApiError } from "./types";

const BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/+$/, "");
const API_KEY = import.meta.env.VITE_API_KEY ?? "";

/**
 * Performs a single request against the DejaView Lambda Function URL, attaching the shared
 * demo API key (NFR-10) and translating transport/HTTP failures into a typed {@link ApiError}
 * so callers (the polling hook, the action bar) can distinguish retryable connectivity issues
 * from permanent 4xx failures.
 */
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  if (!BASE_URL) {
    throw new ApiError("VITE_API_BASE_URL is not configured.", null, true);
  }

  let response: Response;
  try {
    response = await fetch(`${BASE_URL}${path}`, {
      ...init,
      headers: {
        "content-type": "application/json",
        "x-api-key": API_KEY,
        ...init?.headers,
      },
    });
  } catch (cause) {
    throw new ApiError(
      cause instanceof Error ? cause.message : "Network request failed.",
      null,
      true,
    );
  }

  if (!response.ok) {
    const retryable = response.status >= 500 || response.status === 429;
    let detail = response.statusText;
    try {
      // `api/router.py::build_response` — every error response body the backend actually
      // sends is `{"error": "..."}` (plus `current_state` on a 409 transition conflict);
      // `detail`/`message` are defensive fallbacks only, kept in case a future revision of
      // the API (or a proxy in front of it) uses a different envelope.
      const body = (await response.json()) as { error?: string; detail?: string; message?: string };
      detail = body.error ?? body.detail ?? body.message ?? detail;
    } catch {
      // Non-JSON error body: fall back to statusText.
    }
    throw new ApiError(detail, response.status, retryable);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

export const apiClient: DejaViewApiClient = {
  listIncidents: () => request<IncidentListResponse>("/incidents"),

  getIncident: (id) => request<IncidentDetailResponse>(`/incidents/${encodeURIComponent(id)}`),

  createIncident: (payload: CreateIncidentPayload) =>
    request<CreateIncidentResponse>("/incidents", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  acknowledgeIncident: (id, note) =>
    request<IncidentDetailResponse>(`/incidents/${encodeURIComponent(id)}/acknowledge`, {
      method: "POST",
      body: JSON.stringify({ note: note ?? null }),
    }),

  applySuggestedFix: (id) =>
    request<IncidentDetailResponse>(`/incidents/${encodeURIComponent(id)}/apply-fix`, {
      method: "POST",
      body: JSON.stringify({}),
    }),

  resolveIncident: (id, payload: ResolveIncidentPayload) =>
    request<ResolveIncidentResponse>(`/incidents/${encodeURIComponent(id)}/resolve`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  abandonIncident: (id, payload?: AbandonIncidentPayload) =>
    request<AbandonIncidentResponse>(`/incidents/${encodeURIComponent(id)}/abandon`, {
      method: "POST",
      body: JSON.stringify({ reason: payload?.reason ?? null }),
    }),
};
