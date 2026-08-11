# DejaView — UX Specification

Scope: the public demo dashboard (FR-8, FR-9), a static React/Vite app polling a Lambda API.
Primary job: make the agent's **memory** visible and unmistakable to a judge watching a
<3-minute video. Everything in this spec is prioritized against that one goal.

Author: ux-designer · Status: ready for build · Companion docs: `REQUIREMENTS.md`,
`docs/ARCHITECTURE.md` (to be written), `docs/VIDEO_SCRIPT.md` (to be written — this spec's
"demo-video moment" section is its direct input).

---

## 0. Design direction

**"Mission control," done tastefully.** Dark canvas, restrained 3-hue-family palette, dense
monospace data, calm-until-it-matters motion.

### Why dark mode is the right call here (not a default)

1. **Domain convention.** SRE/ops tooling — Datadog, Grafana, PagerDuty, terminal dashboards,
   NOC walls — is dark by strong, earned convention. A light SaaS-y dashboard would read as
   generic and undercut the "mission control" identity the product is claiming.
2. **Video legibility.** Severity chips, state badges, and the violet "memory glow" need to
   survive video compression and playback on a laptop speaker or projector. Saturated accent
   hues on a near-black canvas stay unmistakably intentional; the same hues on white wash out
   and compete with UI chrome.
3. **Narrative fit.** The product's own pitch is "the fix that worked at 3am." A low-glare
   dark canvas is a literal, not just aesthetic, match for that framing.
4. **Contrast discipline.** A small, controlled dark palette is easier to verify against WCAG
   than the common light-dashboard trap of low-contrast gray-on-white. Every text/background
   pair below is computed, not eyeballed (§5).
