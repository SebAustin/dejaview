import type { IncidentState } from "../../lib/api/types";
import { STATE_GLYPH, STATE_LABEL } from "../../lib/utils/state";
import { ThinkingDots } from "./ThinkingDots";
import "./state-badge.css";

const STATE_COLOR_VAR: Record<IncidentState, string> = {
  open: "var(--color-state-open)",
  diagnosing: "var(--color-state-diagnosing)",
  awaiting_human: "var(--color-state-mitigated)",
  mitigated: "var(--color-state-mitigated)",
  resolved: "var(--color-state-resolved)",
  failed: "var(--color-state-failed)",
  stale: "var(--color-state-stale)",
};

export interface StateBadgeProps {
  state: IncidentState;
  size?: "sm" | "md";
}

/** Pill badge: 16%-opacity background fill of the state color, full-opacity text — never a
 * solid-fill-with-white-text treatment (UX-SPEC §6.3, keeps one contrast matrix). */
export function StateBadge({ state, size = "sm" }: StateBadgeProps) {
  const color = STATE_COLOR_VAR[state];
  return (
    <span
      className={`state-badge${size === "md" ? " state-badge--md" : ""}`}
      style={{ background: `color-mix(in srgb, ${color} 16%, transparent)`, color }}
    >
      <span className="state-badge__glyph" aria-hidden="true">
        {STATE_GLYPH[state]}
      </span>
      <span>{STATE_LABEL[state]}</span>
      {state === "diagnosing" && <ThinkingDots />}
    </span>
  );
}
