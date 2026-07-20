import { useReducedMotion } from "../../lib/hooks/useReducedMotion";
import { useCountUp } from "../../lib/hooks/useCountUp";
import { MATCH_STRENGTH_LABEL, matchStrength, toPercent } from "../../lib/utils/format";
import "./confidence-meter.css";

export interface ConfidenceMeterProps {
  /** Similarity/confidence in [0, 1]. */
  score: number;
  size?: "sm" | "md" | "lg";
  /** Animate a count-up from 0 to the final value (top MemoryMatchCard only). */
  animate?: boolean;
  animateDelayMs?: number;
}

/** Horizontal bar (never radial — ambiguous at a glance in a fast video cut, UX-SPEC §6.6).
 * Weak matches are always shown, never suppressed, only visually de-emphasized. */
export function ConfidenceMeter({
  score,
  size = "md",
  animate = false,
  animateDelayMs = 0,
}: ConfidenceMeterProps) {
  const reducedMotion = useReducedMotion();
  const target = toPercent(score);
  const displayed = useCountUp({
    target,
    disabled: !animate || reducedMotion,
    delayMs: animateDelayMs,
  });
  const strength = matchStrength(score);

  return (
    <div
      className={`confidence-meter confidence-meter--${size} confidence-meter--${strength}`}
    >
      <div className="confidence-meter__row">
        <span
          className="confidence-meter__value"
          aria-label={`${target}% — ${MATCH_STRENGTH_LABEL[strength]}`}
        >
          {displayed}%
        </span>
        <span className="confidence-meter__label">{MATCH_STRENGTH_LABEL[strength]}</span>
      </div>
      <div
        className="confidence-meter__track"
        role="progressbar"
        aria-valuenow={target}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label="Similarity score"
      >
        <div className="confidence-meter__fill" style={{ width: `${target}%` }} />
      </div>
    </div>
  );
}
