import type { Severity } from "../../lib/api/types";
import { SEVERITY_LABEL, severityLevel } from "../../lib/utils/severity";
import "./severity-dot.css";

const SEVERITY_COLOR_VAR: Record<Severity, string> = {
  sev1: "var(--color-severity-1)",
  sev2: "var(--color-severity-2)",
  sev3: "var(--color-severity-3)",
  sev4: "var(--color-severity-4)",
};

export interface SeverityDotProps {
  severity: Severity;
  /** Renders the "SEV1" text label alongside the dot (default true). Color is never the only
   * signal (UX-SPEC §5.2); if suppressed, an `aria-label` is applied instead. */
  label?: boolean;
}

export function SeverityDot({ severity, label = true }: SeverityDotProps) {
  const text = SEVERITY_LABEL[severity];
  const dot = (
    <span
      className="severity-dot"
      style={{ background: SEVERITY_COLOR_VAR[severity] }}
      aria-hidden={label ? undefined : "true"}
    />
  );

  if (!label) {
    return (
      <span className="severity-dot-group" role="img" aria-label={`Severity ${severityLevel(severity)}`}>
        {dot}
      </span>
    );
  }

  return (
    <span className="severity-dot-group">
      {dot}
      <span>{text}</span>
    </span>
  );
}
