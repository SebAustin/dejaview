# DejaView — Demo Video Script (< 3:00)

**This is a rewrite.** The previous version of this file (dated Jul 20) predates the entire
review pass — the security hardening, the honest 2-of-4 CockroachDB tool accounting, the
automated memory-vs-no-memory baseline, and the resumability fixes in `SECURITY.md` §8 all
happened after it was written. Everything below is checked against `ACCEPTANCE.md`,
`README.md`, `SECURITY.md`, and the actual code as of commit `fffc862` — nothing here is
aspirational, and nothing carries forward from the old draft without re-verification.

**Runtime budget: 2:58.** Every beat below ties to a command you can actually run. The single
hard requirement — footage proving the CockroachDB memory layer is genuinely at work — gets
the majority of the runtime (beats 3–6, ~115 of 178 seconds, ~65%).

**This is a storyboard for the user to record.** No recording exists yet.

---

## Pacing note

Narration is paced for ~150 words per minute (2.5 words/sec) — a normal, unhurried speaking
pace, not a rushed one. Each row below lists an approximate word budget for its narration.
Time yourself once before recording; if you're consistently running long, trim the setup beat
(0:10–0:25) first — it's the least load-bearing for the "prove the memory layer works" goal.

---

## Script

| Timestamp | On-screen | Narration (verbatim, speakable) | Why this beat earns its place |
|---|---|---|---|
| **0:00–0:10** (~25 words) | Terminal or a title card reading "DejaView." | "It's 3 a.m. A connection pool is exhausted — again. DejaView is an on-call agent whose memory isn't a log file. It's CockroachDB itself." | Hooks in one sentence, states the thesis (CockroachDB IS the memory, not a bolt-on) before any proof is shown. |
| **0:10–0:25** (~38 words) | Terminal: `make migrate` then `make demo-local` running, seeding log lines scrolling briefly. | "This seeds a real incident history straight into CockroachDB — including one already-resolved incident: a checkout-api connection pool exhaustion, fixed nine days ago. Then a new incident fires, worded like the old one, through the real ingest API." | Establishes that what follows is a live run against a real database, not a canned recording — sets up the hero moment. |
| **0:25–1:05** (~100 words) | Browser: dashboard incident detail page. Reasoning timeline building, then the Recalled Memories panel resolving. Zoom/highlight the top match card: similarity percentage, "BEST MATCH" tag, resolution text, latency chip. | "This is the real dashboard talking to the real local API — not a mock. Watch the Recalled Memories panel: the agent just ran a distributed vector search over CockroachDB and found it. Ninety-six-point-eight-three percent cosine similarity, in about three milliseconds — a real index scan, not a keyword match. It's citing the incident from nine days ago, and its remediation quotes the actual fix that worked then: raise max connections, add a circuit breaker. Every step of that — embedding the incident, searching memory, proposing the fix — was just written to CockroachDB as a checkpoint. That's the substrate this agent actually thinks in." | **The hero moment.** This is the single "this is the point" beat: a real 0.9683 similarity score, a real ~3ms recall, a real cited fix — read live off the screen, not asserted. Read the actual on-screen numbers; they'll be close to these but not identical run to run. |
| **1:05–1:25** (~50 words) | Terminal: `EXPLAIN` output (re-run live, or pull from `docs/ARCHITECTURE.md` §6). | "And that's genuinely an index scan, not a full table scan wearing a costume. Here's EXPLAIN on that exact query: vector search, table memories at memories embedding cos idx. A full scan over a small demo table would still return the right answer — this is what proves it's real at scale." | The judge-facing proof beat. Anyone can claim "vector search"; `EXPLAIN` showing `vector search` / `memories@memories_embedding_cos_idx` (not a full scan) is the check a skeptical judge will look for. |
| **1:25–1:55** (~75 words) | Terminal: `make baseline` running, the side-by-side comparison table printing. Highlight the `cited prior incident` and `top similarity` rows for both arms. | "Does memory actually help, or are we just asserting it? We built a real control: the exact same incident runs through the exact same agent loop, twice, against the same seeded database — once with the search_memory tool genuinely removed from what the model is even offered. Memory arm: cites the precedent at ninety-six-point-eight-three percent, quotes the historical fix. No-memory arm: cites nothing, falls back to a generic playbook. Same incident, same model — the only difference is whether it could see its own memory." | The empirical proof of the whole thesis. `search_memory` is genuinely withheld from the control arm's `toolConfig` (`agent.loop.run_agent_loop`'s `tool_names` parameter) — not just a cooperative fake client choosing not to call it. This is the strongest evidence-based beat in the whole video. |
| **1:55–2:20** (~62 words) | Terminal: `uv run pytest tests/integration/test_resumability.py -v`, `PASSED` lines landing on screen. | "The agent's own execution state lives in CockroachDB too — not just what it's learned. This test kills a triage run mid-step, on purpose, then resumes it. CockroachDB is what lets it pick up exactly where it left off, with zero duplicated work and zero duplicate side effects. Memory that never goes down, because it was never anywhere else to begin with." | Makes "memory that never goes down" literal, not a slogan — the resilience/resumability claim from `SECURITY.md` §8 and `ACCEPTANCE.md` SC-6, proven by a passing test on screen. |
| **2:20–2:45** (~68 words) | Cut to `README.md`'s CockroachDB-tools table, or `memory/schema.sql`'s vector index definition. | "Full honesty on scope: two of the four targeted CockroachDB tools are genuinely used here — the distributed vector index, in the production path, and the Agent Skills repo, which reviewed this actual schema. We didn't reach the ccloud CLI or the managed MCP server. Bedrock Titan embeddings are live-verified. Claude reasoning is wired but access was still pending, so this run is a deterministic client, not live Claude." | The honesty beat — required by the project's own recurring failure mode (claims outrunning implementation). Naming what wasn't done is what makes the beats that WERE shown credible to a judge who checks. |
| **2:45–2:58** (~28 words) | Dashboard incident board, wide shot. | "DejaView — an incident agent that remembers, because CockroachDB does. Not a slogan: the vector index, the checkpoints, the resumability — all one database, all real, all verified on screen." | Closes on the thesis restated, explicitly pointing back at what was just shown rather than introducing a new unverified claim at the very end. |

