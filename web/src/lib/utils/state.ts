import type { IncidentState } from "../api/types";

/** Mirrors PLAN.md §3.3's app-layer allowed-transition map so the dashboard never offers an
 * affordance for an illegal move (UX-SPEC §1.2). A transition to the current state is always
 * an idempotent no-op, matching the backend's checkpoint-replay semantics. */
const ALLOWED_TRANSITIONS: Record<IncidentState, readonly IncidentState[]> = {
  open: ["diagnosing", "failed", "stale"],
  diagnosing: ["awaiting_human", "mitigated", "resolved", "failed", "stale"],
  awaiting_human: ["mitigated", "resolved", "failed", "stale"],
  mitigated: ["resolved", "stale"],
  resolved: [],
  failed: [],
  stale: [],
};

export function isValidTransition(from: IncidentState, to: IncidentState): boolean {
  if (from === to) return true;
  return ALLOWED_TRANSITIONS[from].includes(to);
}

/** Ordered stepper stages for the detail-header state machine (UX-SPEC §2.3). `failed`/`stale`
 * are rendered as a distinct terminal glyph rather than inserted into this happy-path spine. */
export const STEPPER_STATES: readonly IncidentState[] = [
  "open",
  "diagnosing",
  "mitigated",
  "resolved",
];

/** Glyph per state, required so state is legible without color (UX-SPEC §5.2). */
export const STATE_GLYPH: Record<IncidentState, string> = {
  open: "○", // ○
  diagnosing: "◐", // ◐
  awaiting_human: "◑", // ◑ (shares mitigated's glyph family intentionally — both "in human hands")
  mitigated: "◑", // ◑
  resolved: "●", // ●
  failed: "✕", // ✕
  stale: "◌", // ◌
};

export const STATE_LABEL: Record<IncidentState, string> = {
  open: "open",
  diagnosing: "diagnosing",
  awaiting_human: "awaiting human",
  mitigated: "mitigated",
  resolved: "resolved",
  failed: "failed",
  stale: "stale",
};

/** Active vs. recently-closed grouping for the board (UX-SPEC §2.2). */
export function isActiveState(state: IncidentState): boolean {
  return state === "open" || state === "diagnosing" || state === "mitigated" || state === "awaiting_human";
}
