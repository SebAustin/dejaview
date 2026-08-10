import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, test } from "vitest";
import type { MemoryMatch } from "../../lib/api/types";
import { MemoryMatchCard } from "./MemoryMatchCard";

const SYMPTOM_TEXT =
  "Database connection pool exhausted on checkout-api: max_connections limit of 100 reached, " +
  "requests timing out.";
const FIX_TEXT =
  "Raised max_connections from 100 to 400 and added a circuit breaker on the checkout-api pool.";

function buildMatch(overrides: Partial<MemoryMatch> = {}): MemoryMatch {
  return {
    id: "mem-1",
    kind: "episodic",
    source_incident_id: "incident-a",
    content: SYMPTOM_TEXT,
    metadata: { service: "checkout-api", severity: "sev1" },
    similarity: 0.97,
    created_at: new Date().toISOString(),
    resolution: { memory_id: "mem-2", text: FIX_TEXT },
    ...overrides,
  };
}

function renderCard(match: MemoryMatch) {
  return render(
    <MemoryRouter>
      <MemoryMatchCard match={match} isTopMatch={false} index={0} />
    </MemoryRouter>,
  );
}

describe("MemoryMatchCard — resolution callout (live defect regression)", () => {
  test("renders the 'What fixed it last time' callout when a real resolution is present", () => {
    renderCard(buildMatch());

    expect(screen.getByText("✓ What fixed it last time")).toBeInTheDocument();
    expect(screen.getByText(FIX_TEXT)).toBeInTheDocument();
  });

  test("the callout text differs from the card's own summary/content text", () => {
    const match = buildMatch();
    renderCard(match);

    const callout = screen.getByText(FIX_TEXT);
    expect(callout.textContent).not.toBe(match.content);
    // The exact live-observed bug: the episodic card's callout must never show the symptom.
    expect(callout.textContent).not.toContain("max_connections limit of 100 reached");
  });

  test("does NOT render the fix callout when resolution is null — never falls back to content", () => {
    renderCard(buildMatch({ resolution: null }));

    expect(screen.queryByText("✓ What fixed it last time")).not.toBeInTheDocument();
    // The symptom content must not appear inside a "what fixed it" style callout either.
    expect(screen.queryByText(FIX_TEXT)).not.toBeInTheDocument();
  });

  test("shows an explicit 'no recorded fix' state instead of silently omitting the callout", () => {
    renderCard(buildMatch({ resolution: null }));

    expect(screen.getByText("No recorded fix on file")).toBeInTheDocument();
  });

  test("still renders the card's own similarity and content regardless of resolution", () => {
    const match = buildMatch({ resolution: null });
    renderCard(match);

    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "97");
  });
});
