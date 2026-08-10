import type { IncidentState } from "../api/types";

/** Mirrors `memory/state_transitions.py::ALLOWED_TRANSITIONS` exactly — that module is the
 * ground truth the backend validates every write against, so this map must never drift from
 * it (a prior drift here — this map used to also allow `diagnosing -> resolved` and omit
 * `mitigated -> failed` — is what let the dashboard offer affordances the backend would
 * reject with a 409, and separately disable "Apply Suggested Fix"/"Resolve with Notes" in
 * `awaiting_human`, the state every real agent run finalizes at). A transition to the current
 * state is always an idempotent no-op, matching the backend's checkpoint-replay semantics. */
const ALLOWED_TRANSITIONS: Record<IncidentState, readonly IncidentState[]> = {
  open: ["diagnosing", "failed", "stale"],
  diagnosing: ["awaiting_human", "mitigated", "failed", "stale"],
  awaiting_human: ["mitigated", "resolved", "failed", "stale"],
  mitigated: ["resolved", "failed", "stale"],
  resolved: [],
  failed: [],
  stale: [],
};

/** True when `from -> to` is a legal incident state transition per the backend's state
 * machine, INCLUDING the self-transition no-op (`from === to`) the backend always accepts for
 * checkpoint-replay idempotency (`memory/state_transitions.py::is_noop_transition`). Correct
 * for mirroring a write the backend would accept (e.g. `mockClient`'s simulated calls) — NOT
 * for gating a user-facing button, where offering an action that only replays the current
 * state (e.g. "Apply Suggested Fix" while already `mitigated`) is confusing, not idempotent
 * safety. Use {@link canTransitionTo} for that. */
export function isValidTransition(from: IncidentState, to: IncidentState): boolean {
  if (from === to) return true;
  return ALLOWED_TRANSITIONS[from].includes(to);
}

/** Like {@link isValidTransition} but excludes the self-transition no-op — the single source
 * of truth every state-dependent UI affordance (`ActionBar`) must derive its enablement from.
 * Never re-implement this as inline state string comparisons (that's exactly how the
 * dashboard's CTAs went stale, see {@link isValidTransition}'s docstring), and never use
 * `isValidTransition` directly for a button — a terminal/completed state must never re-offer
 * its own one-shot action just because a self-transition happens to be a legal no-op. */
export function canTransitionTo(from: IncidentState, to: IncidentState): boolean {
  return from !== to && isValidTransition(from, to);
}

/** States in which the "Acknowledge" action is offered. Unlike Apply/Resolve/Abandon, Ack
 * isn't a state transition at all — `api/actions.py::handle_acknowledge_incident` appends a
 * `human_action` audit event and never checks or changes the incident's state — so it can't
 * be derived from {@link isValidTransition}. Restricting it to the pre-handoff phase is a
 * deliberate product scope decision (UX-SPEC §6.9: acknowledging is only meaningful before
 * the agent's diagnosis puts the incident in human hands), not a backend constraint. */
export const ACKNOWLEDGEABLE_STATES: readonly IncidentState[] = ["open", "diagnosing"];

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
