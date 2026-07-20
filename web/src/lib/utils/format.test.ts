import { describe, expect, test } from "vitest";
import { matchStrength, shortId, toPercent } from "./format";

describe("toPercent", () => {
  test("rounds a 0..1 score to a whole percent", () => {
    expect(toPercent(0.923)).toBe(92);
    expect(toPercent(0.665)).toBe(67);
  });
});

describe("matchStrength", () => {
  test("bands scores per UX-SPEC §6.6 thresholds", () => {
    expect(matchStrength(0.92)).toBe("strong");
    expect(matchStrength(0.85)).toBe("strong");
    expect(matchStrength(0.67)).toBe("possible");
    expect(matchStrength(0.65)).toBe("possible");
    expect(matchStrength(0.4)).toBe("weak");
  });
});

describe("shortId", () => {
  test("formats a compact mono incident id with a trailing ellipsis when truncated", () => {
    expect(shortId("8f2a1c34-aaaa-bbbb-cccc-000000000000")).toBe("inc_8f2a1c…");
  });

  test("does not append an ellipsis when the id is already short enough (no truncation occurred)", () => {
    expect(shortId("abc123")).toBe("inc_abc123");
    expect(shortId("ab-12")).toBe("inc_ab12");
  });
});
