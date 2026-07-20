import type { ChangeEvent } from "react";
import type { IncidentState, Severity } from "../../lib/api/types";
import type { BoardFilters, SortMode } from "../../lib/utils/boardFilters";

export interface FilterBarProps {
  filters: BoardFilters;
  onChange: (filters: BoardFilters) => void;
}

const SEVERITY_OPTIONS: Severity[] = ["sev1", "sev2", "sev3", "sev4"];
const STATE_OPTIONS: IncidentState[] = [
  "open",
  "diagnosing",
  "awaiting_human",
  "mitigated",
  "resolved",
  "failed",
  "stale",
];

function readSelectedOptions<T extends string>(event: ChangeEvent<HTMLSelectElement>): T[] {
  return Array.from(event.target.selectedOptions, (option) => option.value as T);
}

/** Filter/sort controls; state lives in the URL via the parent's `onChange` (UX-SPEC §2.2). */
export function FilterBar({ filters, onChange }: FilterBarProps) {
  return (
    <div className="filter-bar">
      <div className="filter-bar__field">
        <label className="filter-bar__label" htmlFor="filter-severity">
          Severity
        </label>
        <select
          id="filter-severity"
          className="filter-bar__select"
          multiple
          size={2}
          value={filters.severities}
          onChange={(event) =>
            onChange({ ...filters, severities: readSelectedOptions<Severity>(event) })
          }
        >
          {SEVERITY_OPTIONS.map((severity) => (
            <option key={severity} value={severity}>
              {severity.toUpperCase()}
            </option>
          ))}
        </select>
      </div>
      <div className="filter-bar__field">
        <label className="filter-bar__label" htmlFor="filter-state">
          State
        </label>
        <select
          id="filter-state"
          className="filter-bar__select"
          multiple
          size={2}
          value={filters.states}
          onChange={(event) =>
            onChange({ ...filters, states: readSelectedOptions<IncidentState>(event) })
          }
        >
          {STATE_OPTIONS.map((state) => (
            <option key={state} value={state}>
              {state}
            </option>
          ))}
        </select>
      </div>
      <div className="filter-bar__field">
        <label className="filter-bar__label" htmlFor="filter-sort">
          Sort
        </label>
        <select
          id="filter-sort"
          className="filter-bar__select"
          value={filters.sort}
          onChange={(event) => onChange({ ...filters, sort: event.target.value as SortMode })}
        >
          <option value="severity">Severity</option>
          <option value="new">Newest</option>
        </select>
      </div>
    </div>
  );
}
