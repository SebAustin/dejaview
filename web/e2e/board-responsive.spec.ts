import { expect, test, type Page } from "@playwright/test";

/**
 * Solution-verifier Defect 1 (board unusable at 375px) and Defect 6 (inert `aria-label` on the
 * timeline sequence number) — real-Chromium regression coverage against a production
 * `VITE_MOCK=1` build (see playwright.config.ts).
 */

const DETAIL_ROUTE = "/incidents/incident-a-checkout-pool";
const BREAKPOINTS = [320, 375, 768, 1024, 1440] as const;

async function measureOverflow(page: Page) {
  return page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
}

test.describe("Defect 1 — board horizontal overflow at the declared breakpoints", () => {
  for (const width of BREAKPOINTS) {
    test(`board (/) has no page-level horizontal overflow at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.goto("/");
      await page.waitForLoadState("networkidle");

      const { scrollWidth, clientWidth } = await measureOverflow(page);

      if (width === 320) {
        // Below the declared --bp-sm (375px) support floor (UX-SPEC §2.0) — not required, but
        // tracked so a regression here is visible rather than silently accepted.
        const belowFloorOverflow = scrollWidth - clientWidth;
        test.info().annotations.push({
          type: "below-floor-measurement",
          description: `320px: scrollWidth=${scrollWidth} clientWidth=${clientWidth} overflow=${belowFloorOverflow}`,
        });
        // Intentional: below-floor measurement must be visible in CI output even though it
        // isn't asserted (320px is below the declared --bp-sm=375px support floor, UX-SPEC
        // §2.0 — "nice to have, not required"). No eslint-disable needed: this is an
        // oxlint-only repo and `no-console` is not among the enabled rules (.oxlintrc.json).
        console.log(`[below-floor, not asserted] 320px: scrollWidth=${scrollWidth} clientWidth=${clientWidth} overflow=${belowFloorOverflow}`);
        return;
      }

      expect(scrollWidth, `scrollWidth (${scrollWidth}) should not exceed clientWidth (${clientWidth}) at ${width}px`).toBeLessThanOrEqual(clientWidth);
    });
  }

  for (const width of BREAKPOINTS) {
    test(`incident detail has no page-level horizontal overflow at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.goto(DETAIL_ROUTE);
      await page.waitForLoadState("networkidle");

      const { scrollWidth, clientWidth } = await measureOverflow(page);

      if (width === 320) {
        const belowFloorOverflow = scrollWidth - clientWidth;
        test.info().annotations.push({
          type: "below-floor-measurement",
          description: `320px: scrollWidth=${scrollWidth} clientWidth=${clientWidth} overflow=${belowFloorOverflow}`,
        });
        // Intentional: below-floor measurement must be visible in CI output even though it
        // isn't asserted (320px is below the declared --bp-sm=375px support floor, UX-SPEC
        // §2.0 — "nice to have, not required"). No eslint-disable needed: this is an
        // oxlint-only repo and `no-console` is not among the enabled rules (.oxlintrc.json).
        console.log(`[below-floor, not asserted] 320px: scrollWidth=${scrollWidth} clientWidth=${clientWidth} overflow=${belowFloorOverflow}`);
        return;
      }

      expect(scrollWidth, `scrollWidth (${scrollWidth}) should not exceed clientWidth (${clientWidth}) at ${width}px`).toBeLessThanOrEqual(clientWidth);
    });
  }
});

