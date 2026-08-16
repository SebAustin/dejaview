# DejaView — Live Demo Runbook

This is the presenter's script for a **live** demo (screen-share or in-person), as opposed to
the recorded video in [`docs/VIDEO_SCRIPT.md`](../docs/VIDEO_SCRIPT.md). Everything below runs
against a real local CockroachDB — there is no deployed URL to point at yet (see "Is it
deployed?" below).

Every claim here traces to [`ACCEPTANCE.md`](../ACCEPTANCE.md), [`README.md`](../README.md), or
[`SECURITY.md`](../SECURITY.md). If you get asked something not covered below, it's safer to say
"let me check that" than to improvise a number.

---

## Setup (do this before the audience is watching)

```bash
# Terminal A — local CockroachDB
cockroach start-single-node --insecure --store=/tmp/dejaview-crdb

# Terminal B — schema + env
cockroach sql --insecure -e "CREATE DATABASE IF NOT EXISTS dejaview;"
export DATABASE_URL="postgresql://root@localhost:26257/dejaview?sslmode=disable"
export API_KEY="demo-key"
make migrate

# Terminal C — dashboard, pointed at the local API
cd web && cp .env.example .env.local
# edit .env.local: VITE_MOCK=0, VITE_API_BASE_URL=http://127.0.0.1:8080, VITE_API_KEY=demo-key
npm install && npm run dev
```

Run `make demo-local` in Terminal B **once before the audience joins**, so you already know
your real numbers (similarity, `recall_latency_ms`) and the dashboard already has data to show
the moment you open it. Leave the server running — `demo-local` keeps it up after the scripted
scenario finishes.

Have two more terminals ready, pre-warmed (run once, cold, off-camera):

```bash
# Terminal D — the EXPLAIN proof, ready to re-run live
cockroach sql --insecure -d dejaview

# Terminal E — the resumability test
uv run pytest tests/integration/test_resumability.py -v
```

Open the dashboard (`http://localhost:5173` or whatever `npm run dev` prints) in a browser tab
before you start talking, at 100–110% zoom, with every other tab/notification closed.

---

## Click path

1. **Incident board** (`/`). Point out the seeded incident history (the ~14-day corpus from
   `chaos/seed.py`) and the newly-fired demo incident at the top, state `diagnosing` or
   `awaiting_human`.
   - *Say:* "This is a real local API and a real local CockroachDB — nothing here is a mock."
2. **Click into the demo incident** (`/incidents/{id}`). Point at the reasoning timeline first —
   the sequence of tool calls (`search_memory`, `propose_diagnosis`, `propose_remediation`,
   `mark_state`) as checkpointed steps.
   - *Say:* "Every one of these steps is a row committed to CockroachDB the moment it happens —
     that's what makes the agent resumable, not just auditable."
3. **Scroll to the Recalled Memories panel.** Point at the similarity score, the "BEST MATCH"
   tag, the cited resolution text, and the latency chip.
   - *Say:* "It recalled the incident from nine days ago at [read the on-screen %] similarity, in
     [read the on-screen ms] — that's a real distributed vector index scan in CockroachDB."
4. **Switch to Terminal D, run the `EXPLAIN`:**
   ```sql
   EXPLAIN SELECT id, kind, source_incident_id, content, metadata,
                  1 - (embedding <=> '[...]') AS similarity
   FROM dejaview.memories
   ORDER BY embedding <=> '[...]'
   LIMIT 5;
   ```
   (Easiest live version: paste a real embedding vector printed by `agent/fake_client.py`'s
   `fake_embed`, or just show the pre-captured plan in `docs/ARCHITECTURE.md` §6 if typing a
   1024-element vector live is too slow for the room.)
   - *Say:* "`vector search` against `memories@memories_embedding_cos_idx` — a genuine index
     scan, not a full table scan pretending to be one."
5. **Switch to Terminal B, run `make baseline`.** Let the comparison table print.
   - *Say:* "This is the empirical proof, not just an assertion — the exact same incident, same
     agent loop, run twice against the same database. The no-memory arm genuinely doesn't have
     the `search_memory` tool available to it, not just a client that chooses not to call it.
     Memory arm cites the precedent and quotes the historical fix. No-memory arm cites nothing."
6. **Switch to Terminal E, run the resumability test** (or show the pre-warmed pass if time is
   short):
   ```bash
   uv run pytest tests/integration/test_resumability.py -v
   ```
   - *Say:* "This kills a triage run mid-step and resumes it from CockroachDB — zero duplicate
     side effects. The agent's own execution memory lives in the same database as what it's
     learned."
7. **Close on the incident board**, wide shot.
   - *Say:* "DejaView — an incident agent that remembers, because CockroachDB does."

---

## Likely questions, honest answers

**"Is it deployed? Can I hit a live URL?"**
Not yet. Deployment is prepared — `infra/template.yaml` validates with `sam validate --lint`
and `sam build` succeeds with real Lambda-compatible wheels — but it hasn't been executed.
It's gated on two things outside this build's control: the CockroachDB Cloud cluster
connection host (credentials are in hand, host is pending) and AWS Bedrock Anthropic model
access (blocked on an AWS "use case details" form; Titan embeddings are unaffected and already
live-verified). See `DEPLOYMENT.md` for the exact prepared command sequence and
`ACCEPTANCE.md`'s "Deferred" section for the full list.

**"Did you use all four CockroachDB tools the hackathon calls out?"**
No — two of four, honestly. Distributed Vector Indexing is genuinely used in the production
path (`EXPLAIN`-verified), and the Agent Skills Repo was genuinely used to review the real
schema and query code (`docs/COCKROACHDB_REVIEW.md`, 6 real findings, 3 applied). The `ccloud`
CLI was never authenticated and the Managed MCP Server was never configured — both gated on
cloud-account access that didn't land during this build. The hackathon's own eligibility floor
is ≥2 tools, which this clears.

**"Is that Claude reasoning, or something else?"**
In this local demo, it's a deterministic fake client (`agent/fake_client.py`) with the
identical tool-calling contract as the real Bedrock Converse client — same tool schemas, same
state machine, no network calls. Anthropic model access on the AWS account used for this build
was pending an approval form for the whole build window; Bedrock Titan embeddings (used for
every real embedding you just saw) were unaffected and are live-verified. If asked to compare:
the vector recall, the similarity score, the `EXPLAIN` plan, and the resumability test are all
real regardless of which LLM client drives the tool calls — only the reasoning text would
differ with live Claude.

**"How do I know memory is actually helping, not just that it's calling a tool?"**
That's what `make baseline` (step 5 above) is for — it's a real experimental control.
`agent.loop.run_agent_loop` takes a `tool_names` parameter that actually narrows what's offered
to the model; the no-memory arm's `toolConfig` genuinely lacks `search_memory`'s schema. It's
not "the fake client chooses not to call it" — that distinction is tested directly
(`tests/integration/test_agent_loop_robustness.py`).

**"What happens if the agent crashes mid-triage in production?"**
Covered by a second, later robustness review (`SECURITY.md` §8): a non-lease exception used to
leave a run wedged in `running` forever. That's fixed — every step is now exception-guarded,
there's a DLQ + CloudWatch alarm on the agent Lambda, and an EventBridge-scheduled sweeper
reclaims a run whose container died with no Python exception at all (an OOM kill, a hard
timeout). There's also a human escape hatch (`POST /incidents/{id}/abandon`) for the case where
a person, not the system, needs to close out a triage nobody is finishing.

**"Is this secure enough to actually run publicly?"**
It's a deliberate public-hackathon-demo posture, documented as such: a shared, browser-shipped
API key (by design, bounded by a daily invocation ceiling before any Bedrock spend), 0 Critical
and 0 open High findings in code. One HIGH finding remains open and is explicitly a deploy-gate,
not a code gap: the least-privilege CockroachDB SQL user is scripted (`infra/grants.sql`) but
not yet applied, because there's no live cluster yet to apply it to. Full STRIDE writeup in
`SECURITY.md`.

**"What's the test coverage / CI story?"**
348 tests passing, 89.60% coverage against an 80% gate, plus a `web` job (tsc/oxlint/vitest/
build) and 18 Playwright e2e tests. All 7 CI jobs (`lint`, `unit`, `integration`, `security`,
`web`, `e2e`, `secrets`) have been re-run locally and are green — there's no git remote yet, so
GitHub Actions itself has never actually run them (`ACCEPTANCE.md` SC-7).

---

## Recovery plan if something misbehaves live

- **Dashboard hangs on the Recalled Memories panel / shows nothing.** Almost certainly
  `VITE_MOCK` reverted to `1` or the dev server is pointed at the wrong port. Fall back to
  Terminal B: re-run `make demo-local` and narrate the terminal output directly (the
  `similarity:` / `recall_latency_ms:` printed lines) instead of the dashboard — the underlying
  proof doesn't depend on the UI rendering correctly.
- **`make baseline` errors or the table looks wrong.** Most likely cause: the schema wasn't
  migrated, or `DATABASE_URL`/`API_KEY` aren't exported in that terminal. Re-run `make migrate`
  first. If there's no time to debug live, skip to the pre-captured comparison table in
  `README.md`'s "Memory vs. no-memory baseline" section and narrate from that instead —
  say plainly that you're showing a previously-captured run, not faking a live one.
  Note: `make demo-local` and `make baseline` seed their own corpora independently — one
  running successfully doesn't guarantee the other's preconditions are met.
- **The resumability test is slow or the terminal isn't responding.** Skip the live run and
  cite the number directly: `tests/integration/test_resumability.py` and
  `tests/integration/test_concurrent_delivery.py` both pass, verified at commit `fffc862`
  (`ACCEPTANCE.md` SC-6) — say you're citing rather than re-running it live to save time, don't
  imply it just ran if it didn't.
- **CockroachDB itself won't start / port conflict.** Check for a stale process on 26257
  (`lsof -i :26257`) before assuming the binary is broken — a leftover node from a previous
  session is the most common cause. If it can't be resolved in under ~30 seconds, pivot
  immediately to the recorded video (`docs/VIDEO_SCRIPT.md`'s output) rather than debugging live
  in front of an audience.
- **A judge asks for a number you don't have memorized.** Say "let me pull that up" and open
  `ACCEPTANCE.md` or `SECURITY.md` directly rather than estimating — every number in this repo's
  docs is sourced from a specific commit and command, and guessing risks contradicting the
  written record.
- **General rule:** if live infrastructure is fighting you, it is always better to say "here's
  what a real run looks like" and show the recorded video or a captured terminal transcript than
  to keep debugging on stage — the whole point of this project's credibility is verified
  numbers, and a visibly broken live demo undercuts that faster than admitting you're falling
  back to a recording.
