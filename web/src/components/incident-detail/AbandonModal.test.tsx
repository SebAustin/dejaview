import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test, vi } from "vitest";
import { ApiError } from "../../lib/api/types";
import { AbandonModal } from "./AbandonModal";

describe("AbandonModal", () => {
  test("confirming with a reason calls onConfirm with the trimmed text", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(<AbandonModal onClose={() => {}} onConfirm={onConfirm} />);

    await user.type(
      screen.getByLabelText(/reason/i),
      "  Agent run wedged, nobody following up.  ",
    );
    await user.click(screen.getByRole("button", { name: "Abandon Incident" }));

    await waitFor(() =>
      expect(onConfirm).toHaveBeenCalledWith("Agent run wedged, nobody following up."),
    );
  });

  test("confirming with no reason calls onConfirm with undefined (reason is optional)", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(<AbandonModal onClose={() => {}} onConfirm={onConfirm} />);

    await user.click(screen.getByRole("button", { name: "Abandon Incident" }));

    await waitFor(() => expect(onConfirm).toHaveBeenCalledWith(undefined));
  });

  test("Cancel closes without calling onConfirm", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    const onClose = vi.fn();
    render(<AbandonModal onClose={onClose} onConfirm={onConfirm} />);

    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(onConfirm).not.toHaveBeenCalled();
  });

  test("a 409 ApiError's server message is surfaced verbatim, not a generic failure", async () => {
    const user = userEvent.setup();
    const serverMessage =
      "incident is currently 'resolved'; it cannot be transitioned to 'stale' from there";
    const onConfirm = vi.fn().mockRejectedValue(new ApiError(serverMessage, 409, false));
    render(<AbandonModal onClose={() => {}} onConfirm={onConfirm} />);

    await user.click(screen.getByRole("button", { name: "Abandon Incident" }));

    expect(await screen.findByText(serverMessage)).toBeInTheDocument();
    expect(screen.queryByText("That didn't go through. Try again.")).not.toBeInTheDocument();
  });

  test("a non-ApiError failure falls back to a generic message", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn().mockRejectedValue(new Error("network exploded"));
    render(<AbandonModal onClose={() => {}} onConfirm={onConfirm} />);

    await user.click(screen.getByRole("button", { name: "Abandon Incident" }));

    expect(await screen.findByText("That didn't go through. Try again.")).toBeInTheDocument();
  });

  test("Escape closes the modal", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<AbandonModal onClose={onClose} onConfirm={vi.fn()} />);

    await user.keyboard("{Escape}");

    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
