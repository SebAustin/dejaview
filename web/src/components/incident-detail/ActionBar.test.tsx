import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ComponentProps } from "react";
import { describe, expect, test, vi } from "vitest";
import type { IncidentState } from "../../lib/api/types";
import { ActionBar } from "./ActionBar";

const NON_TERMINAL_STATES: IncidentState[] = ["open", "diagnosing", "awaiting_human", "mitigated"];
const TERMINAL_STATES: IncidentState[] = ["resolved", "failed", "stale"];
const ALL_STATES: IncidentState[] = [...NON_TERMINAL_STATES, ...TERMINAL_STATES];

function renderActionBar(state: IncidentState, overrides: Partial<ComponentProps<typeof ActionBar>> = {}) {
  return render(
    <ActionBar
      state={state}
      hasRemediation={false}
      isSubmitting={false}
      onAcknowledge={() => {}}
      onApplyFix={() => {}}
      onOpenResolveModal={() => {}}
      onOpenAbandonModal={() => {}}
      {...overrides}
    />,
  );
}

describe("ActionBar — Abandon action (H5 robustness review)", () => {
  test.each(NON_TERMINAL_STATES)("Abandon is enabled while the incident is %s (non-terminal)", (state) => {
    renderActionBar(state);
    expect(screen.getByRole("button", { name: "Abandon" })).toBeEnabled();
  });

  test.each(TERMINAL_STATES)("Abandon is disabled once the incident is %s (terminal)", (state) => {
    renderActionBar(state);
    const button = screen.getByRole("button", { name: "Abandon" });
    expect(button).toBeDisabled();
    // UX-SPEC §6.9: disabled, never hidden, and explains why via `title`.
    expect(button).toHaveAttribute("title", "This incident already reached a terminal state.");
  });

  test("Abandon stays visible (not hidden) even when disabled", () => {
    renderActionBar("resolved");
    expect(screen.getByRole("button", { name: "Abandon" })).toBeInTheDocument();
  });

  test("clicking Abandon opens the confirmation modal via onOpenAbandonModal", async () => {
    const user = userEvent.setup();
    const onOpenAbandonModal = vi.fn();
    renderActionBar("open", { onOpenAbandonModal });

    await user.click(screen.getByRole("button", { name: "Abandon" }));

    expect(onOpenAbandonModal).toHaveBeenCalledTimes(1);
  });

  test("Abandon is disabled while a submission is already in flight, even in a non-terminal state", () => {
    renderActionBar("diagnosing", { isSubmitting: true });
    expect(screen.getByRole("button", { name: "Abandon" })).toBeDisabled();
  });
});

// Regression coverage for the HIGH defect: every real agent run finalizes at
// `awaiting_human` (make demo-local / make baseline, per ACCEPTANCE.md), so that state MUST
// be exercised for every button, not just Abandon. Enablement is asserted against
// `memory/state_transitions.py::ALLOWED_TRANSITIONS` (mirrored in
// `web/src/lib/utils/state.ts::isValidTransition`), not a hand-picked guess.
describe("ActionBar — Apply Suggested Fix action", () => {
  const ENABLED_STATES: IncidentState[] = ["diagnosing", "awaiting_human"];
  const DISABLED_STATES: IncidentState[] = ALL_STATES.filter((s) => !ENABLED_STATES.includes(s));

  test.each(ENABLED_STATES)(
    "is enabled while %s with a remediation already proposed (matches api/actions.py::handle_apply_fix)",
    (state) => {
      renderActionBar(state, { hasRemediation: true });
      expect(screen.getByRole("button", { name: "Apply Suggested Fix" })).toBeEnabled();
    },
  );

  test.each(DISABLED_STATES)(
    "is disabled while %s even with a remediation already proposed",
    (state) => {
      renderActionBar(state, { hasRemediation: true });
      expect(screen.getByRole("button", { name: "Apply Suggested Fix" })).toBeDisabled();
    },
  );

  test("is enabled in awaiting_human — the state every real agent run finalizes at", () => {
    renderActionBar("awaiting_human", { hasRemediation: true });
    expect(screen.getByRole("button", { name: "Apply Suggested Fix" })).toBeEnabled();
  });

  test("is disabled while diagnosing with no remediation proposed yet", () => {
    renderActionBar("diagnosing", { hasRemediation: false });
    const button = screen.getByRole("button", { name: "Apply Suggested Fix" });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute(
      "title",
      "Available once the agent has produced a diagnosis with a suggested remediation.",
    );
  });

  test("disabled tooltip cites the real reason (illegal state), not a false 'no diagnosis' claim, once a remediation exists", () => {
    // A diagnosis (with remediation) is already rendered above this button in this state — the
    // old tooltip text ("Available once the agent has produced a diagnosis.") was factually
    // wrong here, which is exactly the bug this test guards against.
    renderActionBar("open", { hasRemediation: true });
    const button = screen.getByRole("button", { name: "Apply Suggested Fix" });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("title", "This incident's current state doesn't allow applying a fix.");
  });

  test("clicking Apply Suggested Fix while enabled calls onApplyFix", async () => {
    const user = userEvent.setup();
    const onApplyFix = vi.fn();
    renderActionBar("awaiting_human", { hasRemediation: true, onApplyFix });

    await user.click(screen.getByRole("button", { name: "Apply Suggested Fix" }));

    expect(onApplyFix).toHaveBeenCalledTimes(1);
  });

  test("is disabled while a submission is already in flight, even when otherwise legal", () => {
    renderActionBar("awaiting_human", { hasRemediation: true, isSubmitting: true });
    expect(screen.getByRole("button", { name: "Apply Suggested Fix" })).toBeDisabled();
  });
});

