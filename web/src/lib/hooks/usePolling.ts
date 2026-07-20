import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../api/types";
import { usePageVisibility } from "./usePageVisibility";

const ACTIVE_INTERVAL_MS = 4_000;
const HIDDEN_INTERVAL_MS = 10_000;

export interface PollingState<T> {
  data: T | null;
  error: ApiError | null;
  isLoading: boolean;
  /** Wall-clock time of the last *successful* fetch — the board/detail keep rendering this
   * data (opacity-washed) while degraded, per UX-SPEC §7.3. */
  lastUpdatedAt: number | null;
  refetch: () => void;
}

/**
 * Visibility-aware polling per UX-SPEC §2.1/§9: 4s while the tab is visible, backing off to
 * 10s while hidden, resuming 4s immediately on focus. Uses a self-rescheduling timeout (not
 * `setInterval`) so a slow response never overlaps the next request. On failure, `data` is left
 * untouched (last-known-good) and `error` is set — the degraded banner and opacity wash key off
 * `error` while the board/detail body keeps rendering `data`.
 */
export function usePolling<T>(fetchFn: () => Promise<T>): PollingState<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [lastUpdatedAt, setLastUpdatedAt] = useState<number | null>(null);
  const isVisible = usePageVisibility();

  const fetchFnRef = useRef(fetchFn);
  fetchFnRef.current = fetchFn;
  const isVisibleRef = useRef(isVisible);
  isVisibleRef.current = isVisible;
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const requestIdRef = useRef(0);

  const runFetch = useCallback(async () => {
    const requestId = ++requestIdRef.current;
    let shouldReschedule = true;
    try {
      const result = await fetchFnRef.current();
      if (requestId !== requestIdRef.current) return; // superseded by a newer poll/refetch
      setData(result);
      setError(null);
      setLastUpdatedAt(Date.now());
    } catch (cause) {
      if (requestId !== requestIdRef.current) return;
      const apiError =
        cause instanceof ApiError
          ? cause
          : new ApiError(cause instanceof Error ? cause.message : "Unknown error", null, true);
      setError(apiError);
      // A non-retryable error (e.g. 404 "incident not found") won't resolve by polling again —
      // stop the loop rather than hammering a dead id every few seconds. `refetch()` (the
      // degraded banner's "Retry now") can still trigger one more attempt on demand.
      shouldReschedule = apiError.retryable;
    } finally {
      if (requestId === requestIdRef.current) setIsLoading(false);
    }

    if (shouldReschedule) {
      timeoutRef.current = setTimeout(
        () => void runFetch(),
        isVisibleRef.current ? ACTIVE_INTERVAL_MS : HIDDEN_INTERVAL_MS,
      );
    }
  }, []);

  const refetch = useCallback(() => {
    if (timeoutRef.current) clearTimeout(timeoutRef.current);
    void runFetch();
  }, [runFetch]);

  useEffect(() => {
    void runFetch();
    return () => {
      requestIdRef.current += 1; // invalidate any in-flight response
      if (timeoutRef.current) clearTimeout(timeoutRef.current);
    };
    // runFetch reads fetchFn/visibility via refs; this effect intentionally re-runs only when
    // the memoized runFetch identity changes (i.e. never, after mount), not on every poll tick.
  }, [runFetch]);

  return { data, error, isLoading, lastUpdatedAt, refetch };
}
