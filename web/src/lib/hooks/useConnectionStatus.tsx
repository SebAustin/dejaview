import { createContext, useCallback, useContext, useMemo, useState } from "react";
import type { ReactNode } from "react";

export interface ConnectionStatus {
  isLive: boolean;
  /** Wall-clock time of the last successful poll, used for the degraded banner's "showing
   * data from {time}" copy (UX-SPEC §7.3). */
  lastGoodAt: number | null;
  retry: () => void;
}

const DEFAULT_STATUS: ConnectionStatus = { isLive: true, lastGoodAt: null, retry: () => {} };

const ConnectionStatusContext = createContext<{
  status: ConnectionStatus;
  report: (status: ConnectionStatus) => void;
}>({
  status: DEFAULT_STATUS,
  report: () => {},
});

/** Wraps the app once; whichever route is active reports its own poll health up (only one
 * route's data is ever "live" at a time, so a single shared status is correct — UX-SPEC §2.1
 * top bar + §7.3 degraded banner). */
export function ConnectionStatusProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<ConnectionStatus>(DEFAULT_STATUS);
  const report = useCallback((next: ConnectionStatus) => setStatus(next), []);
  const value = useMemo(() => ({ status, report }), [status, report]);
  return (
    <ConnectionStatusContext.Provider value={value}>{children}</ConnectionStatusContext.Provider>
  );
}

export function useConnectionStatus(): ConnectionStatus {
  return useContext(ConnectionStatusContext).status;
}

export function useReportConnectionStatus(): (status: ConnectionStatus) => void {
  return useContext(ConnectionStatusContext).report;
}
