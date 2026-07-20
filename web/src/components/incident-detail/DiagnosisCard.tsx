import type { Diagnosis } from "../../lib/api/types";
import { Skeleton } from "../ui/Skeleton";
import { ThinkingDots } from "../ui/ThinkingDots";
import "./diagnosis-card.css";

export interface DiagnosisCardProps {
  diagnosis: Diagnosis | null;
  matchCount: number;
  isLoading: boolean;
  onCitationClick?: () => void;
}

/** UX-SPEC §6.7. `matchCount` (not `cited_memory_ids.length`) drives the "no prior incident"
 * vs. "based on N" copy, since a diagnosis can exist with zero recalled matches (§7.4). */
export function DiagnosisCard({ diagnosis, matchCount, isLoading, onCitationClick }: DiagnosisCardProps) {
  if (isLoading || !diagnosis) {
    return (
      <div className="diagnosis-card" aria-busy="true">
        <p className="diagnosis-card__loading-label">
          Agent is diagnosing… <ThinkingDots />
        </p>
        <Skeleton height="1rem" width="90%" />
        <Skeleton height="1rem" width="75%" />
        <Skeleton height="1rem" width="60%" />
      </div>
    );
  }

  return (
    <div className="diagnosis-card">
      <div>
        <p className="diagnosis-card__section-title">Diagnosis</p>
        <p className="diagnosis-card__body">{diagnosis.text}</p>
      </div>
      {diagnosis.remediation_text && (
        <div>
          <p className="diagnosis-card__section-title">Proposed remediation</p>
          <p className="diagnosis-card__body">{diagnosis.remediation_text}</p>
        </div>
      )}
      <button
        type="button"
        className="diagnosis-card__citation"
        onClick={onCitationClick}
        disabled={matchCount === 0}
        style={matchCount === 0 ? { background: "none", border: "none", cursor: "default", textAlign: "left", padding: 0 } : { background: "none", border: "none", cursor: "pointer", textAlign: "left", padding: 0 }}
      >
        {matchCount === 0
          ? "No prior incident recalled — first occurrence"
          : `Based on ${matchCount} recalled incident${matchCount === 1 ? "" : "s"} ↗`}
      </button>
    </div>
  );
}
