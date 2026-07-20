import { useEffect, useRef, useState } from "react";

const EASE_OUT_EXPO = (t: number): number => (t === 1 ? 1 : 1 - Math.pow(2, -10 * t));

export interface UseCountUpOptions {
  /** Target integer value (e.g. a similarity percentage). */
  target: number;
  /** Total animation duration in ms — defaults to `--duration-deliberate` (700ms). */
  durationMs?: number;
  /** Skip the animation and jump straight to `target` (reduced motion, §5.4/§5.6). */
  disabled?: boolean;
  /** Delay before starting, matching the choreography's per-card stagger (§3). */
  delayMs?: number;
}

/**
 * Drives the Recalled Memories similarity count-up (UX-SPEC §3) via `requestAnimationFrame`
 * text updates only — no layout-affecting property changes, so the caller must reserve a
 * fixed-width container itself. Per §5.4, the *accessible* value should be read from `target`
 * directly (e.g. in `aria-label`), not from this hook's animated `value` — screen readers must
 * not be forced to hear every intermediate number.
 */
export function useCountUp({
  target,
  durationMs = 700,
  disabled = false,
  delayMs = 0,
}: UseCountUpOptions): number {
  const [value, setValue] = useState(disabled ? target : 0);
  const frameRef = useRef<number | null>(null);
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (disabled) {
      setValue(target);
      return;
    }

    setValue(0);
    let start: number | null = null;

    const tick = (timestamp: number) => {
      if (start === null) start = timestamp;
      const elapsed = timestamp - start;
      const progress = Math.min(elapsed / durationMs, 1);
      setValue(Math.round(EASE_OUT_EXPO(progress) * target));
      if (progress < 1) {
        frameRef.current = requestAnimationFrame(tick);
      }
    };

    timeoutRef.current = setTimeout(() => {
      frameRef.current = requestAnimationFrame(tick);
    }, delayMs);

    return () => {
      if (timeoutRef.current) clearTimeout(timeoutRef.current);
      if (frameRef.current) cancelAnimationFrame(frameRef.current);
    };
  }, [target, durationMs, disabled, delayMs]);

  return value;
}
