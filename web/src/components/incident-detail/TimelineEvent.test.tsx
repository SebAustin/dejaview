import { render } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { IncidentEvent } from "../../lib/api/types";
import { TimelineEvent } from "./TimelineEvent";

function buildEvent(overrides: Partial<IncidentEvent> = {}): IncidentEvent {
  return {
    id: "evt-1",
    incident_id: "inc-1",
    run_id: "run-1",
    step_index: 0,
    seq: 3,
    event_type: "state_change",
    payload: { from: "open", to: "diagnosing" },
    created_at: "2026-08-10T12:04:01.200Z",
    ...overrides,
  };
}

// Defect 7 (solution-verifier): the sequence number surfaces FR-5's monotonic ordering — real
// audit-trail content, not decoration — so it must be in the accessibility tree (no
// `aria-hidden`) and pass AA contrast (verified separately via the `--color-text-tertiary`
// token in timeline.css; --color-text-disabled is reserved for genuinely decorative content).
//
// Defect 6 (solution-verifier, follow-up): the original fix used `aria-label="Event {n}"` on a
// bare `<span>`. ARIA prohibits `aria-label` on the default `role=generic` a plain `<span>`
// receives, so real Chromium silently drops it — the a11y tree read "01", not "Event 1" — even
// though `getByLabelText` below (jsdom + dom-accessibility-api) used to report it as present.
// That gap is exactly why this suite alone isn't sufficient proof; see
// `e2e/board-responsive.spec.ts` for the real-a11y-tree assertion via Playwright. The fix here
// puts the label in an actual (visually-hidden) text node instead of an attribute a generic
// role can't carry, which both jsdom and real browsers expose identically.
describe("TimelineEvent — sequence number accessibility (Defect 7 / Defect 6)", () => {
  test("the sequence number is not hidden from assistive technology", () => {
    render(<TimelineEvent event={buildEvent({ seq: 7 })} />);
    const seq = document.querySelector(".timeline-event__seq");
    expect(seq).not.toHaveAttribute("aria-hidden");
    expect(seq).toHaveTextContent("Event 07");
  });

  test("the visible zero-padded number and the accessible-label prefix are both real text nodes", () => {
    render(<TimelineEvent event={buildEvent({ seq: 12 })} />);
    const seq = document.querySelector(".timeline-event__seq");
    // "Event " lives in a `.visually-hidden` node — visible on screen readers, clipped on
    // screen — so the accessible name is built from real content, not an attribute a
    // `role=generic` span can silently discard (Defect 6).
    const prefix = seq?.querySelector(".visually-hidden");
    expect(prefix).toHaveTextContent("Event");
    expect(seq).toHaveTextContent("Event 12");
    expect(seq).not.toHaveAttribute("aria-label");
  });

  test("the decorative glyph node stays aria-hidden (redundant with visible event content)", () => {
    render(<TimelineEvent event={buildEvent({ seq: 1, event_type: "human_action", payload: { actor: "op" } })} />);
    // A direct DOM query is the only way to assert "this element is hidden from the a11y
    // tree" — there's no accessible-query equivalent for asserting absence-by-design.
    const node = document.querySelector(".timeline-event__node");
    expect(node).toHaveAttribute("aria-hidden", "true");
  });
});
