import { Link } from "react-router-dom";
import type { Incident } from "../../lib/api/types";
import { relativeTime, absoluteTime } from "../../lib/utils/time";
import { SeverityDot } from "../ui/SeverityDot";
import { StateBadge } from "../ui/StateBadge";

export interface IncidentRowProps {
  incident: Incident;
  isNewArrival?: boolean;
}

/** Rendered as a `<tr>` — screen-reader row/column semantics for dense tabular SRE data, with
 * card-like framing applied via CSS rather than a literal div-card grid (UX-SPEC §2.2). */
export function IncidentRow({ incident, isNewArrival = false }: IncidentRowProps) {
  return (
    <tr className={`incident-row${isNewArrival ? " incident-row--new-arrival" : ""}`}>
      <td>
        <SeverityDot severity={incident.severity} />
      </td>
      <td>
        <Link className="incident-row__link incident-row__service" to={`/incidents/${incident.id}`}>
          {incident.service}
          <span className="visually-hidden"> — open incident: {incident.title}</span>
        </Link>
      </td>
      <td>
        <StateBadge state={incident.state} />
      </td>
      <td>
        <span className="incident-row__title">{incident.title}</span>
      </td>
      <td>
        <time className="incident-row__time" dateTime={incident.created_at} title={absoluteTime(incident.created_at)}>
          {relativeTime(incident.created_at)}
        </time>
      </td>
    </tr>
  );
}
