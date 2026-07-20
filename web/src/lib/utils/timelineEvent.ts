import type { IncidentEventType } from "../api/types";

export type TimelineVariant = "agent-thought" | "tool-call" | "state-change" | "human-action";

/** Maps the persisted `incident_events.event_type` (PLAN.md §3) onto the 4 timeline node
 * variants defined in UX-SPEC §6.4. `diagnosis`/`remediation` are agent-authored conclusions,
 * grouped under `agent-thought`; `ingest` is a system/lifecycle marker, grouped under
 * `state-change`. */
export function eventTypeToVariant(eventType: IncidentEventType): TimelineVariant {
  switch (eventType) {
    case "agent_message":
    case "diagnosis":
    case "remediation":
      return "agent-thought";
    case "tool_call":
      return "tool-call";
    case "human_action":
      return "human-action";
    case "state_change":
    case "ingest":
    default:
      return "state-change";
  }
}

export const VARIANT_GLYPH: Record<TimelineVariant, string> = {
  "agent-thought": "✳",
  "tool-call": "◆",
  "state-change": "●",
  "human-action": "▲",
};

export const VARIANT_COLOR_VAR: Record<TimelineVariant, string> = {
  "agent-thought": "var(--color-memory-500)",
  "tool-call": "var(--color-accent-cyan-500)",
  "state-change": "var(--color-text-tertiary)",
  "human-action": "var(--color-human)",
};
