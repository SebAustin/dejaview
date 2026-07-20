/**
 * "Ping with no echo" glyph for the EmptyMemories state (UX-SPEC §6.8): a single arc fading
 * outward with no return blip — visually pairs with {@link WordmarkIcon} but signals absence
 * rather than detection.
 */
export function EchoNoReturnIcon({ size = 48 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 48 48"
      fill="none"
      aria-hidden="true"
      focusable="false"
    >
      <circle cx="24" cy="24" r="2.5" fill="var(--color-memory-500)" opacity="0.6" />
      <path
        d="M14 24a10 10 0 0 1 16.5-7.6"
        stroke="var(--color-memory-500)"
        strokeWidth="1.5"
        strokeLinecap="round"
        opacity="0.4"
      />
      <path
        d="M8 24a16 16 0 0 1 24-13.9"
        stroke="var(--color-memory-500)"
        strokeWidth="1.5"
        strokeLinecap="round"
        opacity="0.2"
      />
    </svg>
  );
}
