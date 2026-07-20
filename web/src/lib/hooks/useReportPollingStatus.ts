import { useEffect, useRef } from "react";
import type { ApiError } from "../api/types";
import { useConnectionStatus, useReportConnectionStatus } from "./useConnectionStatus";

/**
 * Bridges a page's {@link usePolling} outcome into the shared {@link ConnectionStatusProvider}
 * that drives the top bar pill and degraded banner (UX-SPEC §2.1/§7.3).
 *
 * Reads `report`/`lastGoodAt` through a ref kept in sync every render (the hooks rules'
 * documented fix for the stale-closure trap) so the status-reporting effect only needs to
 * re-run when the *poll outcome itself* changes — never when the status it produces changes,
 * which would otherwise be a feedback loop.
 */
export function useReportPollingStatus(
  data: unknown,
  error: ApiError | null,
  retry: () => void,
): void {
  const report = useReportConnectionStatus();
  const { lastGoodAt } = useConnectionStatus();

  const latestRef = useRef({ report, lastGoodAt });
  useEffect(() => {
    latestRef.current = { report, lastGoodAt };
  });

  useEffect(() => {
    const current = latestRef.current;
    current.report({
      isLive: error === null,
      lastGoodAt: error === null ? Date.now() : current.lastGoodAt,
      retry,
    });
  }, [data, error, retry]);
}
