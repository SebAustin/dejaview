import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ComponentProps } from "react";
import { describe, expect, test, vi } from "vitest";
import type { IncidentState } from "../../lib/api/types";
import { ActionBar } from "./ActionBar";

const NON_TERMINAL_STATES: IncidentState[] = ["open", "diagnosing", "awaiting_human", "mitigated"];
const TERMINAL_STATES: IncidentState[] = ["resolved", "failed", "stale"];

function renderActionBar(state: IncidentState, overrides: Partial<ComponentProps<typeof ActionBar>> = {}) {
  return render(
    <ActionBar
      state={state}
      hasDiagnosis={false}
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
