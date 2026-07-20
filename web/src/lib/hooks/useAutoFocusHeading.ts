import { useEffect, useRef } from "react";

/**
 * Moves focus to the page's `<h1>` on mount (route change), so assistive-tech users get an
 * immediate "where am I" announcement without relying solely on `aria-live` (UX-SPEC §5.3).
 * The heading must be `tabIndex={-1}` so it's programmatically focusable without joining the
 * normal tab order.
 */
export function useAutoFocusHeading<T extends HTMLElement>(): React.RefObject<T | null> {
  const ref = useRef<T | null>(null);

  useEffect(() => {
    ref.current?.focus();
  }, []);

  return ref;
}