**Total: 2:58.** If Anthropic/Claude Bedrock access clears before recording, see the note below
on swapping in live Claude — it does not change any of the timings or numbers above, since the
recall/similarity/EXPLAIN/resumability beats are all independent of which LLM client drives the
tool calls.

---

## Pre-recording checklist

Run all of this before you hit record. Know your actual numbers first — read them live, don't
copy the numbers in this script verbatim (they're from one real local run, `0.9683` similarity
/ `3.089ms`, and will vary slightly run to run).

```bash
# Terminal A — local CockroachDB
cockroach start-single-node --insecure --store=/tmp/dejaview-crdb

# Terminal B — schema + env
cockroach sql --insecure -e "CREATE DATABASE IF NOT EXISTS dejaview;"
export DATABASE_URL="postgresql://root@localhost:26257/dejaview?sslmode=disable"
export API_KEY="demo-key"
make migrate

# Terminal C — dashboard, pointed at the local API (start AFTER demo-local's server is up)
cd web && cp .env.example .env.local
# edit .env.local: VITE_MOCK=0, VITE_API_BASE_URL=http://127.0.0.1:8080, VITE_API_KEY=demo-key
npm install && npm run dev
```

Have a fourth terminal pre-warmed (imports already run once, so the real run is fast on camera):

```bash
uv run pytest tests/integration/test_resumability.py -v
```

And a fifth ready to run the baseline comparison beat (needs `DATABASE_URL`/`API_KEY` set and
the schema already migrated — same env as above):

```bash
make baseline
```

**Dry-run everything once before recording**, in this order, so you know your real numbers and
nothing surprises you on camera:

1. `make demo-local` — note the printed `similarity:` value and either read `recall_latency_ms`
   off the dashboard's latency chip or query `GET /incidents/{id}` (see `docs/API.md`).
2. Re-run the `EXPLAIN` query from `docs/ARCHITECTURE.md` §6 against your local cluster and
   confirm it still shows `vector search` / `memories@memories_embedding_cos_idx`, not a full
   scan.
3. `make baseline` once, so you've seen the real comparison table before reading it on camera.
4. `uv run pytest tests/integration/test_resumability.py -v` once (cold), so the recorded run
   is warm and fast.

### Terminal / recording setup

- **Terminal size:** 120 columns × 40 rows minimum — the `make baseline` comparison table and
  the `EXPLAIN` plan both wrap badly below ~100 columns.
- **Font:** 16–18pt monospace (e.g. JetBrains Mono, Menlo) at 1080p+ recording resolution —
  smaller reads poorly once re-encoded for upload.
- **Windows to have open, in tab order:** (1) Terminal C — dashboard browser tab, incident
  board; (2) Terminal A/B — CockroachDB + demo-local terminal; (3) resumability-test terminal;
  (4) baseline-comparison terminal; (5) a text editor or `cat` of `README.md`'s tool table for
  the honesty beat. Close everything else — Slack, other browser tabs, notification banners.
- **Browser zoom:** 100–110% so the similarity score and latency chip are legible without a
  digital zoom that introduces artifacts.

### Failure modes to avoid on camera

- **Don't record with a stale `.env.local`.** If `VITE_MOCK` is left at `1` (the default), the
  dashboard replays a canned fixture instead of hitting the real local API — the whole point
  of the video is that it's real. Confirm `VITE_MOCK=0` right before recording.
- **Don't let the seeded corpus accumulate duplicates across takes.** `chaos.seed.seed_database`
  is idempotent by default (`reset_existing=True`) — re-running `make demo-local`/`make
  baseline` between takes replaces the corpus rather than piling on near-duplicate incidents,
  which used to be able to push the historical fix out of the recall window (see `chaos/
  baseline.py`'s module docstring). If you hand-modify the seed or skip a `make migrate`, this
  guarantee may not hold — re-run the pre-checks above after any manual DB surgery.
  Note: `make demo-local`'s corpus and `make baseline`'s corpus are seeded independently by
  each command — running one does not seed for the other; run both fresh before recording.
- **Don't claim live Claude if it isn't live.** If Anthropic model access is still pending at
  recording time, record with the deterministic fake client (`agent/fake_client.py`) and say so
  ("a scripted reasoning stand-in," not "live Claude Sonnet reasoning"). If access clears before
  recording, set `AWS_LIVE=1` before `make demo-local` and say "live Claude Sonnet reasoning"
  instead — but don't blur the two. The vector recall, similarity score, `EXPLAIN` output, and
  resumability test are real regardless of which LLM client drove the tool calls; only the
  *reasoning* text differs.
- **Don't let the resumability test run cold on camera.** A cold `pytest` invocation pays
  import/collection overhead that reads as dead air. Run it once off-camera immediately before
  recording so the on-camera run is fast.
- **Don't round the similarity/latency numbers up.** Read exactly what's on screen (e.g.
  "96.83 percent" / "about 3 milliseconds"), not a cleaner-sounding number — the credibility of
  this video depends on the numbers being visibly real, not polished.
