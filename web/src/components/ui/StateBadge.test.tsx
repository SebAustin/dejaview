import { render, screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { StateBadge } from "./StateBadge";

describe("StateBadge", () => {
  test("renders the glyph and text label together, never color alone (UX-SPEC §5.2)", () => {
    render(<StateBadge state="resolved" />);
    expect(screen.getByText("resolved")).toBeInTheDocument();
    expect(screen.getByText("●")).toBeInTheDocument();
  });

  test("shows the thinking-dots pattern only while diagnosing", () => {
    const { container, rerender } = render(<StateBadge state="diagnosing" />);
    expect(container.querySelector(".thinking-dots")).not.toBeNull();

    rerender(<StateBadge state="open" />);
    expect(container.querySelector(".thinking-dots")).toBeNull();
  });
});