5. **Hue legibility.** The violet "memory" accent (the product's signature color) desaturates
   and muddies against white; it stays vivid and distinct on near-black.

### Three-hue-family system (the core design idea)

Everything on screen belongs to exactly one of three color families, and that assignment is
never reused for another meaning. A judge should be able to tell, from color alone, whether
they're looking at *urgency* (severity), *progress* (lifecycle state), or *memory* (recall) —
before reading a single label.

| Family | Hue | Means | Never used for |
|---|---|---|---|
| **Severity** | red → orange → yellow → slate | "how bad" | lifecycle state, memory |
| **State** | slate → cyan → indigo → green (red only at `failed`) | "where in the lifecycle" | severity, memory |
| **Memory** | violet | "recalled from the past" | anything live/present-tense |

This is the single biggest anti-template decision in this spec: it's why the Recalled
Memories panel reads as a distinct *zone* of the UI rather than "another card list."

### Typography: a real pairing, not a system-font default

Two Google Fonts families, used for genuinely different jobs:

- **Space Grotesk** (500/600/700) — all UI chrome, headings, labels, prose. Geometric but
  slightly technical/quirky letterforms (note the squared-off terminals) — reads as
  "engineered," not corporate-SaaS.
- **JetBrains Mono** (400/500/600) — **every piece of data**: timestamps, incident IDs,
  similarity percentages, event sequence numbers, service names, log/tool-call payloads,
  resolution notes in the timeline. Monospace does double duty: it aligns tabular data for
  fast scanning, and it visually signals "this is real system output," reinforcing that the
  recalled memories are genuine records, not marketing copy.

No third family. No system-font fallback in visible UI (system fonts are the fallback stack
only, per the `font-family` values below, for FOUT resilience — not a visible design choice).

### Required-qualities self-check (anti-template policy)

| Quality | How this spec delivers it |
|---|---|
| Hierarchy through scale contrast | 8-step type scale, `text-3xl` (44px) reserved solely for the count-up similarity number |
| Intentional rhythm | 4px base spacing scale with deliberately uneven groupings (§4), not uniform padding everywhere |
| Depth/layering | 4-level surface elevation system + glow shadows, not flat cards on flat background |
| Typography with character | Space Grotesk / JetBrains Mono pairing, not a system stack |
| Color used semantically | Three-hue-family system above |
| Designed hover/focus/active states | Full state table per component, §6 |
| Data visualization as system citizen | ConfidenceMeter, state stepper, and timeline spine are first-class components, not chart-library defaults |
| Motion that clarifies | Recall-panel choreography in §3 exists to make memory recall *legible on video*, not decorative |

---

## 1. Information architecture & flows

### 1.1 Site map

```mermaid
flowchart LR
    A["/ — Incident Board"] -->|click incident row| B["/incidents/:id — Incident Detail"]
    B -->|back / logo| A
    B -->|"Resolve with Notes" modal| C["Resolve modal (in-page)"]
    C -->|submit| B
    A -.->|no incidents yet| A0["Empty board (first run)"]
    B -.->|0 memory matches| B0["Empty memories (first encounter)"]
```

Two routes only, as scoped. No auth screen: a single shared demo API key (NFR-10) is baked
into the static build's fetch layer, not entered by the user. If the key is invalid/missing,
the app shows the **degraded banner** (§7.3), not a login form.

### 1.2 Incident lifecycle (drives every state-dependent affordance)

```mermaid
stateDiagram-v2
    [*] --> open
    open --> diagnosing: agent triage starts (FR-2)
    diagnosing --> awaiting_human: agent hands off its diagnosis for a human decision
    diagnosing --> mitigated: human applies proposed fix before hand-off completes
    awaiting_human --> mitigated: human applies proposed fix
    awaiting_human --> resolved: human resolves directly (FR-12 -> FR-6)
    mitigated --> resolved: human resolves with notes (FR-12 -> FR-6)
    open --> failed: agent/system error
    diagnosing --> failed: agent/system error
    awaiting_human --> failed: agent/system error
    mitigated --> failed: agent/system error
    open --> stale: abandoned (H5)
    diagnosing --> stale: abandoned (H5)
    awaiting_human --> stale: abandoned (H5) / no activity
    mitigated --> stale: abandoned (H5) / no activity
    resolved --> [*]
    failed --> [*]
    stale --> [*]
```

Exact 1:1 mirror of `memory/state_transitions.py::ALLOWED_TRANSITIONS` — the backend's ground
truth — and of `web/src/lib/utils/state.ts::canTransitionTo` (built on `isValidTransition`, but
excluding the self-transition no-op — a one-shot button must never re-offer its own action
just because replaying the current state happens to be a legal backend no-op), which every
state-dependent affordance derives its enablement from. **`awaiting_human` is not a rare
edge case: every real
agent run finalizes there** (`make demo-local` / `make baseline`, per `ACCEPTANCE.md`), so it is
the state the dashboard's primary CTAs (Apply Suggested Fix, Resolve with Notes) must actually
work from, not just `diagnosing`/`mitigated`.

This diagram is the direct source for `StateBadge` variants and the detail-header stepper (the
stepper visually folds `awaiting_human` into the `diagnosing` node — see `StateStepper.tsx` —
since it's still "the agent's diagnosis phase" from the happy-path spine's point of view, even
though it's a distinct value in `incidents.state`). Invalid transitions (per FR-4) are never
offered as UI affordances — e.g. there is no button that could attempt `open → resolved`
directly, and — before the fix that motivated this correction — none should attempt
`diagnosing → resolved` directly either, since the backend has no such transition.

### 1.3 Primary flow (the demo script this dashboard must support)

1. Judge opens the CloudFront URL → **Incident Board**, sorted active-first.
2. Presenter fires incident B from the `chaos/` simulator (off-screen, terminal).
3. Within one poll cycle (≤4s), a new row appears at the top of the board with a one-shot
   "just arrived" highlight (§6.1) and `StateBadge: diagnosing` with its thinking pulse.
4. Presenter clicks the row → **Incident Detail**.
5. Header stepper shows `diagnosing` active. Reasoning timeline is already populating.
6. **The hero moment**: Recalled Memories panel resolves from skeleton to populated,
   choreographed per §3, surfacing incident A with a high similarity score and its
   resolution.
7. Diagnosis card shows the agent's proposed remediation, explicitly grounded in the recalled
   memory ("Based on 1 recalled incident ↗"). The agent then hands off: state → `awaiting_human`
   (every real run finalizes here — this is not a stall, it's the agent correctly waiting for a
   human decision), header stepper still reads the `diagnosing` node (§1.2).
8. Presenter clicks **Apply Suggested Fix** (enabled in `awaiting_human` once the remediation is
   present) → state → `mitigated`; then **Resolve with Notes** (enabled in `mitigated`) → modal
   → submit → state → `resolved`, with copy confirming this resolution is now a memory.

### 1.4 Secondary flows

- **First run** (no incidents exist yet): Empty board with instructions to fire the chaos
  simulator — this *is* on-camera-safe, it's the cold-open state, not a dead end (§7.1).
  - **Prerequisite for the memory narrative:** seed data (FR-11) means the *board* can be
    empty on first run while the *memory store* is not — the first live incident should
    still find matches. The literal "first encounter, zero memories" state (§7.4) is reserved
    for demonstrating a genuinely novel incident class, a deliberate secondary beat, not the
    default cold start.
- **Degraded**: API unreachable mid-demo — board freezes on last-known data, banner explains
  and retries (§7.3). This must never look like an empty/broken app.
- **Manual resolution** with a human-written fix rather than the agent's suggested one (FR-12
  edge case): same Resolve modal, reachable once the incident is `awaiting_human` or
  `mitigated` — per FR-4/§1.2 there is no direct `open`/`diagnosing → resolved` transition, so
  this still requires the agent to have reached its hand-off state first, even though the
  human ignores its specific remediation text.

---

## 2. Wireframes & layout specs

### 2.0 Responsive strategy

The dashboard's primary audience is a **judge watching a recorded video at 1440–1920px**, or
the presenter's own laptop while recording. That is the design target. Tablet/mobile get
functional, accessible support — not a bespoke experience — per the breakpoint table below.

| Breakpoint | Width | Role |
|---|---|---|
| `--bp-sm` | 375px | Minimum functional support (single column, no split panes) |
| `--bp-md` | 768px | Tablet — timeline/memories stack, sticky action bar remains |
| `--bp-lg` | 1024px | Board gains fixed-width status column; detail still stacked |
| `--bp-xl` | 1440px | **Primary demo target.** Detail becomes 2-pane (main + sticky rail) |
| `--bp-2xl` | 1920px | Content max-width caps at 1600px, centered, generous margins |

Container: `max-width: 1600px; margin-inline: auto; padding-inline: var(--space-8)` at
`≥xl`, dropping to `--space-6` at `md`–`lg`, `--space-4` below.

#### Verified responsive behavior

Measured in Chromium against a production `VITE_MOCK=1` build (`web/e2e/board-responsive.spec.ts`
asserts this, and a dedicated `e2e` job in `.github/workflows/ci.yml` runs it on every push/PR —
so a regression fails CI rather than passing silently. An earlier revision of this document
claimed the same non-regression guarantee while the suite was wired into **no** gate at all;
it only ran if a human typed `npm run test:e2e`):

| Route | 320px | 375px | 768px | 1024px | 1440px |
|---|---|---|---|---|---|
| `/` (board) | 55px overflow | **clean** | **clean** | clean | clean |
| `/incidents/{id}` | 55px overflow | **clean** | **clean** | clean | clean |

- **Below `--bp-lg` (1024px) the board reflows to one card per incident** — a CSS Grid reflow of
  the *same* `<table>` markup, not a div-grid, so screen-reader row/column semantics are
  preserved (§2.2). Explicit `role="table"/"rowgroup"/"row"/"columnheader"/"cell"` are set
  because browsers derive implicit table roles from the *used* `display` value, which the reflow
  changes. Verified: the ARIA snapshot at 375px is identical to 1440px.
- **Known, deliberately unfixed at 320px** (below the declared floor): the shared `TopBar`'s
  `connection-pill` ("Live · polling every 4s") overflows by ~55px on **both** routes. Recorded
  rather than papered over — an earlier revision of this document claimed a verified 375px floor
  based on measuring only the detail page, while the board had 444px of overflow at that width.
- **Fixed:** the FilterBar `<select multiple>` boxes clipped the option past the last visible
  row. The first fix attempt still left a 2px sliver, because its height formula depended on a
  `line-height` that Chromium ignores on `<option>` inside a native multi-select listbox. The
  select now sets no explicit height at all and relies on the browser's native `size`
  auto-sizing — measured `clientHeight == 2 x optionHeight`, **0px sliver**, at
  375/768/1024/1440/1920px, and asserted in `web/e2e/board-responsive.spec.ts` so it stays
  that way. This note originally described the bug as occurring only "between 375px and
  1024px"; it was width-independent and visible at the 1440px demo target.

### 2.1 App shell (all routes)

```
┌───────────────────────────────────────────────────────────────────────────┐
│  ◎◎ DejaView            [DEMO]              ● Live · polling every 4s     │  ← top bar, 56px
├───────────────────────────────────────────────────────────────────────────┤
│  (degraded banner renders here, full-width, only when disconnected)       │
├───────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│                              <route content>                              │
│                                                                             │
└───────────────────────────────────────────────────────────────────────────┘
```

Top bar: `bg-surface-1`, bottom border `border-subtle`, height 56px, sticky top, `z-index`
above content. Wordmark mark is an original glyph: two concentric open arcs (an "echo/ping"
shape, like a radar return), cyan-to-violet gradient stroke — evoking detection *and* recall.
Never a literal radar/sonar icon lifted from an icon set; described here for the builder to
draw as a simple 2-path SVG.

### 2.2 Incident Board (`/`)

```
┌───────────────────────────────────────────────────────────────────────────┐
│  Incidents                                          [Severity ▾][State ▾] │  section header + filters
│                                                                [Sort: New] │
├───────────────────────────────────────────────────────────────────────────┤
│  ACTIVE (3)                                                                │  group label, text-xs, tracked
│  ┌─────────────────────────────────────────────────────────────────────┐ │
│  │ ● SEV1  checkout-api          [◐ diagnosing ···]      2m ago  ↻ 4s  │ │  row-card 1
│  │ DB connection pool exhausted — 502s spiking on checkout               │ │
│  └─────────────────────────────────────────────────────────────────────┘ │
│  ┌─────────────────────────────────────────────────────────────────────┐ │
│  │ ● SEV3  auth-worker           [○ open]                 14m ago      │ │  row-card 2
│  │ Elevated p99 latency on token refresh                                 │ │
│  └─────────────────────────────────────────────────────────────────────┘ │
│  ┌─────────────────────────────────────────────────────────────────────┐ │
│  │ ● SEV2  billing-svc           [◑ mitigated]            41m ago      │ │  row-card 3
│  │ Memory leak in invoice worker — fix applied, monitoring               │ │
│  └─────────────────────────────────────────────────────────────────────┘ │
├───────────────────────────────────────────────────────────────────────────┤
│  RECENTLY CLOSED (12)                                        [Show ▾]     │  collapsed by default
└───────────────────────────────────────────────────────────────────────────┘
```

- Implemented as a semantic `<table>` (`<thead>`/`<tbody>`, `scope="col"` headers,
  visually-hidden column headers if the visual design omits a literal header row) — **not**
  a `<div>` card grid. This is a deliberate reconciliation of two constraints: SRE tools are
  dense tabular data (screen-reader users need row/column semantics), and the anti-template
  policy bans generic uniform card grids. Rows get card-like framing (radius, hover elevation,
  spacing between rows) without becoming a literal card grid.
- Groups: `ACTIVE` (open/diagnosing/mitigated, sorted severity desc then recency desc) always
  expanded; `RECENTLY CLOSED` (resolved/failed/stale) collapsed by default, count in header.
  This keeps the demo-relevant incident at the top with zero scrolling.
- Row anatomy: severity dot + label, service name (mono), title/summary (Space Grotesk,
  truncated to 1 line with `text-overflow: ellipsis`), state badge, relative timestamp
  (mono, tooltip shows absolute), and — only while `diagnosing` — a small countdown-style
  "next check" glyph is **not** shown per-row (avoid noisy motion at list scale); the
  thinking pulse lives inside the `StateBadge` itself (§6.3).
- Filter/sort state lives in the URL: `?severity=1,2&state=open,diagnosing&sort=severity`.

### 2.3 Incident Detail (`/incidents/:id`)

At `≥xl` (primary demo target), 2-pane layout with a sticky right rail:

```
┌───────────────────────────────────────────────────────────────────────────┐
│ ← Incidents                                                                │
│                                                                             │
│ ● SEV1  checkout-api                                                      │
│ DB connection pool exhausted — 502s spiking on checkout                   │
│                                                                             │
│ ○──────●══════════○───────────○         open → diagnosing → mitigated → resolved │  state stepper
│ opened 2m ago · inc_8f2a1c (mono)                                         │
├───────────────────────────────────────┬───────────────────────────────────┤
│  MAIN (scrolls)                        │  RIGHT RAIL (sticky)              │
│                                         │                                   │
│  ┌───────────────────────────────────┐│  ┌─────────────────────────────┐ │
│  │ Diagnosis                          ││  │ RECALLED MEMORIES            │ │
│  │ Connection pool exhaustion,        ││  │ ⟲ recalled in 240ms          │ │
│  │ likely leaked connections after    ││  │                               │ │
│  │ the last deploy...                 ││  │ ┏━━━━━━━━━━━━━━━━━━━━━━━━━━┓ │ │
│  │                                     ││  │ ┃ BEST MATCH        ● 92%  ┃ │ │
│  │ Proposed remediation:              ││  │ ┃ checkout-api · SEV1       ┃ │ │
│  │ Restart pool, cap max connections  ││  │ ┃ "Pool exhausted after..." ┃ │ │
│  │ to 80, add leak alert.             ││  │ ┃ resolved 14 days ago      ┃ │ │
│  │                                     ││  │ ┃ ✓ What fixed it:          ┃ │ │
│  │ Based on 1 recalled incident ↗     ││  │ ┃   Restarted pool, capped  ┃ │ │
│  └───────────────────────────────────┘│  │ ┃   max conns to 80          ┃ │ │
│                                         │  ┗━━━━━━━━━━━━━━━━━━━━━━━━━━┛ │ │
│  Reasoning timeline                     │  │                               │ │
│  │                                       │  │ ┌───────────────────────┐   │ │
│  ● 12:04:01.2  state: open→diagnosing   │  │ │  67%  auth-worker      │   │ │
│  │                                       │  │ │  conn pool, 51d ago    │   │ │
│  ◇ 12:04:01.4  embedding incident desc  │  │ └───────────────────────┘   │ │
│  │              (tool-call, 812ms)       │  │                               │ │
│  ◆ 12:04:02.2  recalling similar        │  └─────────────────────────────┘ │
│  │              incidents (tool-call)    │                                   │
│  ✳ 12:04:02.5  "this matches a pool     │                                   │
│  │              exhaustion pattern..."   │                                   │
│  │              (agent-thought)          │                                   │
│  ▲ 12:05:10.0  Acknowledged by demo-op  │                                   │
│  │              (human-action)           │                                   │
│                                         │                                   │
├─────────────────────────────────────────┴───────────────────────────────────┤
│  [ Acknowledge ]   [ Apply Suggested Fix ]        [ Resolve with Notes → ] │  sticky action bar
└───────────────────────────────────────────────────────────────────────────┘
```

- Right rail: `position: sticky; top: calc(56px + var(--space-6))`, own scroll if match list
  exceeds viewport height, max-height capped.
- Sticky action bar: `bg-surface-2`, top border `border-default`, full-width, buttons
  right/left-aligned as shown; disabled buttons per current state (§6.9) rather than hidden,
  so the state machine is always visible, not just its current legal moves.
- Below `xl`: right rail collapses into a summary bar directly under the header —
  `"Recalled Memories — 2 matches, best 92%  [expand ▾]"` — that expands in place above the
  timeline. This preserves the hero content on tablet without permanently stealing vertical
  space from the timeline.
- Timeline spine: 2px vertical line in `border-default`, event nodes are 20px circles on the
  spine, icon inside per variant (§6.4), connecting line color brightens for the segment
  currently "in progress" (between last event and now) while state is non-terminal.

---

## 3. The demo-video moment — Recalled Memories choreography

This is the single most important animation in the product. It must read clearly to someone
watching a compressed video once, with no ability to pause-and-inspect. All motion is
`transform`/`opacity` only (compositor-friendly, per project convention); everything below has
a `prefers-reduced-motion` fallback.

**Trigger:** the incident's rendered state transitions into `diagnosing` (whether observed
live via polling, or already `diagnosing`/past it on initial page load — the reveal
choreography always plays once per page load if memory data exists and hasn't yet been
shown this session).

