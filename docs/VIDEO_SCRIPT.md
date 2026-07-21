# DejaView — Demo Video Script (<3 minutes)

Goal: prove the CockroachDB memory layer is genuinely at work — real recall, a real
similarity score, real resumability — not narrated over a mockup. Every beat below is tied to
a command you can actually run; nothing here is aspirational.

**This is a storyboard for the user to record**, not a claim that a recording exists.

---

## Pre-recording checklist (run all of this before you hit record)

```bash
# Terminal A — local CockroachDB
cockroach start-single-node --insecure --store=/tmp/dejaview-crdb

# Terminal B — schema + env
cockroach sql --insecure -e "CREATE DATABASE IF NOT EXISTS dejaview;"
export DATABASE_URL="postgresql://root@localhost:26257/dejaview?sslmode=disable"
export API_KEY="demo-key"
make migrate

# Terminal C — dashboard, pointed at the local API (start this AFTER demo-local's server is up)
cd web && cp .env.example .env.local
# edit .env.local: VITE_MOCK=0, VITE_API_BASE_URL=http://127.0.0.1:8080, VITE_API_KEY=demo-key
npm install && npm run dev
```

Have Terminal B ready to run `make demo-local` live (or run it once beforehand and reload the
dashboard live — either is honest, since the API/DB state is real either way). Have a second
terminal ready with:

```bash
uv run pytest tests/integration/test_resumability.py -v
```

pre-warmed (imports done once) so it runs fast on camera for the resumability beat.

Know your actual numbers before recording: run `make demo-local` once, note the printed
`similarity:` and query `recall_latency_ms` via `GET /incidents/{id}` (see
`docs/API.md`) or read it off the dashboard's latency chip. Say the real number you see, not
a fixed figure — ours came out to **0.9683 similarity / 3.089ms** on one local run; expect
similar magnitudes, not that exact decimal, each time.

---

## Script

### 0:00–0:15 — Hook

**Screen:** Terminal, `make demo-local` about to run (or just finished — cut to it fresh).

**Say:** "It's 3am. A connection pool is exhausted again. Has this happened before — and what
fixed it? DejaView is an on-call agent whose memory is CockroachDB itself — not a bolt-on log,
the actual substrate it reasons over."

### 0:15–0:35 — The setup (real commands, on screen)

**Screen:** Run (or show already-run) `make migrate` then `make demo-local` in the terminal,
letting the seeding log lines scroll briefly.

**Say:** "This seeds a real incident history into CockroachDB — including one already-resolved
incident: a checkout-api connection pool exhaustion, fixed nine days ago. Then it fires a new
incident, worded like the old one, through the real ingest API."

### 0:35–1:00 — The dashboard, incident board

**Screen:** Switch to the browser, dashboard incident board (`npm run dev`, `VITE_MOCK=0`).
Point at the new incident row, state `diagnosing`.

**Say:** "This is the real dashboard, talking to the real local API — not a mock. The new
incident just landed and the agent is already triaging it."

### 1:00–1:40 — Into the incident detail

**Screen:** Click the incident row → detail view. Point at the reasoning timeline building
(tool calls, state changes) while the Recalled Memories panel resolves.

**Say:** "Every step the agent takes — embedding the incident, searching memory, proposing a
diagnosis — is a checkpoint written to CockroachDB as it happens. That's not just an audit
log; it's what makes this agent resumable, which we'll prove in a second."

### 1:40–2:15 — The money shot: recall cites precedent, with the score

**Screen:** Recalled Memories panel fully resolved. Zoom/highlight the top match card: the
similarity percentage, the "BEST MATCH" tag, the resolution text, and the latency chip.

**Say (adapt the numbers to what's actually on screen):** "There it is: the agent recalled
the incident from nine days ago at [read the on-screen %] cosine similarity, in
[read the on-screen recall_latency_ms] milliseconds — a real distributed vector index scan
in CockroachDB, not a keyword match. It's citing the actual prior fix, not guessing."

**Cut (2–3 seconds):** Terminal, `EXPLAIN` output from `docs/ARCHITECTURE.md` §6 (or re-run
it live):

```
• vector search
  table: memories@memories_embedding_cos_idx
  target count: 5
```

**Say:** "And that's a genuine index scan — `EXPLAIN` proves it, not a full table scan
pretending to be one."

### 2:15–2:40 — Resumability, proven not claimed

**Screen:** Terminal, run `uv run pytest tests/integration/test_resumability.py -v`, let the
`PASSED` lines land on screen.

**Say:** "The agent's own execution state lives in the same database. This test kills a triage
run mid-step, then resumes it — and CockroachDB, not application memory, is what makes it
pick up exactly where it left off, with no duplicated work. Same idea the hackathon theme is
about — but applied to the agent's own memory, not just its knowledge."

### 2:40–2:58 — The CockroachDB tools, named honestly

**Screen:** Split or quick cut: `memory/schema.sql`'s `vector_cosine_ops` index definition.

**Say:** "We used CockroachDB's distributed vector index for real, in the production path —
verified with `EXPLAIN`, not assumed. We didn't get to the `ccloud` CLI, the managed MCP
server, or the Agent Skills repo in this build — full honesty on that is in our README and
Devpost writeup. One tool, used for real, beats four claimed and unverified."

### 2:58–3:00 — Close

**Screen:** Dashboard incident board, wide shot.

**Say:** "DejaView — an incident agent that remembers, because CockroachDB does."

---

## Notes for the editor

- Every number spoken on camera should be read off the actual screen at record time, not
  copy-pasted from this script — the point of the video is that it's real.
- If Anthropic/Claude Bedrock access is approved by recording time, `AWS_LIVE=1` before
  `make demo-local` swaps in live Claude reasoning instead of the deterministic fake client —
  prefer that for the recording if it's available, and say so on camera ("live Claude Sonnet
  reasoning" vs. "a scripted reasoning stand-in" — don't blur the two).
- If Claude access is still pending, that's fine to record with the fake client — the vector
  recall, the similarity score, the `EXPLAIN` output, and the resumability test are all
  real regardless of which LLM client is driving the tool calls. Don't claim live Claude if
  it wasn't.
- Total run time target: under 3:00. The script above is paced to ~2:58 read aloud at a normal
  pace; trim the 0:35–1:00 board beat first if you're over.
