# DejaView dashboard (`web/`)

React + Vite + TypeScript static SPA for the DejaView incident board and detail view (FR-8/FR-9,
`docs/UX-SPEC.md`). Two routes: `/` (incident board) and `/incidents/:id` (incident detail with
the reasoning timeline + Recalled Memories panel). Hand-rolled components against the design
tokens in `src/styles/tokens.css` — no UI framework.

## Quick start (mock mode — no backend required)

```bash
cd web
npm install
cp .env.example .env.local   # VITE_MOCK=1 by default
npm run dev
```

Open the printed local URL. Mock mode (`VITE_MOCK=1`) runs entirely against an in-memory
fixture dataset (`src/lib/api/mockFixtures.ts` + `mockClient.ts`) that simulates the full demo
story on every page load:

- Incident A (`checkout-api`) is already **resolved**, 14 days ago — its resolution is a
  procedural memory.
- ~2s after load, incident B (the same failure, live) arrives as `open`.
- Over the next ~18s its agent run progresses step by step — `diagnosing` → embedding →
  memory recall (surfacing A at 92% similarity and an older `auth-worker` incident at 67%) →
  diagnosis → remediation — exactly matching the shapes the real API would return.
- A few static board rows (`auth-worker` open, `billing-svc` mitigated, a `cert-manager`
  incident with **zero** memory matches to demonstrate the "first encounter" empty state) round
  out the board without waiting on timers.

This is also the fallback used for screenshots and the demo video if the live AWS backend is
unavailable on stage.

## Running against the real API

```bash
cp .env.example .env.local
# then edit .env.local:
#   VITE_MOCK=0 (or unset)
#   VITE_API_BASE_URL=<the deployed Lambda Function URL>
#   VITE_API_KEY=<the shared demo API key>
npm run dev
```

The API client (`src/lib/api/client.ts`) sends the key as an `x-api-key` header on every
request and polls with a visibility-aware interval (4s while the tab is visible, backing off to
10s while hidden) via `src/lib/hooks/usePolling.ts`.

## Scripts

| Command | What it does |
|---|---|
| `npm run dev` | Vite dev server with HMR |
| `npm run build` | `tsc -b` (project-wide type check) then `vite build` |
| `npm run typecheck` | `tsc -b --noEmit` only |
| `npm run lint` | `oxlint` |
| `npm run test` | `vitest run` (unit/component tests) |
| `npm run preview` | Serves the production build locally |

## API contract

`PLAN.md` fixes the endpoint list but not an exact JSON contract. `src/lib/api/types.ts`
documents the inferred shapes (1:1 with `memory/schema.sql` field names) at the top of the file
— read that comment first if wiring against a real deployed API that diverges.

## Project layout

```
src/
├── components/
│   ├── layout/          # AppShell, TopBar, DegradedBanner, SkipLink
│   ├── ui/               # StateBadge, SeverityDot, ConfidenceMeter, EmptyState, Skeleton, ...
│   ├── incident-board/    # IncidentTable, IncidentRow, FilterBar
│   ├── incident-detail/   # DiagnosisCard, ReasoningTimeline, MemoryPanel, ActionBar, ...
│   └── icons/            # Original wordmark + empty-state glyphs
├── pages/                # BoardPage, DetailPage (route-level containers)
├── lib/
│   ├── api/               # types, real client, mock client + fixtures
│   ├── hooks/              # usePolling, useReducedMotion, useCountUp, ...
│   └── utils/               # severity/state/time/format helpers
├── styles/                # tokens.css (verbatim UX-SPEC §4), fonts.css, global.css
└── test/setup.ts
```
