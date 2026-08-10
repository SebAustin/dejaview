import { describe, expect, test } from "vitest";
import { ACKNOWLEDGEABLE_STATES, canTransitionTo, isActiveState, isValidTransition } from "./state";

describe("isValidTransition", () => {
  test("allows open -> diagnosing", () => {
    expect(isValidTransition("open", "diagnosing")).toBe(true);
  });

  test("rejects the invalid open -> resolved jump (FR-4)", () => {
    expect(isValidTransition("open", "resolved")).toBe(false);
  });

  test("treats a same-state transition as an idempotent no-op", () => {
    expect(isValidTransition("diagnosing", "diagnosing")).toBe(true);
  });

  test("rejects any transition out of a terminal state", () => {
    expect(isValidTransition("resolved", "open")).toBe(false);
    expect(isValidTransition("failed", "diagnosing")).toBe(false);
  });

  test("allows diagnosing -> mitigated via human-applied fix", () => {
    expect(isValidTransition("diagnosing", "mitigated")).toBe(true);
  });

  test("allows diagnosing -> awaiting_human — the agent's normal hand-off to a human", () => {
    expect(isValidTransition("diagnosing", "awaiting_human")).toBe(true);
  });

  // Regression coverage for the HIGH defect (see ActionBar.test.tsx): this map must mirror
  // `memory/state_transitions.py::ALLOWED_TRANSITIONS` exactly, not a hand-drifted copy of it.
  test("rejects diagnosing -> resolved — the backend requires the awaiting_human hand-off first", () => {
    expect(isValidTransition("diagnosing", "resolved")).toBe(false);
  });

  test("allows awaiting_human -> mitigated and awaiting_human -> resolved — the state every real agent run finalizes at", () => {
    expect(isValidTransition("awaiting_human", "mitigated")).toBe(true);
    expect(isValidTransition("awaiting_human", "resolved")).toBe(true);
  });

  test("allows mitigated -> failed, not just -> resolved/-> stale", () => {
    expect(isValidTransition("mitigated", "failed")).toBe(true);
  });

  test("rejects any transition into a state that isn't reachable per the backend's map", () => {
    expect(isValidTransition("open", "mitigated")).toBe(false);
    expect(isValidTransition("open", "awaiting_human")).toBe(false);
  });
});

describe("canTransitionTo", () => {
  test("agrees with isValidTransition for a genuine state change", () => {
    expect(canTransitionTo("diagnosing", "mitigated")).toBe(true);
    expect(canTransitionTo("open", "resolved")).toBe(false);
  });

  // This is the exact bug class introduced (and caught by this test suite) while fixing the
  // HIGH ActionBar defect: `isValidTransition`'s self-transition no-op made a naive refactor
  // re-enable a one-shot button once its target state was already reached — e.g. "Abandon"
  // re-enabled while already `stale`, "Apply Suggested Fix" while already `mitigated`,
  // "Resolve with Notes" while already `resolved`.
  test("rejects every self-transition, unlike isValidTransition", () => {
    expect(isValidTransition("stale", "stale")).toBe(true);
    expect(canTransitionTo("stale", "stale")).toBe(false);

    expect(isValidTransition("mitigated", "mitigated")).toBe(true);
    expect(canTransitionTo("mitigated", "mitigated")).toBe(false);

    expect(isValidTransition("resolved", "resolved")).toBe(true);
    expect(canTransitionTo("resolved", "resolved")).toBe(false);
  });
});

describe("ACKNOWLEDGEABLE_STATES", () => {
  test("is exactly the pre-handoff states (open, diagnosing)", () => {
    expect(ACKNOWLEDGEABLE_STATES).toEqual(["open", "diagnosing"]);
  });
});

describe("isActiveState", () => {
  test("open/diagnosing/mitigated/awaiting_human are active", () => {
    expect(isActiveState("open")).toBe(true);
    expect(isActiveState("diagnosing")).toBe(true);
    expect(isActiveState("mitigated")).toBe(true);
    expect(isActiveState("awaiting_human")).toBe(true);
  });

  test("resolved/failed/stale are not active", () => {
    expect(isActiveState("resolved")).toBe(false);
    expect(isActiveState("failed")).toBe(false);
    expect(isActiveState("stale")).toBe(false);
  });
});
