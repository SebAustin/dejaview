import { describe, expect, test } from "vitest";
import { isActiveState, isValidTransition } from "./state";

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
