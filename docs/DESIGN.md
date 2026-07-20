# DejaView — Design summary

Full specification: [`docs/UX-SPEC.md`](./UX-SPEC.md).

## Direction

Dark "mission control" aesthetic, justified for an SRE ops tool watched in a demo video
(domain convention, video legibility of accent colors, narrative fit with "3am on-call").
Three non-overlapping color-hue families carry all meaning: **severity** (red→orange→yellow→
slate, "how bad"), **state** (slate→cyan→indigo→green, "where in the lifecycle"), **memory**
(violet, "recalled from the past" — used nowhere else). Typography pairs **Space Grotesk**
(UI/headings) with **JetBrains Mono** (all data: timestamps, IDs, similarity scores, tool-call
payloads) — two Google Fonts families, no more.

## Views (two only, per FR-8/FR-9)

1. **Incident Board** (`/`) — a semantic `<table>` styled with card-like row framing (not a
   generic div card grid), grouped Active (always expanded) / Recently closed (collapsed),
   severity + state badges, one-shot highlight on new arrivals.
2. **Incident Detail** (`/incidents/:id`) — header with a 4-node state-machine stepper,
   2-pane layout (reasoning timeline + diagnosis main, sticky Recalled Memories rail),
   sticky action bar (Acknowledge / Apply Suggested Fix / Resolve with Notes).

## The demo-video moment

Fully choreographed in UX-SPEC §3: skeleton → staggered card entrance (`ease-spring`,
transform/opacity only) → similarity percentage counts up via `requestAnimationFrame` in a
fixed-width container (zero CLS) → best-match card gets the system's one deliberate gradient
border + glow → real, wall-clock-measured "recalled from memory in Nms" latency chip. Full
`prefers-reduced-motion` fallback specified.

## Tokens

Concrete hex values, spacing (4px base), type scale (12–44px), radius, elevation, and motion
tokens are defined as CSS custom properties in UX-SPEC §4, ready to drop into
`web/src/styles/tokens.css`.

## Accessibility highlights

- Contrast ratios computed (not eyeballed) for the highest-traffic text/background pairs —
  worst case 5.3:1, most pairs 10–18:1 (UX-SPEC §5.1). Flag: not exhaustive, run axe-core
  before demo-lock.
- Color is never the sole signal (severity/state always paired with text + distinct glyph).
- `aria-live="polite"` coalesced summaries for board/timeline polling; `aria-live="assertive"`
  reserved for the degraded-connection banner only.
- 44px minimum touch targets, full keyboard operability, visible focus rings, motion gated by
  `prefers-reduced-motion`.

## Notably designed non-happy-path states

- **First run** — empty board with instructions, not a dead screen.
- **First encounter** — zero memory matches reframed as narrative evidence the system learns
  ("DejaView hasn't seen this failure pattern before...").
- **Degraded** — API-unreachable banner, stale data kept visible (opacity wash, frozen
  timestamps), never swapped for a blank/broken state.

## Open risks (tracked in UX-SPEC §9)

Polling cadence vs. cost, right-rail collapse breakpoint usability, timeline volume at scale,
gradient-border implementation technique, and the need for a full automated contrast audit
once built.
