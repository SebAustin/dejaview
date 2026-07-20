/** Score (0..1) -> whole-percent integer for display. */
export function toPercent(score: number): number {
  return Math.round(score * 100);
}

export type MatchStrength = "strong" | "possible" | "weak";

/** Qualitative band per UX-SPEC §6.6 ConfidenceMeter — score is a 0..1 similarity/confidence. */
export function matchStrength(score: number): MatchStrength {
  const pct = toPercent(score);
  if (pct >= 85) return "strong";
  if (pct >= 65) return "possible";
  return "weak";
}

export const MATCH_STRENGTH_LABEL: Record<MatchStrength, string> = {
  strong: "Strong match",
  possible: "Possible match",
  weak: "Weak match",
};

/** Short incident id fragment for compact mono display (e.g. `inc_8f2a1c`), UX-SPEC §2.3. */
export function shortId(id: string, prefix = "inc"): string {
  return `${prefix}_${id.replace(/-/g, "").slice(0, 6)}`;
}
