import { render, screen } from "@testing-library/react";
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
describe("TimelineEvent — sequence number accessibility (Defect 7)", () => {
  test("the sequence number is not hidden from assistive technology", () => {
    render(<TimelineEvent event={buildEvent({ seq: 7 })} />);
    const seq = screen.getByLabelText("Event 7");
    expect(seq).not.toHaveAttribute("aria-hidden");
    expect(seq).toHaveTextContent("07");
  });

  test("the sequence number carries an accessible label distinct from its zero-padded text", () => {
    render(<TimelineEvent event={buildEvent({ seq: 12 })} />);
    expect(screen.getByLabelText("Event 12")).toHaveTextContent("12");
  });

  test("the decorative glyph node stays aria-hidden (redundant with visible event content)", () => {
    render(<TimelineEvent event={buildEvent({ seq: 1, event_type: "human_action", payload: { actor: "op" } })} />);
    // A direct DOM query is the only way to assert "this element is hidden from the a11y
    // tree" — there's no accessible-query equivalent for asserting absence-by-design.
    const node = document.querySelector(".timeline-event__node");
    expect(node).toHaveAttribute("aria-hidden", "true");
  });
});
