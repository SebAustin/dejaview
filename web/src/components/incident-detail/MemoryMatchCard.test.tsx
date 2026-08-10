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

// Residual UI oddity (solution-verifier): a procedural memory that ranks into the raw vector
// top-k on its own merit renders its own fix text as the card's title, and legitimately gets
// `resolution: null` back from the API (it can't cite itself as its own recorded fix). Showing
// the generic "No recorded fix on file" callout underneath a title that already IS the fix is
// self-contradictory — this card shape suppresses that callout instead.
describe("MemoryMatchCard — procedural self-fix card (residual UI oddity)", () => {
  test("does not render the empty-resolution callout for a procedural card with no resolution", () => {
    renderCard(buildMatch({ kind: "procedural", resolution: null, content: FIX_TEXT }));

    expect(screen.queryByText("No recorded fix on file")).not.toBeInTheDocument();
    expect(screen.queryByText("✓ What fixed it last time")).not.toBeInTheDocument();
  });

  test("still renders the procedural card's own title/content and similarity", () => {
    // No `metadata.title`, so the card falls back to `content` for its title — truncated to
    // 80 chars by MemoryMatchCard itself, same as any other card without an explicit title.
    const match = buildMatch({ kind: "procedural", resolution: null, content: FIX_TEXT, metadata: {} });
    renderCard(match);

    expect(screen.getByText(FIX_TEXT.slice(0, 80))).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "97");
  });

  test("an episodic card with no resolution still shows the honest empty state (not suppressed)", () => {
    renderCard(buildMatch({ kind: "episodic", resolution: null }));

    expect(screen.getByText("No recorded fix on file")).toBeInTheDocument();
  });
});
