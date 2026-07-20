import { render, screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { EmptyBoard, EmptyMemories } from "./EmptyState";

describe("EmptyBoard", () => {
  test("reads as a cold-open state, not a dead end (UX-SPEC §7.1)", () => {
    render(<EmptyBoard />);
    expect(screen.getByText("Waiting for the first incident.")).toBeInTheDocument();
    expect(screen.getByText(/POST \/incidents/)).toBeInTheDocument();
  });
});

describe("EmptyMemories", () => {
  test("reframes zero matches as evidence the system learns (UX-SPEC §6.8)", () => {
    render(<EmptyMemories />);
    expect(screen.getByText("No matching memories — this is new.")).toBeInTheDocument();
    expect(screen.getByText(/hasn't seen this failure pattern before/)).toBeInTheDocument();
  });
});
