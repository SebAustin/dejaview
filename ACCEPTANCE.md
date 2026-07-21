# DejaView — Acceptance Record

Final rollup of the agency's plan → build → verify → deploy-prep → docs pipeline for the
CockroachDB × AWS "Build with Agentic Memory" hackathon submission. Independently re-verified
by the orchestrator (not just taken on a subagent's word) as of this writing.

## Pipeline summary

| Phase | Result |
|---|---|
| Plan loop | **PASS**, 94/100, 2 iterations ([PLAN.md](PLAN.md) revision log) |
| Build & verify loop | **SOLID**, 97/100, 1 iteration (solution-verifier, independently re-run) |
| Security audit | 0 Critical, 0 open High in code; 1 High deploy-gated ([SECURITY.md](SECURITY.md)) |
| CockroachDB expert review | 6 findings (0 Critical/High), 3 applied ([docs/COCKROACHDB_REVIEW.md](docs/COCKROACHDB_REVIEW.md)) |
| Deployment | **Prepared, not executed** — gated on user go-ahead + pending cloud access |
| Docs | Complete (README, ARCHITECTURE, ADRs, DEVPOST, VIDEO_SCRIPT, runbook, API reference) |

25 commits on `main`. No remote configured yet (local-only repo).

## Success criteria (REQUIREMENTS.md)

| SC | Criterion | Verdict | Evidence |
|---|---|---|---|
| SC-1 | Resolve A → fire similar B → agent cites A ≥ threshold | ✅ **PASS** | `tests/e2e/test_demo_scenario.py`, real stack. Live-reproduced twice by the orchestrator via `make demo-local` against a real local cluster: 96.83%/97% similarity, distinct runs, both against real recall (not hardcoded). |
| SC-2 | Vector index used, not full scan | ✅ **PASS** | `tests/integration/test_vector_index.py` asserts `vector search` plan node. Independently re-verified live by both the orchestrator and the CockroachDB Agent Skills review. |
| SC-3 | ≥2 CockroachDB tools evidenced | ✅ **PASS** | Distributed Vector Indexing (production path) + Agent Skills Repo (`docs/COCKROACHDB_REVIEW.md`, substantive, live-verified). `ccloud` CLI and Managed MCP Server not used — honestly reported in README/DEVPOST, not padded. |
| SC-4 | Deployed URL live | ❌ **NOT MET** | Deployment prepared (`infra/template.yaml` validated, `sam build` succeeds) but not executed — gated on user go-ahead and pending CockroachDB Cloud + Bedrock Anthropic access. See "Deferred" below. |
| SC-5 | Lint + tests + coverage gate | ✅ **PASS** | `make ci`: 232 tests, 86.53% coverage (gate 80%), ruff clean, pip-audit clean. Re-run independently by the orchestrator, not just reported. |
| SC-6 | Resumability demonstrated | ✅ **PASS** | `tests/integration/test_resumability.py` (mid-run crash, zero duplicate side-effects) + `test_persist_step.py`'s new lease-fencing test (stale holder rejected after reclaim). Both re-verified passing after the fencing fix. |
| SC-7 | CI green on `main` | ⚠️ **UNVERIFIABLE HERE** | No git remote configured — no GitHub Actions run exists to inspect. `make ci` (the local equivalent of the workflow) is green. |
| SC-8 | License at repo root | ✅ **PASS** | `LICENSE`, MIT, visible at root. |
| SC-9 | README documents tool/service usage | ✅ **PASS** | README.md's checklist tables, corrected to reflect 2-of-4 CockroachDB tools and the current (fixed) security-finding statuses. |

**7 of 9 fully met, 1 not yet met (deployment, user-gated), 1 unverifiable without a remote.**

## What's built and verified (local-first, cloud-deployable)

- Full memory layer (7 tables, vector index, transactional retry, idempotency keys) against a
  real local CockroachDB — 232 tests, 86.53% coverage.
- Step-checkpointed, lease-fenced, resumable Bedrock Converse agent loop — kill/resume and
  concurrent-delivery correctness both proven under real fault injection, not just happy-path.
- Ingest/read/action API, chaos simulator, seed corpus, and the exact SC-1 demo scenario,
  reproduced live twice by the orchestrator against a real local stack (dashboard included).
- STRIDE threat model + code review (0 Critical/High open) plus a separate CockroachDB-specific
  schema/transaction review that found and fixed 3 more issues.
- Full AWS deployment artifacts prepared and validated (SAM template, least-privilege IAM, S3+
  CloudFront with security headers, Budgets alarm, least-privilege CRDB grants script) — a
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
5. **Minor, lower-priority items** (all documented, none blocking): `web/`'s vitest suite not
   yet wired into CI; `npm audit`/secret-scanning not yet in CI (SECURITY.md F5, partial);
   unbounded ingest `metadata` size (F6); `CORS_ALLOWED_ORIGIN` default `*` needs tightening at
   deploy (F4); a memory-vs-no-memory baseline comparison designed but not automated.

## Build log (headline commands, all independently re-run by the orchestrator)

```
$ make ci
232 passed in 118.98s, 86.53% coverage (gate 80%)
ruff check: All checks passed!
pip-audit: No known vulnerabilities found

$ cd web && npx tsc -b --noEmit && npm run lint && npm run test && npm run build
tsc: clean | oxlint: 0 errors | vitest: 34 passed (8 files) | build: 87.0kB gz

$ make demo-local   (against a real local CockroachDB, run twice on separate clusters)
similarity: 0.9683 / 0.97, recall_latency_ms: 3.089 / 3.259, final state: awaiting_human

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