test.describe("Defect 1 — board table semantics survive the mobile card reflow", () => {
  test("row/cell/columnheader roles are identical at 375px and 1440px", async ({ page }) => {
    await page.goto("/");
    await page.waitForLoadState("networkidle");

    const table = page.locator("table.incident-table");

    await page.setViewportSize({ width: 375, height: 900 });
    const mobileSnapshot = await table.ariaSnapshot();

    await page.setViewportSize({ width: 1440, height: 900 });
    const desktopSnapshot = await table.ariaSnapshot();

    // The CSS-only reflow to a stacked card layout must not change the underlying table
    // accessibility structure — same roles, same names, at every breakpoint.
    expect(mobileSnapshot).toBe(desktopSnapshot);
    expect(mobileSnapshot).toContain("columnheader \"Severity\"");
    expect(mobileSnapshot).toContain("columnheader \"Reported\"");
  });

  test("no row/cell content is clipped by scrollWidth overflow at 768px (timestamp truncation regression)", async ({ page }) => {
    await page.setViewportSize({ width: 768, height: 900 });
    await page.goto("/");
    await page.waitForLoadState("networkidle");

    const timeCells = page.locator(".incident-row__time");
    const count = await timeCells.count();
    expect(count).toBeGreaterThan(0);

    for (let i = 0; i < count; i++) {
      const text = await timeCells.nth(i).innerText();
      // A truncated/clipped relative time (the reported "6…", "4…", "1…" symptom) never ends in
      // a bare digit or an ellipsis — every real value ends in "ago" (or "now").
      expect(text.trim()).toMatch(/(ago|now)$/);
    }
  });
});

test.describe("Defect 2 — FilterBar multi-select renders exactly `size` full rows, no clipped sliver", () => {
  for (const width of BREAKPOINTS.filter((w) => w !== 320)) {
    test(`filter-severity shows exactly 2 full option rows at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.goto("/");
      await page.waitForLoadState("networkidle");

      const measurement = await page.evaluate(() => {
        const select = document.getElementById("filter-severity") as HTMLSelectElement;
        const options = Array.from(select.querySelectorAll("option"));
        const optionHeight = options[0]?.getBoundingClientRect().height ?? 0;
        const selectRect = select.getBoundingClientRect();
        const borderTop = parseFloat(getComputedStyle(select).borderTopWidth);
        // The bottom edge of the visible (non-scrolled) content box, in viewport coordinates.
        const clipBottom = selectRect.top + borderTop + select.clientHeight;
        const thirdOption = options[2];
        // How much of the row *after* the last visible one still pokes above the clip line —
        // must be 0px. A `line-height` regression on `.filter-bar__select[multiple] option`
        // (Chromium ignores it there — see incident-board.css) desyncs the assumed row height
        // from the real one and reintroduces a sliver here.
        const thirdRowVisiblePx = thirdOption
          ? Math.max(0, Math.min(thirdOption.getBoundingClientRect().bottom, clipBottom) - thirdOption.getBoundingClientRect().top)
          : 0;
        return {
          clientHeight: select.clientHeight,
          optionHeight,
          thirdRowVisiblePx,
        };
      });

      expect(measurement.thirdRowVisiblePx, "no sliver of the row past size=2 should be visible").toBe(0);
      expect(
        measurement.clientHeight,
        `clientHeight (${measurement.clientHeight}) should be exactly 2 full option rows (${measurement.optionHeight}px each)`,
      ).toBe(2 * measurement.optionHeight);
    });
  }
});

test.describe("Defect 6 — timeline event sequence number is exposed to the accessibility tree", () => {
  test("the seq label reads as real text content, not a dropped aria-label", async ({ page }) => {
    await page.goto(DETAIL_ROUTE);
    await page.waitForLoadState("networkidle");

    const firstEvent = page.locator(".timeline-event").first();
    const snapshot = await firstEvent.ariaSnapshot();

    // Before the fix, Chromium's a11y tree read "01 ..." (bare zero-padded number) because
    // `aria-label` on a `role=generic` `<span>` is inert. After the fix, "Event " is a real
    // (visually-hidden) text node ahead of the visible number, so it survives into the tree.
    expect(snapshot).toMatch(/Event 0?1/);
  });

  test("the seq span carries no aria-label attribute (the label is real text now)", async ({ page }) => {
    await page.goto(DETAIL_ROUTE);
    await page.waitForLoadState("networkidle");

    const seq = page.locator(".timeline-event__seq").first();
    await expect(seq).not.toHaveAttribute("aria-label");
    await expect(seq.locator(".visually-hidden")).toHaveText("Event");
  });
});
