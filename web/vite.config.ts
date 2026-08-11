/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import { configDefaults } from "vitest/config";
import react from "@vitejs/plugin-react";

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    css: true,
    // Playwright owns `e2e/**` (real-browser specs, see playwright.config.ts) — Vitest's
    // default `*.spec.ts` glob would otherwise also try to run them under jsdom and fail on
    // the `@playwright/test` import.
    exclude: [...configDefaults.exclude, "e2e/**"],
  },
});
