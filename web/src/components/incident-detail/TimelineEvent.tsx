import type { IncidentEvent } from "../../lib/api/types";
import { STATE_LABEL } from "../../lib/utils/state";
import { absoluteTime, clockTime } from "../../lib/utils/time";
import { VARIANT_COLOR_VAR, VARIANT_GLYPH, eventTypeToVariant } from "../../lib/utils/timelineEvent";

export interface TimelineEventProps {
  event: IncidentEvent;
}

function readString(payload: Record<string, unknown>, key: string): string | null {
  const value = payload[key];
  return typeof value === "string" ? value : null;
}

function readNumber(payload: Record<string, unknown>, key: string): number | null {
  const value = payload[key];
  return typeof value === "number" ? value : null;
}

/** UX-SPEC §6.4: sequence number in mono to the left (surfaces FR-5's monotonic ordering —
 * genuinely meaningful, audit-trail-credibility content, not decoration), timestamp
 * right-aligned with an absolute-time tooltip, node colored/glyphed per variant.
 *
 * The sequence number therefore carries real information and must clear AA contrast and stay
 * in the accessibility tree: `--color-text-tertiary` (5.3:1 on canvas, tokens.css) rather than
 * `--color-text-disabled` (2.73:1, reserved for genuinely decorative/disabled content), and no
 * `aria-hidden`. The glyph node, by contrast, is purely redundant with the (also present)
 * event-type content below it, so it stays `aria-hidden`.
 *
 * The seq number's accessible label was previously `aria-label="Event {n}"` on a bare `<span>`
 * — ARIA prohibits `aria-label` on the default `role=generic` a plain `<span>` gets, so Chromium
 * silently drops it (a11y tree read "01", not "Event 1"; solution-verifier Defect 6). Fixed by
 * putting the label in an actual text node instead of an ignored attribute: a visually-hidden
 * "Event " prefix precedes the visible zero-padded number, so the accessible name is built from
 * real content rather than a role that can't carry `aria-label`. */
export function TimelineEvent({ event }: TimelineEventProps) {
  const variant = eventTypeToVariant(event.event_type);
  const isError = event.payload.error === true;
  const color = VARIANT_COLOR_VAR[variant];

  return (
    <div className={`timeline-event${isError ? " timeline-event--error" : ""}`}>
      <span className="timeline-event__node" style={{ color }} aria-hidden="true">
        {VARIANT_GLYPH[variant]}
      </span>
      <span className="timeline-event__seq">
        <span className="visually-hidden">Event </span>
        {String(event.seq).padStart(2, "0")}
      </span>
      <div className="timeline-event__content">
        <TimelineEventBody event={event} variant={variant} />
        {isError && (
          <p className="timeline-event__error-message">
            {readString(event.payload, "error_message") ?? "Tool call failed."}
          </p>
        )}
      </div>
      <time
        className="timeline-event__time"
        dateTime={event.created_at}
        title={absoluteTime(event.created_at)}
      >
        {clockTime(event.created_at)}
      </time>
    </div>
  );
}

function TimelineEventBody({
  event,
  variant,
}: {
  event: IncidentEvent;
  variant: ReturnType<typeof eventTypeToVariant>;
}) {
  const { payload, event_type: eventType } = event;

  if (eventType === "state_change") {
    const from = readString(payload, "from");
    const to = readString(payload, "to");
    return (
      <span className="timeline-event__state-change">
        state:{" "}
        <span data-mono>
          {from ? STATE_LABEL[from as keyof typeof STATE_LABEL] ?? from : "?"} →{" "}
          {to ? STATE_LABEL[to as keyof typeof STATE_LABEL] ?? to : "?"}
        </span>
      </span>
    );
  }

  if (eventType === "ingest") {
    return <span>Incident ingested{readString(payload, "source") ? ` (${readString(payload, "source")})` : ""}</span>;
  }

  if (eventType === "tool_call") {
    const tool = readString(payload, "tool") ?? "tool_call";
    const durationMs = readNumber(payload, "durationMs");
    return (
      <details>
        <summary>
          <span className="timeline-event__tool-name" data-mono>
            {tool}
          </span>
          {durationMs !== null && <span className="timeline-event__duration">{durationMs}ms</span>}
        </summary>
        <pre className="timeline-event__payload">{JSON.stringify(payload, null, 2)}</pre>
      </details>
    );
  }

  if (eventType === "human_action") {
    const actor = readString(payload, "actor") ?? "operator";
    const action = readString(payload, "action") ?? "Took an action";
    return (
      <span className="timeline-event__human">
        <span className="timeline-event__avatar" aria-hidden="true">
          {actor.slice(0, 1).toUpperCase()}
        </span>
        <span>
          {action} <span data-mono>({actor})</span>
        </span>
      </span>
    );
  }

  if (eventType === "diagnosis") {
    const text = readString(payload, "text");
    return <span className={variant === "agent-thought" ? "timeline-event__thought" : undefined}>Proposed diagnosis: {text}</span>;
  }

  if (eventType === "remediation") {
    const text = readString(payload, "text");
    return <span className="timeline-event__thought">Proposed remediation: {text}</span>;
  }

  // agent_message
  const text = readString(payload, "text") ?? "";
  return <span className="timeline-event__thought">“{text}”</span>;
}
