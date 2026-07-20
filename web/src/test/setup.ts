import "@testing-library/jest-dom/vitest";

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
