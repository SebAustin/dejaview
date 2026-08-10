import { Link } from "react-router-dom";
import type { MemoryMatch, Severity } from "../../lib/api/types";
import { useReducedMotion } from "../../lib/hooks/useReducedMotion";
import { SeverityDot } from "../ui/SeverityDot";
import { ConfidenceMeter } from "../ui/ConfidenceMeter";
import { relativeAndAbsolute } from "../../lib/utils/time";

const STAGGER_MS = 90;
const CARD_LAND_MS = 400;

export interface MemoryMatchCardProps {
  match: MemoryMatch;
  isTopMatch: boolean;
  /** Position in the entrance stagger (0 = first). */
  index: number;
}

/** UX-SPEC §6.5 — the hero component. Full choreography per §3: staggered spring entrance,
 * count-up similarity, and (top match only) a gradient border + glow that settle in after the
 * count-up, all `transform`/`opacity` only with a full `prefers-reduced-motion` fallback. */
export function MemoryMatchCard({ match, isTopMatch, index }: MemoryMatchCardProps) {
  const reducedMotion = useReducedMotion();
  const entranceDelay = reducedMotion ? 0 : index * STAGGER_MS;
  const countUpDelay = reducedMotion ? 0 : index * STAGGER_MS + CARD_LAND_MS;

  const service = typeof match.metadata.service === "string" ? match.metadata.service : "unknown-service";
  const severity = (match.metadata.severity as Severity | undefined) ?? "sev4";
  const resolvedAt = typeof match.metadata.resolved_at === "string" ? match.metadata.resolved_at : match.created_at;
  const title = typeof match.metadata.title === "string" ? match.metadata.title : match.content.slice(0, 80);

  const href = match.source_incident_id ? `/incidents/${match.source_incident_id}` : undefined;
  const className = `memory-match-card${isTopMatch ? " memory-match-card--top" : ""}`;
  const style = { animationDelay: `${entranceDelay}ms` };

  // Solution-verifier residual UI oddity: below the top-match threshold, a card can BE a
  // procedural memory that ranked into the raw vector top-k on its own merit — its `content`
  // (the fix text) is already what's rendered as the card's title above, and `api/incidents.py`
  // correctly reports `resolution: null` for it (it can't cite itself as "the fix for this
  // card"; `fix.id == primary.id`). Rendering the generic empty-resolution callout under a
  // title that already IS the fix text ("No recorded fix on file" directly beneath the fix)
  // is self-contradictory, so this specific combination suppresses that callout rather than
  // showing it. An episodic card with no procedural sibling recalled still gets the callout —
  // that one has nothing else on the card describing a fix, so the honest "none on file" state
  // is exactly right there.
  const isSelfDescribingProceduralCard = match.kind === "procedural" && match.resolution === null;

  const content = (
    <>
      {isTopMatch && <span className="memory-match-card__eyebrow">BEST MATCH</span>}
      <div className="memory-match-card__row">
        <div className="memory-match-card__meta">
          <span className="memory-match-card__service">
            <SeverityDot severity={severity} />
            <span data-mono>{service}</span>
          </span>
          <span className="memory-match-card__title">{title}</span>
          <span className="memory-match-card__resolved-at">{relativeAndAbsolute(resolvedAt)}</span>
        </div>
        <div className="memory-match-card__meter">
          <ConfidenceMeter
            score={match.similarity}
            size={isTopMatch ? "lg" : "md"}
            animate={!reducedMotion}
            animateDelayMs={countUpDelay}
          />
        </div>
      </div>
      {match.resolution && (
        <div className="memory-match-card__callout" style={{ animationDelay: `${countUpDelay + 700}ms` }}>
          <span className="memory-match-card__callout-label">✓ What fixed it last time</span>
          <p className="memory-match-card__callout-body">{match.resolution.text}</p>
          {href && <span className="memory-match-card__read-more">Read full resolution ↗</span>}
        </div>
      )}
      {!match.resolution && !isSelfDescribingProceduralCard && (
        <div
          className="memory-match-card__callout memory-match-card__callout--empty"
          style={{ animationDelay: `${countUpDelay + 700}ms` }}
        >
          <span className="memory-match-card__callout-label memory-match-card__callout-label--empty">
            No recorded fix on file
          </span>
        </div>
      )}
    </>
  );

  if (href) {
    return (
      <Link to={href} className={className} style={style}>
        {content}
      </Link>
    );
  }

  return (
    <div className={className} style={style}>
      {content}
    </div>
  );
}
