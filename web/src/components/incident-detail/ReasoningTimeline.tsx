import { useEffect, useRef } from "react";
import type { IncidentEvent } from "../../lib/api/types";
import { useAriaAnnouncer } from "../../lib/hooks/useAriaAnnouncer";
import { EmptyTimeline } from "../ui/EmptyState";
import { TimelineEvent } from "./TimelineEvent";
import "./timeline.css";

export interface ReasoningTimelineProps {
  events: IncidentEvent[];
}

/** UX-SPEC §2.3/§6.4/§7.2. New events fade/slide in at the bottom as they poll in. The
 * `aria-live` region is a *supplement*: every event still exists in the visible, focusable DOM
 * list (§5.4) — it never announces per-field spam, only a coalesced "New event: …" per arrival. */
export function ReasoningTimeline({ events }: ReasoningTimelineProps) {
  const [message, announce] = useAriaAnnouncer();
  const previousCountRef = useRef(0);

  useEffect(() => {
    if (events.length > previousCountRef.current && previousCountRef.current > 0) {
      const newest = events[events.length - 1];
      announce(`New event: ${newest.event_type.replace("_", " ")}`);
    }
    previousCountRef.current = events.length;
  }, [events, announce]);

  if (events.length === 0) {
    return <EmptyTimeline />;
  }

  const sorted = [...events].sort((a, b) => a.seq - b.seq);

  return (
    <div>
      <h2 className="diagnosis-card__section-title">Reasoning timeline</h2>
      <div aria-live="polite" className="visually-hidden">
        {message}
      </div>
      <div className="timeline">
        {sorted.map((event) => (
          <TimelineEvent key={event.id} event={event} />
        ))}
      </div>
    </div>
  );
}
