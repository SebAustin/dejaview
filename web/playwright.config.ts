import { defineConfig, devices } from "@playwright/test";

/**
 * Real-browser E2E config (web-testing rules §1 "Visual Regression" / §2 "Accessibility").
 *
 * Runs against a production `VITE_MOCK=1` build via `vite preview` — never against `vite dev`
 * — so what's measured matches what solution-verifier drives. Build first:
 *
 *   VITE_MOCK=1 npm run build && npm run test:e2e
 *
 * `webServer` below builds+serves automatically if `dist/` is stale or missing.
 */
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: [["list"]],
  use: {
    baseURL: "http://localhost:4173",
    trace: "on-first-retry",
  },
  webServer: {
    command: "VITE_MOCK=1 npm run build && npm run preview -- --port 4173",
    url: "http://localhost:4173",
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
});
