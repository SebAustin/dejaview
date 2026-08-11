import type { MouseEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import type { Incident } from "../../lib/api/types";
import { relativeTime, absoluteTime } from "../../lib/utils/time";
import { SeverityDot } from "../ui/SeverityDot";
import { StateBadge } from "../ui/StateBadge";

export interface IncidentRowProps {
  incident: Incident;
  isNewArrival?: boolean;
}

/** Rendered as a `<tr>` — screen-reader row/column semantics for dense tabular SRE data, with
 * card-like framing applied via CSS rather than a literal div-card grid (UX-SPEC §2.2).
 *
 * The full row is a click target via a real `onClick` handler on the `<tr>` (see
 * `incident-board.css` for why: a `position: absolute` stretched-pseudo-element over a table
 * row failed real pointer hit-testing in a browser smoke test). The visible `<Link>` inside the
 * service cell remains the single real, keyboard-operable anchor — clicks that originate on it
 * are left to native anchor behavior (so ctrl/cmd/middle-click "open in new tab" still works);
 * every other click anywhere in the row navigates programmatically.
 */
export function IncidentRow({ incident, isNewArrival = false }: IncidentRowProps) {
  const navigate = useNavigate();
  const href = `/incidents/${incident.id}`;

  function handleRowClick(event: MouseEvent<HTMLTableRowElement>) {
    // Primary button, no modifier keys only — anything else (middle-click, ctrl/cmd-click,
    // shift-click) is a "open in new tab/window" gesture we must not hijack.
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
      return;
    }
    // A click that landed on the real anchor (or inside it) is already handled by the browser's
    // native navigation — calling `navigate()` again would be redundant (and would break
    // modifier-click behavior on the anchor itself, which never reaches this branch anyway
    // since the guard above already returned for those).
    if ((event.target as HTMLElement).closest("a")) return;
    navigate(href);
  }

  return (
    <tr
      className={`incident-row${isNewArrival ? " incident-row--new-arrival" : ""}`}
      role="row"
      onClick={handleRowClick}
    >
      <td role="cell">
        <SeverityDot severity={incident.severity} />
      </td>
      <td role="cell">
        <Link className="incident-row__link incident-row__service" to={href}>
          {incident.service}
          <span className="visually-hidden"> — open incident: {incident.title}</span>
        </Link>
      </td>
      <td role="cell">
        <StateBadge state={incident.state} />
      </td>
      <td role="cell">
        <span className="incident-row__title">{incident.title}</span>
      </td>
      <td role="cell">
        <time className="incident-row__time" dateTime={incident.created_at} title={absoluteTime(incident.created_at)}>
          {relativeTime(incident.created_at)}
        </time>
      </td>
    </tr>
  );
}
