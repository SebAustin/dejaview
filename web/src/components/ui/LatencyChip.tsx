import "./latency-chip.css";

export interface LatencyChipProps {
  latencyMs: number | null;
  matchCount: number;
}

/** Microcopy per UX-SPEC §8. Small and unobtrusive by design — a credibility detail for
 * technical judges re-watching, never competing with the similarity number (§3). */
export function LatencyChip({ latencyMs, matchCount }: LatencyChipProps) {
  let text: string;
  if (latencyMs === null) {
    text = "⟲ recalling memory…";
  } else if (matchCount === 0) {
    text = `⟲ searched memory in ${latencyMs}ms — 0 matches`;
  } else {
    text = `⟲ recalled from memory in ${latencyMs}ms`;
  }
  return <span className="latency-chip">{text}</span>;
}
