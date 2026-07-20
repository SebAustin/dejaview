import type { MemoryMatch } from "../../lib/api/types";
import { LatencyChip } from "../ui/LatencyChip";
import { Skeleton } from "../ui/Skeleton";
import { EmptyMemories } from "../ui/EmptyState";
import { MemoryMatchCard } from "./MemoryMatchCard";
import "./memory-panel.css";

export interface MemoryPanelProps {
  matches: MemoryMatch[];
  recallLatencyMs: number | null;
}

function MemoryPanelSkeleton() {
  return (
    <div className="memory-panel__list" aria-hidden="true">
      {[0, 1].map((i) => (
        <div className="memory-match-skeleton" key={i}>
          <Skeleton height="0.75rem" width="40%" />
          <Skeleton height="1rem" width="80%" />
          <Skeleton height="1.5rem" width="100%" />
        </div>
      ))}
    </div>
  );
}

/** The Recalled Memories rail — UX-SPEC §2.3/§3. `matches`/`recallLatencyMs` are real API data;
 * this component only presents them with the choreography, never fabricates timing. */
export function MemoryPanel({ matches, recallLatencyMs }: MemoryPanelProps) {
  const hasRecalled = recallLatencyMs !== null;
  const sortedMatches = [...matches].sort((a, b) => b.similarity - a.similarity);

  return (
    <section className="memory-panel" aria-labelledby="memory-panel-heading">
      <div className="memory-panel__header">
        <h2 id="memory-panel-heading" className="memory-panel__title">
          Recalled memories
        </h2>
        <LatencyChip latencyMs={recallLatencyMs} matchCount={matches.length} />
      </div>

      {!hasRecalled && <MemoryPanelSkeleton />}

      {hasRecalled && sortedMatches.length === 0 && <EmptyMemories />}

      {hasRecalled && sortedMatches.length > 0 && (
        <div className="memory-panel__list">
          {sortedMatches.map((match, index) => (
            <MemoryMatchCard key={match.id} match={match} isTopMatch={index === 0} index={index} />
          ))}
        </div>
      )}
    </section>
  );
}
