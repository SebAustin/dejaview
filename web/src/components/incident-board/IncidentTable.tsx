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
        <tr className="incident-table__skeleton-row" role="row" key={i}>
          <td role="cell" colSpan={COLUMN_HEADERS.length}>
            <Skeleton height="2.25rem" />
          </td>
        </tr>
      ))}
    </>
  );
}

export function IncidentTableLoading() {
  return (
    <table className="incident-table" role="table" aria-busy="true">
      <caption className="visually-hidden">Incidents (loading)</caption>
      <tbody role="rowgroup">
        <SkeletonRows count={4} />
      </tbody>
    </table>
  );
}

/** Below `--bp-lg` (1024px, docs/UX-SPEC.md §2 — "Board gains fixed-width status column" only
 * from `--bp-lg` up) `incident-board.css` visually reflows each `<tr>` into a stacked card via
 * CSS Grid instead of side-by-side table columns — Defect 1 (solution-verifier): the unmodified
 * table forced ~819px of intrinsic column width into a 320-768px viewport, pushing every row's
 * title and timestamp fully off-screen.
 *
 * The markup underneath stays a real `<table>` (UX-SPEC §2.2 requires it for row/column
 * screen-reader semantics over a `<div>` card grid) at every breakpoint. Browsers compute
 * implicit table/row/cell ARIA roles from the *used* CSS `display` value — once `display`
 * stops being a table-related value below `--bp-lg`, that implicit mapping is lost. `role`,
 * `role="rowgroup"`, `role="row"`, `role="cell"` below make the table semantics explicit and
 * therefore independent of which CSS layout is currently rendering it. */
export function IncidentTable({ active, closed, newArrivalIds }: IncidentTableProps) {
  const [closedExpanded, setClosedExpanded] = useState(false);

  return (
    <table className="incident-table" role="table">
      <caption className="visually-hidden">Incidents</caption>
      <thead role="rowgroup">
        <tr role="row">
          {COLUMN_HEADERS.map((header) => (
            <th key={header} scope="col" role="columnheader" className="visually-hidden">
              {header}
            </th>
          ))}
        </tr>
      </thead>
      <tbody role="rowgroup">
        <tr role="row">
          <td role="cell" colSpan={COLUMN_HEADERS.length} className="board__group-label">
            Active ({active.length})
          </td>
        </tr>
        {active.map((incident) => (
          <IncidentRow key={incident.id} incident={incident} isNewArrival={newArrivalIds.has(incident.id)} />
        ))}
      </tbody>
      {closed.length > 0 && (
        <tbody role="rowgroup">
          <tr role="row">
            <td role="cell" colSpan={COLUMN_HEADERS.length}>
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
