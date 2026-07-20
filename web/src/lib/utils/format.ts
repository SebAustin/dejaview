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

/** Short incident id fragment for compact mono display (e.g. `inc_8f2a1c`), UX-SPEC §2.3.
 *
 * A trailing `…` is appended whenever the id was actually shortened, so the truncation reads
 * as intentional (an ellipsis) rather than an arbitrary mid-word clip — this matters for the
 * mock fixtures' human-readable ids (e.g. `incident-b-checkout-pool-live`), which otherwise
 * produce an oddly-clipped `inc_incide` with no visual cue that it's abbreviated. Pair with a
 * `title` attribute carrying the full id at the call site so the untruncated value is always
 * available on hover/focus. */
export function shortId(id: string, prefix = "inc"): string {
  const stripped = id.replace(/-/g, "");
  const truncated = stripped.slice(0, 6);
  const wasTruncated = stripped.length > truncated.length;
  return `${prefix}_${truncated}${wasTruncated ? "…" : ""}`;
}
