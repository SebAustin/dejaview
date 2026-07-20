import { describe, expect, test } from "vitest";
import { severityLevel, severityWeight, SEVERITY_LABEL } from "./severity";

describe("severityLevel", () => {
  test("converts sev1..sev4 to their numeric level", () => {
    expect(severityLevel("sev1")).toBe(1);
    expect(severityLevel("sev4")).toBe(4);
  });
});

describe("severityWeight", () => {
  test("sorts sev1 as the most severe (lowest weight)", () => {
    expect(severityWeight("sev1")).toBeLessThan(severityWeight("sev4"));
  });
});

describe("SEVERITY_LABEL", () => {
  test("renders the uppercase SEVn label", () => {
    expect(SEVERITY_LABEL.sev1).toBe("SEV1");
  });
});
