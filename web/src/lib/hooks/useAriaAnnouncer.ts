import { useCallback, useState } from "react";

/**
 * Holds a single coalesced announcement string for an `aria-live` region. Callers should batch
 * per-poll-cycle summaries ("2 new incidents") rather than announcing every field of every row
 * on every poll (UX-SPEC §5.4).
 */
export function useAriaAnnouncer(): [string, (message: string) => void] {
  const [message, setMessage] = useState("");
  const announce = useCallback((next: string) => {
    // Re-announce the same string reliably by briefly clearing it first — otherwise a repeat
    // message (e.g. two consecutive "1 new incident" cycles) is silently ignored by some
    // screen readers because the live region's text content didn't change.
    setMessage("");
    requestAnimationFrame(() => setMessage(next));
  }, []);
  return [message, announce];
}
