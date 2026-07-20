import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../lib/api";
import { boardFiltersToSearchParams, groupAndSortIncidents, parseBoardFilters } from "../lib/utils/boardFilters";
import { useAriaAnnouncer } from "../lib/hooks/useAriaAnnouncer";
import { useAutoFocusHeading } from "../lib/hooks/useAutoFocusHeading";
import { usePolling } from "../lib/hooks/usePolling";
import { useReportPollingStatus } from "../lib/hooks/useReportPollingStatus";
import { FilterBar } from "../components/incident-board/FilterBar";
import { IncidentTable, IncidentTableLoading } from "../components/incident-board/IncidentTable";
import { EmptyBoard } from "../components/ui/EmptyState";
import "../components/incident-board/incident-board.css";

export function BoardPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const filters = parseBoardFilters(searchParams);
  const headingRef = useAutoFocusHeading<HTMLHeadingElement>();
  const [message, announce] = useAriaAnnouncer();

  const { data, error, isLoading, refetch } = usePolling(api.listIncidents);
  useReportPollingStatus(data, error, refetch);

  const seenIdsRef = useRef<Set<string> | null>(null);
  const previousStateRef = useRef<Map<string, string>>(new Map());
  const [newArrivalIds, setNewArrivalIds] = useState<ReadonlySet<string>>(new Set());

  useEffect(() => {
    if (!data) return;
    const currentIds = new Set(data.incidents.map((incident) => incident.id));
    const previousIds = seenIdsRef.current;
    const previousStates = previousStateRef.current;

    if (previousIds) {
      const arrivals = data.incidents.filter((incident) => !previousIds.has(incident.id));
      const stateChanges = data.incidents.filter(
        (incident) =>
          previousIds.has(incident.id) && previousStates.get(incident.id) !== incident.state,
      );

      if (arrivals.length > 0) {
        setNewArrivalIds((current) => new Set([...current, ...arrivals.map((i) => i.id)]));
        announce(
          arrivals.length === 1
            ? `New incident: ${arrivals[0].service} — ${arrivals[0].title}`
            : `${arrivals.length} new incidents`,
        );
      } else if (stateChanges.length > 0) {
        const first = stateChanges[0];
        announce(
          stateChanges.length === 1
            ? `${first.service} moved to ${first.state}`
            : `${stateChanges.length} incidents changed state`,
        );
      }
    }

    seenIdsRef.current = currentIds;
    previousStateRef.current = new Map(data.incidents.map((incident) => [incident.id, incident.state]));
  }, [data, announce]);

  const grouped = data ? groupAndSortIncidents(data.incidents, filters) : null;

  return (
    <div className="container board">
      <h1 tabIndex={-1} ref={headingRef} className="visually-hidden">
        Incident board
      </h1>
      <div className="board__header">
        <h2 className="board__title">Incidents</h2>
        <FilterBar
          filters={filters}
          onChange={(next) => setSearchParams(boardFiltersToSearchParams(next))}
        />
      </div>

      <div aria-live="polite" className="visually-hidden">
        {message}
      </div>

      {isLoading && !data && <IncidentTableLoading />}

      {grouped && grouped.active.length === 0 && grouped.closed.length === 0 && <EmptyBoard />}

      {grouped && (grouped.active.length > 0 || grouped.closed.length > 0) && (
        <IncidentTable active={grouped.active} closed={grouped.closed} newArrivalIds={newArrivalIds} />
      )}
    </div>
  );
}
