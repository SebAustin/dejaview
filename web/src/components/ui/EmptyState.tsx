import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { EchoNoReturnIcon } from "../icons/EchoNoReturnIcon";
import { WordmarkIcon } from "../icons/WordmarkIcon";
import "./empty-state.css";

export interface EmptyStateProps {
  icon: ReactNode;
  heading: string;
  body: ReactNode;
  centered?: boolean;
}

export function EmptyState({ icon, heading, body, centered = false }: EmptyStateProps) {
  return (
    <div className={`empty-state${centered ? " empty-state--centered" : ""}`}>
      <span className="empty-state__icon">{icon}</span>
      <p className="empty-state__heading">{heading}</p>
      <p className="empty-state__body">{body}</p>
    </div>
  );
}

/** First-run board (UX-SPEC §6.8, §7.1) — an on-camera-safe cold-open state, not a dead end. */
export function EmptyBoard() {
  return (
    <EmptyState
      icon={<WordmarkIcon size={40} />}
      heading="Waiting for the first incident."
      body={
        <>
          Fire one from the chaos simulator, or <code>POST /incidents</code> to get started.
        </>
      }
      centered
    />
  );
}

/** Zero memory matches, reframed as evidence the system learns (UX-SPEC §6.8/§7.4). */
export function EmptyMemories() {
  return (
    <EmptyState
      icon={<EchoNoReturnIcon size={36} />}
      heading="No matching memories — this is new."
      body="DejaView hasn't seen this failure pattern before. Once this incident is resolved, its resolution becomes a memory the agent can recall next time."
    />
  );
}

export function EmptyTimeline() {
  return (
    <EmptyState
      icon={<WordmarkIcon size={32} />}
      heading="No activity yet."
      body="Events will appear here as the agent works."
    />
  );
}

/** A deep link to an incident id that doesn't exist (never rendered — never mind waiting —
 * on a permanent 404). Deliberately distinct from the degraded-connection banner: the app IS
 * connected, this specific incident just isn't there. */
export function IncidentNotFound() {
  return (
    <EmptyState
      icon={<EchoNoReturnIcon size={40} />}
      heading="Incident not found."
      body={
        <>
          This incident doesn't exist, or hasn't arrived yet.{" "}
          <Link to="/">← Back to board</Link>
        </>
      }
      centered
    />
  );
}
