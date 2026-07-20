import { useEffect, useState } from "react";

/** Tracks the Page Visibility API so polling and looping animations (thinking-dots) can back
 * off / pause while the tab is hidden (UX-SPEC §5.6, §9). */
export function usePageVisibility(): boolean {
  const [isVisible, setIsVisible] = useState(
    () => typeof document === "undefined" || document.visibilityState === "visible",
  );

  useEffect(() => {
    const handleChange = () => setIsVisible(document.visibilityState === "visible");
    document.addEventListener("visibilitychange", handleChange);
    return () => document.removeEventListener("visibilitychange", handleChange);
  }, []);

  return isVisible;
}