Real data only: the choreography is a *presentation* sequence over data the API already
returned in that poll response. It never fabricates scores, timestamps, or a fake delay —
the "recalled in Nms" chip is wall-clock measured from the actual fetch, not scripted.

| T (ms) | Event |
|---|---|
| 0 | Panel shows skeleton: 1–3 placeholder card outlines with low-opacity fill blocks (`opacity: 0.4`, no shimmer sweep — see reduced-motion note), label reads "Recalling memory…" |
| 0 | Latency chip appears with a 3-dot loading state (reuses the `StateBadge` thinking-dot pattern) |
| 0–~200 | Real API round-trip completes (already in flight since page/poll load; not additional latency added by the UI) |
| +0 (data arrives) | Skeleton cards cross-fade out over 120ms while match cards begin entering |
| +0 | Card 1 (top match) enters: `translateY(12px) scale(0.98) opacity:0` → `translateY(0) scale(1) opacity:1`, 400ms, `--ease-spring` (subtle overshoot — reads as a confident "lock-in," not a bounce toy) |
| +90 | Card 2 enters, same transform, staggered 90ms after card 1 |
| +180 | Card 3 enters (if present), staggered 90ms after card 2 |
| +120 (per card, after that card lands) | Similarity number counts up 0% → final value over 700ms (`--duration-deliberate`), `ease-out-expo`, via `requestAnimationFrame` text updates only — the numeral's container has a fixed width reserved up front so the count-up causes **zero layout shift** |
| +~700 (top card's count-up settles) | Top card's violet glow border and "BEST MATCH" eyebrow tag become fully opaque (they're present but at 40% opacity during count-up, so the eye isn't fighting two animations); "✓ What fixed it last time" callout expands via `grid-template-rows: 0fr → 1fr` height trick is avoided (layout property) — instead pre-rendered at full height with `opacity 0→1` + `translateY(4px→0)`, 250ms |
| +~950 | Latency chip resolves from loading to final: **"⟲ recalled from memory in 240ms"** |
| ~1100–1200 | Sequence fully settled |

**Design details that make this legible on video specifically:**

- Each match card shows **both** relative and absolute time for the past incident:
  `"resolved 14 days ago · Jul 6, 2026"` — relative time sells "this happened a while back,
  not staged 5 minutes ago" without forcing the viewer to do date math on camera.
- The similarity number is the largest text in the entire panel (`--text-3xl`, `700` weight,
  JetBrains Mono, tabular figures) — it must be legible even in a small video thumbnail.
- Best-match card gets a **1.5px gradient border** (cyan→violet, the one deliberate gradient
  flourish in the whole system, reserved for this single highest-signal element) plus
  `--shadow-glow-memory`. No other component uses a gradient border — this scarcity is what
  makes it register as "the important thing" on a quick watch.
- The latency chip is small and unobtrusive by design (`--text-xs`, `--color-text-tertiary`
  background chip) — it's a credibility detail for technical judges re-watching, not the
  headline; it must never compete with the similarity number.

**`prefers-reduced-motion: reduce` fallback:** skip stagger and count-up entirely. Skeleton
cross-fades to final content in one 150ms opacity transition. Similarity numbers render final
value immediately. Latency chip appears without a loading state. The "what fixed it" callout
is present at full opacity from first paint. No functional information is lost — only the
choreography.

---

## 4. Design tokens

Values below are hex for exact, verifiable contrast math (§5). If the project's broader
convention prefers `oklch()` tokens, convert 1:1 at build time — the computed ratios will not
materially change.

```css
/* styles/tokens.css */
:root {
  /* ---- Surfaces (mission-control dark, blue-slate undertone, never pure black) ---- */
  --color-bg-canvas: #0B0E14;
  --color-bg-surface-1: #12161F;   /* cards, top bar, panels */
  --color-bg-surface-2: #1A1F2B;   /* hover, sticky action bar, nested surfaces */
  --color-bg-surface-3: #232938;   /* modals, popovers, dropdowns */

  /* ---- Borders ---- */
  --color-border-subtle: #1D2230;      /* decorative dividers only, not WCAG 1.4.11 scoped */
  --color-border-default: #2E3546;     /* card/table borders */
  --color-border-interactive: #5B6580; /* input borders, focus-adjacent — verified 3.3:1 (§5) */
  --color-border-strong: #454E64;

  /* ---- Text ---- */
  --color-text-primary: #F4F6FB;    /* 17.9:1 on canvas */
  --color-text-secondary: #B7BFD1;  /* 10.5:1 on canvas */
  --color-text-tertiary: #7C86A0;   /* 5.3:1 on canvas — safe for small text */
  --color-text-tertiary-raised: #8A95B1; /* 4.85:1 on surface-3, the lightest/worst-case
    raised surface — use for tertiary text on ANY raised surface (surface-1/2/3), never
    --color-text-tertiary, which is only verified against canvas (see §5.1) */
  --color-text-disabled: #4F5872;   /* decorative/disabled only, not required to pass AA */

  /* ---- Accent (primary interactive) ---- */
  --color-accent-cyan-400: #67E8F9;
  --color-accent-cyan-500: #22D3EE; /* 10.7:1 on canvas — links, primary icons */
  --color-accent-cyan-700: #0E7490; /* filled button pressed state */

  /* ---- Memory family (recall UI only — never reused elsewhere) ---- */
  --color-memory-400: #C4B5FD;
  --color-memory-500: #A78BFA;
  --color-memory-700: #6D28D9;
  --color-memory-glow: rgba(167, 139, 250, 0.28);

  /* ---- Severity family (urgency axis) ---- */
  --color-severity-1: #F43F5E; /* critical — 5.3:1 on canvas, safe as text too */
  --color-severity-2: #FB923C; /* high */
  --color-severity-3: #FACC15; /* medium */
  --color-severity-4: #94A3B8; /* low */

  /* ---- State family (lifecycle axis; failed reuses severity-1 red intentionally) ---- */
  --color-state-open: #94A3B8;
  --color-state-diagnosing: #22D3EE;
  --color-state-mitigated: #818CF8;
  --color-state-resolved: #34D399;
  --color-state-failed: #F43F5E;
  --color-state-stale: #64748B;

  /* ---- Semantic feedback (reuses the families above; no new hues) ---- */
  --color-success: #34D399;
  --color-warning: #FACC15;
  --color-danger: #F43F5E;
  --color-info: #22D3EE;

  /* ---- Typography ---- */
  --font-display: "Space Grotesk", ui-sans-serif, system-ui, sans-serif;
  --font-mono: "JetBrains Mono", ui-monospace, "SF Mono", Menlo, monospace;

  --text-xs: 0.75rem;    /* 12px — micro labels, badge text, timestamps */
  --text-sm: 0.8125rem;  /* 13px — secondary text, table cells */
  --text-base: 0.9375rem;/* 15px — body default (dense-UI convention) */
  --text-md: 1.0625rem;  /* 17px — card/section titles */
  --text-lg: 1.25rem;    /* 20px — subsection headers */
  --text-xl: 1.625rem;   /* 26px — incident title */
  --text-2xl: 2rem;      /* 32px — big numeric displays */
  --text-3xl: 2.75rem;   /* 44px — reserved: recall similarity count-up only */

  --leading-tight: 1.25;
  --leading-normal: 1.5;
  --leading-relaxed: 1.6;

  --tracking-label: 0.04em; /* uppercase eyebrow labels, section headers */

  /* ---- Spacing (4px base, deliberately non-uniform usage — see §2) ---- */
  --space-1: 0.25rem;  /* 4px */
  --space-2: 0.5rem;   /* 8px */
  --space-3: 0.75rem;  /* 12px */
  --space-4: 1rem;     /* 16px */
  --space-5: 1.25rem;  /* 20px */
  --space-6: 1.5rem;   /* 24px */
  --space-8: 2rem;     /* 32px */
  --space-10: 2.5rem;  /* 40px */
  --space-12: 3rem;    /* 48px */
  --space-16: 4rem;    /* 64px */
  --space-20: 5rem;    /* 80px */

  /* ---- Radius ---- */
  --radius-sm: 4px;   /* badges, chips */
  --radius-md: 8px;   /* buttons, inputs, table rows */
  --radius-lg: 12px;  /* cards, panels */
  --radius-xl: 16px;  /* modals */
  --radius-full: 9999px; /* dots, pills, avatar initials */

  /* ---- Elevation ---- */
  --shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.4);
  --shadow-md: 0 4px 12px rgba(0, 0, 0, 0.45), 0 1px 2px rgba(0, 0, 0, 0.3);
  --shadow-lg: 0 12px 32px rgba(0, 0, 0, 0.55), 0 2px 6px rgba(0, 0, 0, 0.35);
  --shadow-glow-cyan: 0 0 24px rgba(34, 211, 238, 0.25);
  --shadow-glow-memory: 0 0 32px var(--color-memory-glow);

  /* ---- Motion ---- */
  --duration-instant: 100ms;
  --duration-fast: 150ms;
  --duration-normal: 250ms;
  --duration-slow: 400ms;
  --duration-deliberate: 700ms;
  --ease-out-expo: cubic-bezier(0.16, 1, 0.3, 1);
  --ease-in-out: cubic-bezier(0.4, 0, 0.2, 1);
  --ease-spring: cubic-bezier(0.34, 1.56, 0.64, 1);

  /* ---- Breakpoints (reference values; use in media queries directly, custom
         properties are not usable inside @media conditions) ---- */
  /* sm: 375px · md: 768px · lg: 1024px · xl: 1440px · 2xl: 1920px */

  /* ---- Touch targets ---- */
  --target-min: 44px;
}
```

```html
<!-- Font loading — 2 families max, swap, preload only the critical above-the-fold weight -->
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link
  rel="preload"
  as="font"
  type="font/woff2"
  href="/fonts/space-grotesk-v500.woff2"
  crossorigin
/>
<link
  href="https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap"
  rel="stylesheet"
/>
```

---

## 5. Accessibility (WCAG 2.1 AA target)

### 5.1 Contrast — computed, not eyeballed

Ratios below computed via the standard WCAG relative-luminance formula against
`--color-bg-canvas` (#0B0E14, L≈0.00436) unless noted. Confirm with an automated checker
(axe-core / Stark) during the build-loop review as a backstop — these are hand-verified but a
second automated pass is required before shipping.

| Pair | Ratio | Use | Passes |
|---|---|---|---|
| `--color-text-primary` on canvas | 17.9:1 | body/headings | AAA |
| `--color-text-secondary` on canvas | 10.5:1 | secondary text | AAA |
| `--color-text-tertiary` on canvas | 5.3:1 | meta/caption text | AA (normal text) |
| `--color-accent-cyan-500` on canvas | 10.7:1 | links, icons, primary text-on-dark | AAA |
| `--color-severity-1` on canvas | 5.3:1 | severity label text, not just fill | AA (normal text) |
| `--color-border-interactive` (#5B6580) on canvas | 3.3:1 | input borders, non-text UI boundaries | AA (1.4.11, ≥3:1) |
| `--color-border-default` (#2E3546) on canvas | 1.6:1 | **decorative dividers only** — do not rely on this for any boundary a user must perceive to operate the UI |
| `--color-text-tertiary` on **`--color-bg-surface-3`** (#232938) | **3.99:1** | — | **FAILS AA for normal/small text (needs 4.5:1)** — do not use; see rule below |
| `--color-text-tertiary-raised` on `--color-bg-surface-3` (#232938) | 4.85:1 | meta/caption text **on any raised surface** (latency chip, and any tertiary text sitting on surface-1/2/3) | AA (normal text) |

**Rule: pick the pair against the actual background, not just canvas.** Text never renders
directly on `--color-bg-canvas` once it's inside a card, panel, modal, or sticky bar — those
surfaces (`--color-bg-surface-1` #12161F, `-2` #1A1F2B, `-3` #232938) are progressively
*lighter* than canvas, which shrinks the contrast ratio for light-on-dark text even though the
text color didn't change. Concretely: `--color-text-tertiary` clears AA against canvas (5.3:1)
and against surface-1 (4.98:1), is a razor-thin pass against surface-2 (4.53:1 — re-verify
before changing either value), and **fails** against surface-3 (3.99:1). This is exactly the
bug this table missed before: **any text-on-raised-surface pair must be computed against that
surface's own hex, not assumed safe by inheritance from the canvas row above.** Use
`--color-text-tertiary-raised` (verified against surface-3, the lightest/worst-case raised
surface, so it's automatically safe on surface-1/2 too) for tertiary-weight text anywhere it
sits on a raised surface.

Action for build: any text color not in this table (e.g., severity-2/3/4, state colors used
as label text rather than dot fills) must be spot-checked before use as text — against the
*actual* background it renders on, per the rule above, not canvas by default. Several of the
lighter values (`#FB923C`, `#FACC15`, `#94A3B8`) are expected to pass comfortably given their
lightness, but verify rather than assume. Colors used only as small dot/fill indicators
(≤~12px) alongside a text label are exempt from the text-contrast requirement but should still
target ≥3:1 against the adjacent surface for perceivability.

### 5.2 Color is never the only signal

- Severity: dot **and** text label ("● SEV1"), never dot alone.
- State: badge **and** text label ("◐ diagnosing"), plus a distinct glyph per state (○ open,
  ◐ diagnosing, ◑ mitigated, ● resolved, ✕ failed, ◌ stale) so state is legible in grayscale
  or to a colorblind viewer.
- Similarity/confidence: always paired with the numeric percentage and a qualitative label
  ("Strong match" / "Possible match" / "Weak match"), never fill-bar color alone.

### 5.3 Keyboard navigation

- Full app operable by keyboard alone; visible focus indicator on every interactive element:
  `outline: 2px solid var(--color-accent-cyan-500); outline-offset: 2px;` plus
  `box-shadow: 0 0 0 4px rgba(34,211,238,0.25)` for extra visibility on dark surfaces. Outline
  is never removed without a replacement that meets the same visibility bar.
- Skip link: "Skip to incident list" / "Skip to reasoning timeline" as the first focusable
  element on each route, visually hidden until focused.
- Board: table rows are focusable (`tabindex="0"` on the row or a wrapping link), `Enter`
  opens the incident, arrow keys move focus row-to-row (standard grid/table keyboard pattern)
  as a progressive enhancement — plain `Tab` order through rows must also work correctly on
  its own.
- Detail: logical tab order follows visual order top-to-bottom, left column before right rail
  (right rail is content-secondary to the timeline in tab order even though it's visually
  prominent — screen reader users get the reasoning trace before the memory panel, then reach
  the memory panel, matching source-order-equals-reading-order best practice). Confirm this is
  acceptable relative to the panel's visual prominence; if user testing shows this is
  confusing, an explicit "Jump to Recalled Memories" skip link is the fallback (cheap to add).
- Resolve modal: focus trapped inside while open; `Escape` closes and returns focus to the
  "Resolve with Notes" trigger button; first focusable element (notes textarea) receives focus
  on open.
- Route change: focus moves to the page's `<h1>` (page title) on navigation, so screen reader
  users get an immediate "where am I" announcement without relying solely on `aria-live`.

### 5.4 ARIA & live regions (for the polling model)

- Board: a visually-hidden `aria-live="polite"` region announces **summaries**, not
  per-row spam — e.g. `"2 new incidents"` or `"checkout-api moved to diagnosing"` — updated at
  most once per poll cycle, coalesced. Never announce every field of every row on every poll.
- Detail timeline: `aria-live="polite"` region announces new events as they arrive
  (`"New event: state changed to mitigated"`), each event still also present in the visible,
  focusable DOM list (the live region is a *supplement*, not the only place the content
  exists).
- Degraded banner: `role="status"` with `aria-live="assertive"` — this is the one case where
  interrupting is correct, since it changes what the rest of the UI means (stale data).
  Everything else stays `polite` to avoid alert fatigue during an already time-pressured task.
- `StateBadge` thinking-dots animation: `aria-hidden="true"` on the decorative dots; the
  state's text label carries the actual meaning for assistive tech.
- Similarity count-up: the final numeric value is what's exposed to assistive tech
  (`aria-live` not used for the count-up itself — animate visually, but don't force a screen
  reader to hear every intermediate number; render the target value in the accessible name/text
  immediately, animate only the visual presentation layer on top).

### 5.5 Touch targets

All interactive controls (buttons, table rows treated as click targets, filter chips) meet a
44×44px minimum hit area (`--target-min`), even where the visible glyph is smaller — use
padding, not scale, to reach the minimum.

### 5.6 Motion

- Every non-essential animation (card entrance, count-up, thinking-dot pulse, skeleton
  shimmer, new-row highlight glow) is wrapped by `@media (prefers-reduced-motion: no-preference)`
  or has an explicit reduced-motion fallback per component (§3, §6).
- No animation loops indefinitely without a way to stop conveying new information — the
  thinking-dots pulse is tied to an actual `diagnosing` state, not decorative idle motion, and
  is paused via the Page Visibility API when the tab isn't visible (also a performance win).
- No flashing >3×/second anywhere (seizure safety) — all pulses run at ≤1.5Hz.

---

## 6. Component inventory

Each component: purpose, props, variants, states. All built as accessible, semantic HTML
first (buttons are `<button>`, links are `<a>`, the incident list is a `<table>`), styled to
the tokens above.

### 6.1 IncidentCard *(rendered as a `<tr>` — see §2.2 rationale)*

**Props:** `id, service, title, severity(1–4), state, createdAt, updatedAt, isNewArrival?: bool`

**States:**
- `default` — `bg-surface-1`, `border-default`, `radius-lg` visual framing on the row.
- `hover` — `bg-surface-2`, border brightens to `border-strong`, `translateY(-1px)` +
  `shadow-md` (150ms `ease-out-expo`).
- `focus-visible` — cyan outline per §5.3, plus hover treatment.
- `active/pressed` — `translateY(0)`, `shadow-sm`, background darkens slightly.
- `selected` (detail open in a future split view, reserved) — left border 3px cyan.
- `new-arrival` — one-shot: left border flashes cyan→transparent over 1200ms
  (`background-color`/`border-color` transition is layout-safe here since border *width*
  never changes, only color) then settles to `default`. Reduced motion: static 3px cyan left
  border held for 4s, no animation, then removed.
- `loading` (initial board load) — skeleton row: pulsing low-opacity blocks matching column
  widths, 3–6 rows shown.

### 6.2 SeverityDot

**Props:** `level(1–4), label?: bool (default true)`

Filled circle, `--radius-full`, 8px, color per severity token, always rendered with adjacent
text label unless explicitly suppressed (and if suppressed, `aria-label` required). No
interactive states — purely a status indicator.

### 6.3 StateBadge

**Props:** `state(open|diagnosing|awaiting_human|mitigated|resolved|failed|stale), size?(sm|md)`

Pill, `radius-full`, background = state color at 16% opacity, text = state color at full
opacity (never state color as background fill with white text — keeps contrast
self-consistent and avoids a second contrast matrix). Glyph + label always present.

- `diagnosing` variant: three 4px dots after the label, opacity keyframe
  `1 → 0.3 → 1` staggered 0/150/300ms, 1.2s loop, `aria-hidden`. Paused via Page Visibility
  API when tab hidden. Reduced motion: static `"···"` text glyph, no animation.
- All other states: static, no motion.

### 6.4 TimelineEvent

**Props:** `variant(agent-thought|tool-call|state-change|human-action), timestamp, sequence, content, durationMs?, error?: bool, expandable?: bool`

| Variant | Node color | Icon | Content |
|---|---|---|---|
| `agent-thought` | violet (`--color-memory-500`) | spark/thought glyph | italicized reasoning text, collapsible past ~2 lines |
| `tool-call` | cyan | wrench/gear glyph | monospace tool name + params; duration chip (mono, `--text-xs`); expandable raw payload (`<details>`, native disclosure — free keyboard/AT support) |
| `state-change` | slate | arrow glyph | mini `StateBadge` pair, "from → to" |
| `human-action` | amber (`#FBBF24`, warm-neutral, distinct from all three core families since this is the one "a person did this" signal) | person glyph | operator label (avatar-initial in a `radius-full` chip) + action text |

**States:** `default`, `expanded/collapsed` (tool-call payload, agent-thought overflow),
`loading` (new event skeleton pulse while awaiting confirmation from the poll), `error`
(danger-red node + border, error message surfaced inline, used for a failed tool call —
distinct from the `failed` incident state, this is event-scoped).

Every event: sequence number in `--text-xs` mono to the left of the node (surfaces FR-5's
monotonic ordering directly in the UI — useful audit-trail credibility for judges), timestamp
right-aligned, relative on first render + absolute in a native `title` tooltip.

Because the sequence number carries real information rather than being decorative, it's
`--color-text-tertiary` (5.3:1 on canvas — AA for small text) and present in the accessibility
tree with an `aria-label` (`"Event {n}"`), not `--color-text-disabled` (2.73:1, reserved for
genuinely decorative/disabled content per `tokens.css`) and not `aria-hidden`. The node glyph
next to it stays `aria-hidden` — it's redundant with the event's own visible content and
carries no information the sequence number or the content below doesn't already provide.

### 6.5 MemoryMatchCard *(hero component — see §3 for full choreography)*

**Props:** `pastIncidentId, title, service, severity, resolvedAt, similarityScore(0–100), resolutionSummary, isTopMatch: bool, href`

**States:** `entering` (choreographed, §3), `default`, `hover` (glow intensifies +10% opacity,
border brightens, `translateY(-2px)`, 200ms), `focus-visible`, `loading`/skeleton,
`top-match` (gradient border + glow + eyebrow tag, the one gradient in the system).

Content structure (top to bottom): eyebrow (`"BEST MATCH"`, top card only) + `ConfidenceMeter`
value top-right; service + severity; title (1 line, truncated); resolved-at relative+absolute;
"✓ What fixed it last time" callout with resolution summary (2–3 lines, truncated with a
"Read full resolution ↗" link to that past incident's detail page — real navigation, not a
dead-end summary). When there's no resolution, the same slot shows an explicit "No recorded
fix on file" state rather than silently omitting the callout — **except** when the card itself
*is* a procedural memory (`kind: "procedural"`) that ranked into the raw vector top-k on its
own merit: its title is already the fix text (`api/incidents.py::_project_memory_matches`
correctly returns `resolution: null` for it — it can't cite itself as its own recorded fix),
so stacking "No recorded fix on file" underneath a title that already IS the fix would be
self-contradictory. That specific combination renders neither callout; only occurs below the
0.75 top-match threshold, so it never appears on the primary demo path.

### 6.6 ConfidenceMeter

**Props:** `score(0–100), size?(sm|md|lg)`

Horizontal bar (not radial — radial gauges read ambiguously at a glance in a fast video cut) —
violet fill proportional to score, numeric label always present, plus qualitative band:

| Score | Fill | Label |
|---|---|---|
| ≥85% | full-saturation violet | "Strong match" |
| 65–84% | mid-saturation violet | "Possible match" |
| <65% | muted/desaturated violet | "Weak match" |

Weak matches are still shown, per FR-3's "never hidden" requirement — this component must
never suppress a low score, only visually de-emphasize it relative to strong ones.

### 6.7 DiagnosisCard

**Props:** `diagnosisText, remediationText, groundedInMemoryIds: string[], loading?: bool`

Sections: "Diagnosis" (prose), "Proposed remediation" (prose, inline `code`-styled spans for
any literal command/config values, mono font), citation line — `"Based on N recalled
incident(s) ↗"` linking/scrolling to the relevant `MemoryMatchCard`(s) in the rail. `loading`
state: skeleton paragraph blocks, label "Agent is diagnosing…" with the shared thinking-dots
pattern.

### 6.8 EmptyState (generic + named instances)

**Props:** `icon, heading, body, action?: {label, href}`

- **EmptyBoard** (first run): icon = the wordmark echo-glyph, faint. Heading: **"Waiting for
  the first incident."** Body: **"Fire one from the chaos simulator, or `POST /incidents` to
  get started."** No CTA button (this is a demo tool, not a form-driven app) — the body copy
  itself is the instruction.
- **EmptyMemories** (first encounter — important narrative beat, see below):
  Icon: a single faint echo-arc that fades out **without a return blip** (visually pairs with
  the wordmark glyph but shows the "ping with no echo" state — an original, simple
  two-element SVG, not a stock icon). Heading: **"No matching memories — this is new."**
  Body: **"DejaView hasn't seen this failure pattern before. Once this incident is resolved,
  its resolution becomes a memory the agent can recall next time."** This reframes a "zero
  results" state as evidence the system *learns*, which is a deliberate narrative asset for
  the demo video, not just a fallback.
- **EmptyTimeline** (defensive; shouldn't occur in practice since ingestion always writes an
  initial event): Heading: **"No activity yet."** Body: **"Events will appear here as the
  agent works."**

### 6.9 ActionBar / buttons

Four actions, each disabled (not hidden) when illegal for the current state, so the full
state machine stays visible:

| Button | Style | Enabled when | On click |
|---|---|---|---|
| Acknowledge | outline/ghost, neutral | `open`, `diagnosing` (audit-trail only — the backend never state-gates this action, so this is a deliberate pre-handoff product scope choice, not a state-machine limit) | Appends a `human-action` timeline event; no state change |
| Apply Suggested Fix | solid, `--color-accent-cyan-500` fill, dark text for contrast | `diagnosing` or `awaiting_human`, with a diagnosis **and its remediation** present | Confirms human applied the proposal → state → `mitigated`; appends event |
| Abandon | ghost, muted `--color-text-tertiary` at rest, danger hue on hover — deliberately quiet, visually subordinate to the other three (a last resort, not a happy path) | Any non-terminal state (`resolved`/`failed`/`stale` are the only illegal targets) — mirrors `memory/state_transitions.py::ALLOWED_TRANSITIONS` exactly | Opens Abandon modal (confirm → state → `stale`) |
| Resolve with Notes | solid, `--color-success` fill | `awaiting_human`, `mitigated` — **not** `diagnosing` directly; the backend requires the agent's `awaiting_human` hand-off first | Opens Resolve modal |

Ground truth for the "Enabled when" column is `memory/state_transitions.py::ALLOWED_TRANSITIONS`
(mirrored 1:1 in `web/src/lib/utils/state.ts::canTransitionTo`) — every agent run finalizes
at `awaiting_human` (`make demo-local`/`make baseline`, see `ACCEPTANCE.md`), so Apply Suggested
Fix and Resolve with Notes MUST both be enabled there, or the dashboard's two primary CTAs are
dead on the exact screen the demo video ends on.

All buttons: `min-height: var(--target-min)`, `radius-md`, `--font-display` `600`.
Hover: brightness +8%, `translateY(-1px)`. Active: `translateY(0)`, brightness -4%.
Focus-visible: standard cyan outline (§5.3), always visible even on the colored fills.

**Disabled state — `aria-disabled`, not the native `disabled` attribute.** `opacity: 0.4`,
`cursor: not-allowed`, no hover/active transforms, but **still present, still labeled, and
still in the tab order**. An earlier build used the native HTML `disabled` attribute, which
removes an element from the tab order entirely — a keyboard-only user tabbing through the bar
would silently skip the button with no way to discover *why* it doesn't work, which
contradicts "still present and still labeled" for that user. `aria-disabled="true"` keeps the
button focusable while `onClick` no-ops (Enter/Space produce a click on a real `<button>`, so
the no-op guard covers keyboard activation too, not just the mouse). The reason is surfaced
twice: as `title` (mouse hover) and via `aria-describedby` pointing at a visually-hidden span
carrying the same text (reliably announced by screen readers on focus — `title` alone is not,
since browsers don't show it on keyboard focus). Known residual gap: a sighted keyboard user
who isn't running a screen reader still has no on-screen disclosure of the reason on Tab-focus
(no native browser affordance for that without a custom tooltip component) — accepted for now
as a follow-up, since the two mechanisms above cover mouse users and AT users, which was the
reported gap.

Reason text per button (also `title` and the `aria-describedby` target):
"Available once the agent has produced a diagnosis with a suggested remediation." (Apply Fix,
no remediation yet), "This incident's current state doesn't allow applying a fix." (Apply Fix,
remediation exists but state is wrong), "Available once the agent's diagnosis is awaiting
review, or a fix has been applied." (Resolve), "This incident already reached a terminal
state." (Abandon), "Acknowledge is only available while the incident is open or being
diagnosed." (Acknowledge), and "A previous action is still submitting." (any button, while a
different action's request is in flight — takes priority only when the state-based reason
above doesn't already apply).

**Responsive: below `--bp-md` (768px).** All four buttons don't fit on one row below tablet
width — Acknowledge + Apply Suggested Fix keep sharing a row on top; Abandon + Resolve with
Notes share a row on the bottom, with Resolve taking the larger share of the width and Abandon
staying compact beside it, preserving "Resolve primary, Abandon subordinate" through the
reflow. No font-size shrinking; button labels wrap onto a second line if needed rather than
becoming illegible.

### 6.10 Resolve modal

Fields: resolution notes (`<textarea>`, required, min ~10 chars validated client-side).
Confirmation microcopy directly above the submit button: **"This resolution will be saved as
a new memory — future similar incidents will be able to recall it."** — makes FR-6 visible to
the user at the moment it matters. Submit button: "Resolve & Save Memory" (not generic
"Submit"). Cancel returns focus to trigger, no state change.

### 6.11 ConnectionStatusPill / DegradedBanner / LatencyChip

Covered functionally in §7.3 and §3.

---

## 7. States

### 7.1 First-run (empty board)

Board renders `EmptyBoard` (§6.8) in place of the table, top bar still shows "● Live ·
polling every 4s" (the app *is* connected and working — it's the data that's empty, an
important distinction from the degraded state).

### 7.2 Incident in progress (agent thinking)

- Board row: `StateBadge: diagnosing` with thinking-dots.
- Detail: header stepper's `diagnosing` node pulses (`box-shadow` glow breathing,
  `--duration-slow`, `ease-in-out`, opacity 0.6→1, reduced-motion: static full-opacity glow, no
  breathing); `DiagnosisCard` shows its loading skeleton until the agent's output lands;
  timeline grows in real time as new events poll in, each new event fades/slides in
  (`opacity 0→1, translateY(4px→0)`, 200ms) at the bottom of the list, auto-scroll only if the
  user hasn't manually scrolled up (never fight a reading user's scroll position).

### 7.3 Degraded (API unreachable)

- `ConnectionStatusPill` in the top bar switches from `"● Live"` (green dot) to `"● Degraded"`
  (amber dot, not red — red is reserved for the severity/failed-state family; degraded
  connectivity is a warning, not a critical incident).
- Full-width `DegradedBanner` appears directly under the top bar, `role="status"
  aria-live="assertive"`, `--color-warning`-tinted background at low opacity, icon + copy:
  **"Live connection lost — showing data from 14:02:11. Retrying in 4s…"** with a live
  countdown (mono numerals, updates by re-rendering text only, not layout).
- Board/detail content is **not** replaced or hidden — it stays on last-known-good data with
  a subtle `opacity: 0.85` wash over the content region (not per-row, one wash over the whole
  content area) to signal staleness without hiding it, plus each timestamp's relative label
  freezes (no longer ticking) since the client can't confirm new data.
- Manual "Retry now" text button inside the banner alongside the countdown, for a presenter
  who wants to force-recover on camera rather than wait.
- Recovery: banner dismisses with a 200ms fade, pill returns to "● Live", opacity wash lifts,
  `aria-live="polite"` announcement: **"Connection restored."**

### 7.4 First encounter (zero memory matches)

Recalled Memories panel renders `EmptyMemories` (§6.8) instead of match cards. The latency
chip still appears (`"⟲ searched memory in 180ms — 0 matches"`) — showing the recall *ran* and
came back empty is itself evidence the system is real, not that it's broken. `DiagnosisCard`
still renders normally (the agent can diagnose without a memory match; its citation line
reads "No prior incident recalled — first occurrence" instead of "Based on N recalled
incidents").

---

## 8. Microcopy reference

| Context | Copy |
|---|---|
| Top bar, connected | `● Live · polling every 4s` |
| Top bar, degraded | `● Degraded` |
| Degraded banner | `Live connection lost — showing data from {time}. Retrying in {n}s…` / button: `Retry now` |
| Degraded recovery | `Connection restored.` (aria-live announcement) |
| Empty board heading | `Waiting for the first incident.` |
| Empty board body | `Fire one from the chaos simulator, or POST /incidents to get started.` |
| Empty memories heading | `No matching memories — this is new.` |
| Empty memories body | `DejaView hasn't seen this failure pattern before. Once this incident is resolved, its resolution becomes a memory the agent can recall next time.` |
| Empty timeline | `No activity yet.` / `Events will appear here as the agent works.` |
| Recall latency chip (loading) | `⟲ recalling memory…` |
| Recall latency chip (resolved) | `⟲ recalled from memory in {n}ms` |
| Recall latency chip (zero matches) | `⟲ searched memory in {n}ms — 0 matches` |
| Best match eyebrow | `BEST MATCH` |
| Match callout | `✓ What fixed it last time` |
| Diagnosis grounding (has matches) | `Based on {n} recalled incident(s) ↗` |
| Diagnosis grounding (no matches) | `No prior incident recalled — first occurrence` |
| Acknowledge button | `Acknowledge` |
| Apply fix button | `Apply Suggested Fix` |
| Resolve button | `Resolve with Notes →` |
| Disabled-button tooltip (fix, no remediation yet) | `Available once the agent has produced a diagnosis with a suggested remediation.` |
| Disabled-button tooltip (fix, wrong state) | `This incident's current state doesn't allow applying a fix.` |
| Disabled-button tooltip (resolve) | `Available once the agent's diagnosis is awaiting review, or a fix has been applied.` |
| Disabled-button tooltip (abandon) | `This incident already reached a terminal state.` |
| Disabled-button tooltip (acknowledge) | `Acknowledge is only available while the incident is open or being diagnosed.` |
| Disabled-button tooltip (any, submit in flight) | `A previous action is still submitting.` |
| Resolve modal confirmation line | `This resolution will be saved as a new memory — future similar incidents will be able to recall it.` |
| Resolve modal submit | `Resolve & Save Memory` |
| Resolve modal notes placeholder | `What fixed it? Be specific — this becomes searchable memory for the next incident like this one.` |
| New-arrival toast (optional, board) | `New incident: {service} — {title}` |
| Validation error (resolve notes too short) | `Add a bit more detail — this note is what future incidents will recall.` |
| Generic API error (action failed) | `That didn't go through. {retryable ? "Try again." : "Refresh and try again."}` |
| Invalid transition (defensive, shouldn't surface given disabled buttons) | `This incident can't move to that state right now.` |

---

## 9. Open design risks / questions for the build loop

1. **Polling cadence vs. cost/perceived latency.** 4s is specified as the board default; if
   the Lambda/API cost or CloudFront caching makes 4s too chatty, the fallback is
   visibility-aware backoff (slow to 10s when tab hidden, resume 4s on focus) — already
   compatible with this spec's `aria-live` design, flag to architect/builder.
2. **Right-rail collapse breakpoint** (`<xl` summary-bar behavior, §2.3) needs a real
   usability check once built — verify the collapsed summary bar doesn't bury the hero content
   too deeply on a 1024–1439px window, which is a plausible size for a presenter's laptop
   during a live (non-recorded) demo.
3. **Timeline volume.** If a real agent run produces very many `tool-call`/`agent-thought`
   events, the timeline may need virtualization or a "load earlier events" affordance to stay
   performant — not designed here in detail since it's contingent on actual agent verbosity;
   flag to builder to confirm event volume before deciding.
4. **Gradient border implementation.** The best-match gradient border (§3, §6.5) should be
   implemented via `background-image` on a padding-box/border-box double layer or `border-image`,
   not by animating a real gradient (compositor cost) — confirm chosen technique doesn't
   regress paint performance at build time.
5. **Contrast table (§5.1) covers the highest-traffic pairs; it is not exhaustive.** Run
   axe-core (or equivalent) against the built UI before demo-lock, per this project's own
   accessibility testing convention, and treat any new color combination introduced during
   build as unverified until checked.
