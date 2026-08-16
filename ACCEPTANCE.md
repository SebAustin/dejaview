# DejaView — Acceptance Record

Final rollup of the agency's plan → build → verify → deploy-prep → docs pipeline for the
CockroachDB × AWS "Build with Agentic Memory" hackathon submission. Independently re-verified
by the orchestrator (not just taken on a subagent's word) as of this writing.

## Pipeline summary

| Phase | Result |
|---|---|
| Plan loop | **PASS**, 94/100, 2 iterations ([PLAN.md](PLAN.md) revision log) |
| Build & verify loop | **SOLID**, 97/100 (initial build) — but see the two later FIX rounds below; that verdict did not hold up |
| Review & enhance pass | 7 verifier rounds: **67** → **81** → **85** → **83** → **89** → **83** → **87**. The initial 97/100 SOLID was later shown to contain a demo-blocking bug, and a later round found an unclosed CRITICAL whose fix had been asserted in docs but never implemented. Round 4 *dipped* because it found a worse instance of an already-"fixed" responsive defect (the board, not just the action bar) plus four documentation errors made by the orchestrator itself. By round 5 no functional or security defect remained; the residue was gate coverage and doc accuracy. **Every one of these was caught by re-verification or live browser testing — none by the passing test suite.** |
| Security audit (STRIDE) | 0 Critical, 0 open High in code; 1 High deploy-gated (F2, [SECURITY.md](SECURITY.md)) |
| Robustness review (2nd pass) | 1 Critical + 4 High + 4 Medium + 1 Low — **all found and fixed** ([SECURITY.md §8](SECURITY.md)) |
| CockroachDB expert review | 6 findings (0 Critical/High), 3 applied ([docs/COCKROACHDB_REVIEW.md](docs/COCKROACHDB_REVIEW.md)) |
| Deployment | **Dashboard live** at https://dyiwxvgdxjec3.cloudfront.net (demo mode, S3+CloudFront). Full stack prepared and validated, not deployed — pending cluster + Bedrock access |
| Docs | Complete (README, ARCHITECTURE, ADRs, DEVPOST, VIDEO_SCRIPT, runbook, API reference, SECURITY) |

At commit `fffc862`: **26** on `main`, **47** on the `enhance/review-pass` branch, **73**
total — `git rev-list --count main` / `main..fffc862` / `fffc862`. Earlier revisions of this
line were wrong at their own stamped commit for four consecutive rounds (each time because it
was measured before later commits landed), so re-derive rather than trusting it once the branch
moves. No remote configured yet (local-only repo).

## Success criteria (REQUIREMENTS.md)

| SC | Criterion | Verdict | Evidence |
|---|---|---|---|
| SC-1 | Resolve A → fire similar B → agent cites A ≥ threshold | ✅ **PASS** | `tests/e2e/test_demo_scenario.py`, real stack. Live-reproduced twice by the orchestrator via `make demo-local` against a real local cluster: 96.83%/97% similarity, distinct runs, both against real recall (not hardcoded). |
| SC-2 | Vector index used, not full scan | ✅ **PASS** | `tests/integration/test_vector_index.py` asserts `vector search` plan node. Independently re-verified live by both the orchestrator and the CockroachDB Agent Skills review. |
| SC-3 | **All 4** targeted CockroachDB tools evidenced | ❌ **NOT MET (2 of 4)** | Met: Distributed Vector Indexing (production path, `EXPLAIN`-verified) and the Agent Skills Repo (`docs/COCKROACHDB_REVIEW.md`, substantive, live-verified). Not met: `ccloud` CLI (user login never completed) and the Managed MCP Server (never configured). Honestly reported the same way in README/DEVPOST — not padded. **Note:** the hackathon's own eligibility floor is ≥2 tools, which this clears; SC-3 as written in REQUIREMENTS.md set a stricter internal bar of 4, and that bar is not met. |
| SC-4 | Deployed URL live | ⚠️ **PARTIALLY MET** | **Live: https://dyiwxvgdxjec3.cloudfront.net** — the dashboard deployed to S3+CloudFront (stack `dejaview-web`, `infra/web-only.yaml`), verified by the orchestrator: root 200, SPA deep link 200, HSTS/CSP/X-Frame/nosniff/Referrer-Policy present, app renders and the demo story plays. It runs in **demo mode** (in-memory fixtures, visible DEMO badge) — honestly labelled, not fixture data passed off as live. The **full stack** (Lambda + API + a real CockroachDB Cloud cluster) is validated (`sam validate`, `sam build`) but NOT deployed: it needs the cluster connection string and Bedrock Anthropic model access, both still pending. |
| SC-5 | Lint + tests + coverage gate | ✅ **PASS** | `make ci`: 348 tests, 89.60% coverage (gate 80%), ruff clean, pip-audit clean. Re-run independently by the orchestrator, not just reported. |
| SC-6 | Resumability demonstrated | ✅ **PASS** | `tests/integration/test_resumability.py` (mid-run crash, zero duplicate side-effects) + `test_persist_step.py`'s new lease-fencing test (stale holder rejected after reclaim). Both re-verified passing after the fencing fix. |
| SC-7 | CI green on `main` | ❌ **NOT MET** (unobservable) | No git remote exists, so no GitHub Actions run can be inspected — that alone makes this unmeetable here. **All 7 jobs have been re-executed locally and are green**: `lint`, `unit`, `integration`, `security`, `web`, `e2e`, `secrets`, plus `actionlint` clean on the workflow itself. The `secrets` job was genuinely **red** for part of this pass — a false positive (`holder_prefix=f` in a test file, no exposure) that an earlier revision of this row and of SECURITY.md had both claimed "verified green" without ever running gitleaks. It is now fixed and verified by execution at the pinned version: **47 commits scanned, no leaks, exit 0** (and exit 0 over full history too). |
| SC-8 | License at repo root | ✅ **PASS** | `LICENSE`, MIT, visible at root. |
| SC-9 | README documents tool/service usage | ✅ **PASS** | README.md's checklist tables, corrected to reflect 2-of-4 CockroachDB tools and the current (fixed) security-finding statuses. |

**6 of 9 fully met, 1 partially met (SC-4 — dashboard live, full stack not). Not met: SC-3 (2 of 4 CockroachDB tools — clears the hackathon's ≥2
eligibility floor but misses this project's stricter internal bar).
SC-7 is unobservable without a git remote (all 7 jobs verified locally green).**

## What's built and verified (local-first, cloud-deployable)

- Full memory layer (7 tables, vector index, transactional retry, idempotency keys) against a
  real local CockroachDB — 348 tests, 89.60% coverage.
- Step-checkpointed, lease-fenced, resumable Bedrock Converse agent loop — kill/resume and
  concurrent-delivery correctness both proven under real fault injection, not just happy-path.
  A second, later robustness pass closed a class of failure-recovery gaps (a non-lease
  exception could wedge a run in `running` forever; a lease-renewal race; a parallel-tool-use
  event collision; no DLQ on the agent Lambda; no human rescue path) — 1 Critical + 4 High + 4
  Medium + 1 Low, all found and fixed, see [SECURITY.md §8](SECURITY.md).
- Ingest/read/action API, chaos simulator, seed corpus, and the exact SC-1 demo scenario,
  reproduced live twice by the orchestrator against a real local stack (dashboard included).
- **A memory-vs-no-memory baseline comparison is now automated** (`chaos/baseline.py`,
  `make baseline`) — PLAN.md §12 designed this comparison but it was listed as deferred in an
  earlier version of this record; it is no longer deferred. It runs the exact same incident
  through the real agent loop twice against the same seeded CockroachDB, with `search_memory`
  genuinely withheld from the model's `toolConfig` in the control arm (`agent.loop.run_agent_loop`'s
  new `tool_names` parameter, not just a fake client choosing not to call it — defense in
  depth also rejects a withheld tool the model calls anyway). A real captured run: memory arm
  cites the seeded precedent at **0.9683 similarity** and its remediation quotes the historical
  fix verbatim; the no-memory arm cites nothing and falls back to a generic triage playbook.
  Both arms finalize to `awaiting_human`. `tests/e2e/test_baseline_comparison.py` asserts this
  qualitatively (including that repeated runs against the same, idempotently-reseeded database
  stay stable) as part of the `make ci` coverage gate.
- STRIDE threat model + code review (0 Critical/High open) plus a separate CockroachDB-specific
  schema/transaction review that found and fixed 3 more issues.
- CI now runs the full gate on every push/PR: lint, unit+integration+e2e tests with the 80%
  coverage gate, `pip-audit`, `npm audit --omit=dev`, a pinned `gitleaks` secret scan, and a
  `web` job (`tsc`, `oxlint`, `vitest`, `build`) — closing SECURITY.md F5. The `npm audit` gate
  itself caught a real HIGH finding (`react-router` GHSA-qwww-vcr4-c8h2) during this pass,
  fixed by a dependency bump; `npm audit --omit=dev` now reports 0.
- Full AWS deployment artifacts prepared and validated (SAM template, least-privilege IAM, S3+
  CloudFront with security headers, Budgets alarm, least-privilege CRDB grants script, plus a
  new DLQ + CloudWatch alarm + SNS topic for the agent Lambda's failure destination) — a
  single reviewed command away from live, per [DEPLOYMENT.md](DEPLOYMENT.md).
- Complete documentation set, written and self-corrected for accuracy against actual code state
  (not aspirational).

## Deferred — blocked on the user, tracked explicitly

1. **CockroachDB Cloud connection** — SQL credentials and CA cert are in hand; the cluster
   connection host is still pending. Blocks: applying `infra/grants.sql`, verifying the vector
   index on the real serverless cluster (PLAN.md's M0.5 gate), and any live deploy.
2. **AWS Bedrock Anthropic model access** — blocked account-wide pending the AWS console
   "use case details" form. Titan embeddings are unaffected and fully live-verified throughout.
3. **`ccloud auth login`** — not completed; the `ccloud` CLI tool usage (1 of the 4 targeted
   CockroachDB tools) was not reached in this build, reported honestly rather than padded.
4. **Explicit deploy go-ahead** — `sam deploy` and `infra/deploy_web.sh` create real billable
   AWS resources and were deliberately not run without an explicit user decision, per the
   agency's cost-incurring-action guardrail.
5. **Minor, lower-priority items** (all documented, none blocking): unbounded ingest `metadata`
   size (F6); `CORS_ALLOWED_ORIGIN` default `*` needs tightening at deploy (F4); the
   least-privilege CockroachDB SQL user (F2) is prepared as a script but not yet applied to a
   live cluster (blocked on deferred item 1 above, not a separate gap).

   No longer deferred (fixed in this pass, see SECURITY.md/this record's build log): `web/`'s
   vitest suite is now wired into CI; `npm audit`/secret-scanning are now in CI (SECURITY.md F5
   fully closed); the memory-vs-no-memory baseline comparison is now automated.

## Build log (headline commands, all independently re-run by the orchestrator)

> **Point-in-time measurements, not perpetually-current facts — all measured at commit
> `fffc862`.** Every number below, and every test/coverage/commit count elsewhere in this
> document, comes from that commit. These drifted silently across four consecutive verifier
> rounds because they were written as if always true, and a previous attempt to fix that added
> this warning while pointing at a stamp that didn't exist. Treat any figure here as stale until
> re-derived with `make ci`, `cd web && npm run test`, and `git rev-list --count`.

```
$ git rev-parse --short HEAD
fffc862          # 26 on main + 47 on enhance/review-pass = 73 total

$ make ci
348 passed, 89.60% coverage (gate 80%)
ruff check: All checks passed!
ruff format --check: 104 files already formatted
pip-audit: No known vulnerabilities found

$ cd web && npm ci && npx tsc -b --noEmit && npm run lint && npm run test && npm run build && npm audit --omit=dev
tsc: clean (now includes web/e2e via tsconfig.e2e.json) | oxlint: 0 errors, 3 pre-existing warnings
vitest: 119 passed (13 files) | build: 87.82kB gz JS / 27.51kB gz CSS
npm audit --omit=dev: found 0 vulnerabilities

$ cd web && npm run test:e2e   (real Chromium, VITE_MOCK=1 production build; gated in CI)
18 passed — responsive breakpoints + a11y regression suite

$ make demo-local   (against a real local CockroachDB, run twice on separate clusters)
similarity: 0.9683 / 0.97, recall_latency_ms: 3.089 / 3.259, final state: awaiting_human

$ make baseline   (against a real local CockroachDB, deterministic fake LLM clients)
memory arm:     cited=yes  top_similarity=0.9683  search_memory_called=yes  steps=4  tokens=400/200
no_memory arm:  cited=no   top_similarity=n/a      search_memory_called=no   steps=3  tokens=300/150
both arms finalize to: awaiting_human

$ sam validate --lint -t infra/template.yaml --region us-east-1
valid

$ sam build -t infra/template.yaml --region us-east-1
Build Succeeded (real manylinux2014_x86_64/cp313 wheels, not macOS-native)
```

## Recommended next steps, in order

1. Complete the 3 pending user actions (CockroachDB Cloud connection, Bedrock Anthropic access,
   `ccloud login`).
2. Apply `infra/grants.sql` against the real cluster; re-run the SC-2 `EXPLAIN` gate on it.
3. Give the explicit go-ahead for `sam deploy`, then `infra/deploy_web.sh`.
4. Run the post-deploy smoke-test checklist in [DEPLOYMENT.md](DEPLOYMENT.md).
5. Fill in the repo/demo/video URL placeholders in `docs/DEVPOST.md` and submit.
6. Record the demo video per `docs/VIDEO_SCRIPT.md`.
