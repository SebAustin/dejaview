import { useEffect } from "react";
import { Outlet } from "react-router-dom";
import { usePageVisibility } from "../../lib/hooks/usePageVisibility";
import { DegradedBanner } from "./DegradedBanner";
import { SkipLink } from "./SkipLink";
import { TopBar } from "./TopBar";
import "./app-shell.css";

/** Toggles a single global `body.tab-hidden` class from the Page Visibility API so every
 * looping animation (thinking-dots, skeleton pulse) can pause via CSS without each instance
 * subscribing individually (UX-SPEC §5.6). */
function useGlobalVisibilityClass() {
  const isVisible = usePageVisibility();
  useEffect(() => {
    document.body.classList.toggle("tab-hidden", !isVisible);
  }, [isVisible]);
}

export function AppShell() {
  useGlobalVisibilityClass();
  return (
    <>
      <SkipLink targetId="main-content">Skip to main content</SkipLink>
      <TopBar />
      <DegradedBanner />
      <main id="main-content" className="app-shell__main">
        <Outlet />
      </main>
    </>
  );
}
