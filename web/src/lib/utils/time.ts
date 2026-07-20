const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** Relative label for the UI ("2m ago"); paired with an absolute value in a `title` tooltip
 * per UX-SPEC (never relative-only, so a viewer can always ground the timestamp, §2.3/§3). */
export function relativeTime(isoTimestamp: string, now: number = Date.now()): string {
  const then = new Date(isoTimestamp).getTime();
  const deltaMs = now - then;
  if (Number.isNaN(then)) return "unknown";
  if (deltaMs < 0) return "just now";
  if (deltaMs < MINUTE) return "just now";
  if (deltaMs < HOUR) return `${Math.floor(deltaMs / MINUTE)}m ago`;
  if (deltaMs < DAY) return `${Math.floor(deltaMs / HOUR)}h ago`;
  return `${Math.floor(deltaMs / DAY)}d ago`;
}

export function absoluteTime(isoTimestamp: string): string {
  const date = new Date(isoTimestamp);
  if (Number.isNaN(date.getTime())) return "unknown time";
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** Clock-face timestamp with millisecond precision for the reasoning timeline (UX-SPEC §2.3
 * shows `12:04:01.2`-style stamps). */
export function clockTime(isoTimestamp: string): string {
  const date = new Date(isoTimestamp);
  if (Number.isNaN(date.getTime())) return "--:--:--.-";
  const hh = String(date.getHours()).padStart(2, "0");
  const mm = String(date.getMinutes()).padStart(2, "0");
  const ss = String(date.getSeconds()).padStart(2, "0");
  const tenths = Math.floor(date.getMilliseconds() / 100);
  return `${hh}:${mm}:${ss}.${tenths}`;
}

/** "resolved 14 days ago · Jul 6, 2026" composite used by MemoryMatchCard (UX-SPEC §3). */
export function relativeAndAbsolute(isoTimestamp: string, now: number = Date.now()): string {
  return `${relativeTime(isoTimestamp, now)} · ${absoluteTime(isoTimestamp)}`;
}
