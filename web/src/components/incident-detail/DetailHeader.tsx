import { Link } from "react-router-dom";
import type { RefObject } from "react";
import type { Incident } from "../../lib/api/types";
import { relativeTime, absoluteTime } from "../../lib/utils/time";
import { shortId } from "../../lib/utils/format";
import { SeverityDot } from "../ui/SeverityDot";
import { StateStepper } from "./StateStepper";
import "./detail-layout.css";

export interface DetailHeaderProps {
  incident: Incident;
  headingRef: RefObject<HTMLHeadingElement | null>;
}

export function DetailHeader({ incident, headingRef }: DetailHeaderProps) {
  return (
    <>
      <Link to="/" className="detail__back">
        ← Incidents
      </Link>
      <div className="detail__header">
        <SeverityDot severity={incident.severity} />
        <h1 tabIndex={-1} ref={headingRef} className="detail__title">
          {incident.service} — {incident.title}
        </h1>
        <p className="detail__description">{incident.description}</p>
        <StateStepper state={incident.state} />
        <p className="detail__meta">
          opened <span title={absoluteTime(incident.created_at)}>{relativeTime(incident.created_at)}</span> ·{" "}
          <span className="detail__meta-id" title={incident.id}>
            {shortId(incident.id)}
          </span>
        </p>
      </div>
    </>
  );
}
