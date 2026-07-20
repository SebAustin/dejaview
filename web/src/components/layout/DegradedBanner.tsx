import { useEffect, useState } from "react";
import { useConnectionStatus } from "../../lib/hooks/useConnectionStatus";
import "./degraded-banner.css";

const RETRY_INTERVAL_S = 4;

/** UX-SPEC §7.3: full-width, `role="status" aria-live="assertive"` — the one case where
 * interrupting is correct, since it changes what the rest of the UI means (stale data). */
export function DegradedBanner() {
  const { isLive, lastGoodAt, retry } = useConnectionStatus();
  const [secondsLeft, setSecondsLeft] = useState(RETRY_INTERVAL_S);

  useEffect(() => {
    if (isLive) return;
    setSecondsLeft(RETRY_INTERVAL_S);
    const interval = setInterval(() => {
      setSecondsLeft((current) => (current <= 1 ? RETRY_INTERVAL_S : current - 1));
    }, 1_000);
    return () => clearInterval(interval);
  }, [isLive]);

  if (isLive) return null;

  const lastGoodLabel = lastGoodAt
    ? new Date(lastGoodAt).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" })
    : "unknown";

  return (
    <div className="degraded-banner" role="status" aria-live="assertive">
      <span className="degraded-banner__message">
        Live connection lost — showing data from {lastGoodLabel}. Retrying in{" "}
        <span className="degraded-banner__countdown">{secondsLeft}s</span>…
      </span>
      <button
        type="button"
        className="degraded-banner__retry"
        onClick={() => {
          setSecondsLeft(RETRY_INTERVAL_S);
          retry();
        }}
      >
        Retry now
      </button>
    </div>
  );
}
