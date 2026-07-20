import "./skeleton.css";

export interface SkeletonProps {
  width?: string;
  height?: string;
  className?: string;
}

/** Low-opacity pulsing block, no shimmer sweep (UX-SPEC §3: "no shimmer sweep — see
 * reduced-motion note"). Purely decorative — wrap with an `aria-label`/`aria-busy` region at
 * the call site, not here, since the accessible name depends on context. */
export function Skeleton({ width = "100%", height = "1em", className = "" }: SkeletonProps) {
  return (
    <span
      className={`skeleton-block ${className}`.trim()}
      style={{ width, height, display: "block" }}
      aria-hidden="true"
    />
  );
}
