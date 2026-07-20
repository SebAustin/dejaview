import type { Severity } from "../api/types";

/** `sev1..sev4` -> 1..4, for components (`SeverityDot`) that key off the numeric level. */
export function severityLevel(severity: Severity): 1 | 2 | 3 | 4 {
  return Number(severity.replace("sev", "")) as 1 | 2 | 3 | 4;
}

export const SEVERITY_LABEL: Record<Severity, string> = {
  sev1: "SEV1",
  sev2: "SEV2",
  sev3: "SEV3",
  sev4: "SEV4",
};

/** Sort weight: sev1 (most severe) sorts first. */
export function severityWeight(severity: Severity): number {
  return severityLevel(severity);
}
