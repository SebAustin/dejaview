import "./thinking-dots.css";

/** The shared decorative pulse; `aria-hidden` always, since the surrounding text label carries
 * the actual meaning for assistive tech (UX-SPEC §5.4). */
export function ThinkingDots() {
  return (
    <span aria-hidden="true">
      <span className="thinking-dots">
        <span className="thinking-dots__dot" />
        <span className="thinking-dots__dot" />
        <span className="thinking-dots__dot" />
      </span>
      <span className="thinking-dots__static">···</span>
    </span>
  );
}
