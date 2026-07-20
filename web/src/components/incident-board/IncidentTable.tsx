import { useState } from "react";
import type { Incident } from "../../lib/api/types";
import { Skeleton } from "../ui/Skeleton";
import { IncidentRow } from "./IncidentRow";

export interface IncidentTableProps {
  active: Incident[];
  closed: Incident[];
  newArrivalIds: ReadonlySet<string>;
}

const COLUMN_HEADERS = ["Severity", "Service", "State", "Summary", "Reported"];

function SkeletonRows({ count }: { count: number }) {
  return (
    <>
      {Array.from({ length: count }, (_, i) => (
        <tr className="incident-table__skeleton-row" key={i}>
          <td colSpan={COLUMN_HEADERS.length}>
            <Skeleton height="2.25rem" />
          </td>
        </tr>
      ))}
    </>
  );
}

export function IncidentTableLoading() {
  return (
    <table className="incident-table" aria-busy="true">
      <caption className="visually-hidden">Incidents (loading)</caption>
      <tbody>
        <SkeletonRows count={4} />
      </tbody>
    </table>
  );
}

export function IncidentTable({ active, closed, newArrivalIds }: IncidentTableProps) {
  const [closedExpanded, setClosedExpanded] = useState(false);

  return (
    <table className="incident-table">
      <caption className="visually-hidden">Incidents</caption>
      <thead>
        <tr>
          {COLUMN_HEADERS.map((header) => (
            <th key={header} scope="col" className="visually-hidden">
              {header}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        <tr>
          <td colSpan={COLUMN_HEADERS.length} className="board__group-label">
            Active ({active.length})
          </td>
        </tr>
        {active.map((incident) => (
          <IncidentRow key={incident.id} incident={incident} isNewArrival={newArrivalIds.has(incident.id)} />
        ))}
      </tbody>
      {closed.length > 0 && (
        <tbody>
          <tr>
            <td colSpan={COLUMN_HEADERS.length}>
              <button
                type="button"
                className="board__group-toggle"
                aria-expanded={closedExpanded}
                onClick={() => setClosedExpanded((current) => !current)}
              >
                <span className="board__group-label" style={{ margin: 0 }}>
                  Recently closed ({closed.length})
                </span>
                <span aria-hidden="true">{closedExpanded ? "▾" : "▸"}</span>
              </button>
            </td>
          </tr>
          {closedExpanded &&
            closed.map((incident) => <IncidentRow key={incident.id} incident={incident} />)}
        </tbody>
      )}
    </table>
  );
}