describe("ActionBar — Resolve with Notes action", () => {
  // NOT `diagnosing` — the backend requires the agent to hand off to `awaiting_human` before a
  // direct resolve is legal (memory/state_transitions.py::ALLOWED_TRANSITIONS has no
  // `diagnosing -> resolved` entry); `mitigated -> resolved` is the other legal path.
  const ENABLED_STATES: IncidentState[] = ["awaiting_human", "mitigated"];
  const DISABLED_STATES: IncidentState[] = ALL_STATES.filter((s) => !ENABLED_STATES.includes(s));

  test.each(ENABLED_STATES)("is enabled while %s", (state) => {
    renderActionBar(state);
    expect(screen.getByRole("button", { name: "Resolve with Notes →" })).toBeEnabled();
  });

  test.each(DISABLED_STATES)("is disabled while %s", (state) => {
    renderActionBar(state);
    const button = screen.getByRole("button", { name: "Resolve with Notes →" });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute(
      "title",
      "Available once the agent's diagnosis is awaiting review, or a fix has been applied.",
    );
  });

  test("is enabled in awaiting_human — the state every real agent run finalizes at", () => {
    renderActionBar("awaiting_human");
    expect(screen.getByRole("button", { name: "Resolve with Notes →" })).toBeEnabled();
  });

  test("is disabled while diagnosing (direct diagnosing -> resolved is not a legal backend transition)", () => {
    renderActionBar("diagnosing");
    expect(screen.getByRole("button", { name: "Resolve with Notes →" })).toBeDisabled();
  });

  test("clicking Resolve with Notes while enabled opens the modal via onOpenResolveModal", async () => {
    const user = userEvent.setup();
    const onOpenResolveModal = vi.fn();
    renderActionBar("mitigated", { onOpenResolveModal });

    await user.click(screen.getByRole("button", { name: "Resolve with Notes →" }));

    expect(onOpenResolveModal).toHaveBeenCalledTimes(1);
  });

  test("is disabled while a submission is already in flight, even when otherwise legal", () => {
    renderActionBar("mitigated", { isSubmitting: true });
    expect(screen.getByRole("button", { name: "Resolve with Notes →" })).toBeDisabled();
  });
});

describe("ActionBar — Acknowledge action", () => {
  // Ack isn't a state transition (api/actions.py::handle_acknowledge_incident never checks or
  // changes state) — this is a deliberate pre-handoff product scope decision, not a
  // state-machine constraint, so it isn't derived from `isValidTransition`.
  const ENABLED_STATES: IncidentState[] = ["open", "diagnosing"];
  const DISABLED_STATES: IncidentState[] = ALL_STATES.filter((s) => !ENABLED_STATES.includes(s));

  test.each(ENABLED_STATES)("is enabled while %s", (state) => {
    renderActionBar(state);
    expect(screen.getByRole("button", { name: "Acknowledge" })).toBeEnabled();
  });

  test.each(DISABLED_STATES)("is disabled while %s", (state) => {
    renderActionBar(state);
    expect(screen.getByRole("button", { name: "Acknowledge" })).toBeDisabled();
  });

  test("clicking Acknowledge while enabled calls onAcknowledge", async () => {
    const user = userEvent.setup();
    const onAcknowledge = vi.fn();
    renderActionBar("open", { onAcknowledge });

    await user.click(screen.getByRole("button", { name: "Acknowledge" }));

    expect(onAcknowledge).toHaveBeenCalledTimes(1);
  });
});
