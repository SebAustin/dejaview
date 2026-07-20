import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";
import "@testing-library/jest-dom/vitest";

// vitest doesn't run with Jest-style global `afterEach`, so @testing-library/react's automatic
// unmount-after-each-test detection never fires — without this, DOM trees from earlier tests in
// the same file stay mounted and pollute later `screen` queries (e.g. duplicate text matches).
afterEach(() => {
  cleanup();
});

// jsdom doesn't implement matchMedia; components using useReducedMotion/useMediaQuery need a
// stub so they don't throw during tests.
if (!window.matchMedia) {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
}
