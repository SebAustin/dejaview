/**
 * Original "echo/ping" wordmark glyph: two concentric open arcs with a cyan-to-violet gradient
 * stroke — evokes detection *and* recall (UX-SPEC §2.1). Deliberately not a stock radar icon.
 */
export function WordmarkIcon({ size = 28 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <linearGradient id="dejaview-wordmark-gradient" x1="4" y1="4" x2="28" y2="28">
          <stop offset="0%" stopColor="var(--color-accent-cyan-500)" />
          <stop offset="100%" stopColor="var(--color-memory-500)" />
        </linearGradient>
      </defs>
      <circle cx="16" cy="16" r="3" fill="url(#dejaview-wordmark-gradient)" />
      <path
        d="M9 16a7 7 0 0 1 11.5-5.35"
        stroke="url(#dejaview-wordmark-gradient)"
        strokeWidth="2"
        strokeLinecap="round"
      />
      <path
        d="M23 16a7 7 0 0 1-11.5 5.35"
        stroke="url(#dejaview-wordmark-gradient)"
        strokeWidth="2"
        strokeLinecap="round"
      />
      <path
        d="M4.5 16a11.5 11.5 0 0 1 17-10.1"
        stroke="url(#dejaview-wordmark-gradient)"
        strokeWidth="1.5"
        strokeLinecap="round"
        opacity="0.55"
      />
      <path
        d="M27.5 16a11.5 11.5 0 0 1-17 10.1"
        stroke="url(#dejaview-wordmark-gradient)"
        strokeWidth="1.5"
        strokeLinecap="round"
        opacity="0.55"
      />
    </svg>
  );
}
