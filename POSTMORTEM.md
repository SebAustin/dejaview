# DejaView — Post-Mortem

**Project:** DejaView (CockroachDB × AWS "Build with Agentic Memory" hackathon submission)
**Pipeline:** requirements-analyst → architect/plan-critic loop → parallel builders → robustness/
security/solution-verifier → fde deploy-prep → doc-writer → orchestrator acceptance
**Date:** 2026-07-21 · **Method:** `postmortem` skill, blameless, evidence from `PLAN.md`
(Revision log), `ACCEPTANCE.md`, `SECURITY.md`, `docs/COCKROACHDB_REVIEW.md`, `docs/DEVPOST.md`,
and `git log`/`git show` against the actual 25-commit history.

---

## 1. Summary metrics

| Metric | Result |
|---|---|
| Plan loop | 2 iterations, 78/100 → 94/100 (`PLAN.md` Revision log v1.2) |
| Build & verify loop | SOLID on iteration 1, 97/100 (`solution-verifier`, independently re-run by the orchestrator) — but see §3.4: a demo-blocking bug was found by live testing *after* this SOLID verdict |
| Security audit (STRIDE) | 0 Critical, 1 High, 3 Medium, 3 Low (7 total). F1 (TLS) and F3 (prompt injection) fixed same day; F5 (CI scan) partially fixed; F2 (least-priv SQL user) prepared, not applied (blocked on cloud access) |
| CockroachDB expert review (separate pass) | 6 findings, 0 Critical/High, 3 applied (missing index, statement/idle timeouts, lease fencing) |
| Tests | 232 passing, 86.53% coverage (gate 80%); web: 34 passing, tsc/lint clean |
| Success criteria | 7 of 9 fully met; 1 not met (SC-4, deploy — user-gated); 1 unverifiable locally (SC-7, CI — no git remote) |
| Commits | 25, all on `main`, no remote configured |

---

## 2. Timeline (from `git log`, condensed)

1. **Scaffold → M1 (memory layer)** — schema, connection/retry, transactional stores, unit+integration tests against a real local CockroachDB.
2. **M4 (dashboard) built ahead of M3 (API)** — `17375b6` (dashboard, 11:12) landed *before* `6b6e170` (ingest/read/action API, 11:46). The frontend built against a **mock client** and its own inferred contract for at least one endpoint (`/apply-fix` — see `web/src/lib/api/types.ts:176`, explicitly commented "speculative ... endpoint name").
3. **M2/M3 (agent loop + API) + tests**, then a same-morning reconciliation fix (`77cac03`, "deep-link 404 handling, row click targets, id truncation") right after the backend landed — consistent with the frontend/backend contract mismatch being caught and relayed through the orchestrator.
4. **Security STRIDE pass** (`792dab0`, mid-day) — 0C/1H/3M/3L found.
5. **M5 (chaos simulator, seed corpus, SC-1 E2E demo scenario)** — `7228b6b`, 17:18. Per the orchestrator's account, this dispatch died mid-work on a session limit; the work was complete but uncommitted. The orchestrator independently re-verified (`make ci`, live `make demo-local`) before trusting and committing it.
6. **~2 hours later**, a burst of fixes lands together: `62d0baa` (wire real `recall_latency_ms` into the incident detail response — the live-testing bug fix), plus four security fixes (`6f252f2` F1 TLS, `2fbc794` F2 grants script, `e1d2b52` F3 prompt injection, `7bd65ea` F5 pip-audit). This is the point the dashboard's Recalled Memories panel was found to hang against the **real** API because `recall_latency_ms` was always `null` — invisible to 232 passing tests, clean lint, and a green frontend suite, because none of them exercised the real frontend against the real backend.
7. **Next morning**: SAM deploy prep (`a174223`), then the full **docs commit** (`ff3b42d` — README, ARCHITECTURE, ADRs, runbook, DEVPOST, video script, and the SECURITY.md status update marking F1/F3 fixed).
8. **Immediately after docs**, three more fixes land — `f0d8dde` (missing index), `d486f03` (statement/idle timeouts), `515b5f3` (lease fencing) — which are exactly the three CockroachDB-review findings the team chose to apply. These landed **after** the docs commit and were never folded back into `SECURITY.md`.
9. **Final commit**: `ACCEPTANCE.md` (`23fcc5f`), independently re-verified rollup.

---

## 3. What went well

### 3.1 The plan loop worked exactly as designed
The architect's v1 plan hedged an unverified vector-index DDL assumption ("flagged as a probe")
and omitted the FR-7 idempotency key. `plan-critic` caught both (and 5 more) at 78/100 —
below the 90 gate — and returned specific, quotable defects. The architect actually ran the
probe (documented in v1.2: default index = L2 = full scan; the correct opclass; the background
job fence) and closed the idempotency gap with a real schema key. One REVISE round, cheap, and
the plan came back to 94/100. This is not a gap: `plan-rubric` already caps Feasibility at 3 for
an unprobed, cheaply-checkable live dependency, and `architect`'s prompt already requires a
"Live-environment probe" section — the guardrail fired and the loop did its job in one round.
The only residual lesson (§4.1) is that the *first* pass produced a hedge ("flagged as a probe")
instead of an actual probe — worth a small, concrete example added to the skill, not a new rule.

### 3.2 Parallel builders and the disjoint-file-boundary rule
Backend (M1–M3, then M5) and frontend (M4) ran in parallel under the existing rule (disjoint
paths, single git owner). No file-boundary or commit-ownership violations found in the diffs.
The cost was a genuine contract mismatch (§4.2), not a process violation — the *rule that was
enforced* worked; the rule *that was missing* (freeze the interface before dispatch) is the gap.

### 3.3 Recovering from a dead subagent dispatch and from classifier downtime
Two related incidents, one right pattern:
- A builder dispatch died mid-M5 on a session limit with its work complete-and-uncommitted.
  The orchestrator did not assume failure and rebuild, nor did it assume success and commit
  blindly — it re-ran `make ci` and a live `make demo-local` against the actual working tree
  before trusting and committing the work.
- Two subagent dispatches completed while the safety classifier was down, self-flagging
  "verify before acting." The orchestrator independently re-verified both (git diff scope,
  re-ran `make ci`, re-ran the specific new test) before trusting them, rather than taking the
  self-report at face value.
Both are the same generalizable move: when a dispatch's own completion signal is unreliable —
crashed, hit a limit, or ran under a degraded safety layer — treat "done" as unverified until
the actual gate (build, tests, live demo) is independently re-run. This already matches the
spirit of `agency-orchestration`'s existing "Delegation-degraded fallback" clause (written for
launcher outages); it just doesn't yet name these two trigger conditions explicitly (§5, P5).

### 3.4 Live browser testing caught what 227 green tests could not
`recall_latency_ms` was hardcoded to `None` in the API response; every unit, integration, and
frontend test either didn't touch that field or was satisfied by `null` being a legally-typed
value. Nothing in the test suite exercised the *real* frontend against the *real* backend end to
end. It took the orchestrator actually opening the dashboard against a live API for the bug
(an infinite-hang panel) to surface. The fix (`62d0baa`) shipped with new regression tests
(`test_recall_latency_ms_is_a_positive_number_after_a_run_calls_search_memory`, etc.) — the gap
is now closed for this project, but the *mechanism that would catch the next one* isn't yet a
required gate (§5, P1).

### 3.5 Doc-writer's honesty check
`docs/DEVPOST.md` explicitly says `ccloud` CLI and the Managed MCP Server were **not used**,
rather than padding the "4 CockroachDB tools" claim from the original plan. That refusal to
overclaim is what made the eligibility gap fixable before submission — the CockroachDB Agent
Skills review was commissioned specifically to close it with a second, genuinely-used tool.

---

## 4. What was hard, and root causes

### 4.1 Plan loop caught a real defect, but the first draft hedged instead of probing
**What happened:** v1 of `PLAN.md` wrote "vector-index DDL flagged as a probe" instead of
running the probe. `plan-critic` correctly flagged this (D1) and the architect then actually
ran it in v1.2.
**Root cause:** no failure in mechanism — the rubric and the loop caught it in one cheap round.
The only soft gap: the architect's own first pass produced hedge language ("flagged as a probe")
that reads like a completed action but isn't one.
**Classification:** generalizable, but low-severity — a documentation/example gap, not a process
gap. See P4 (optional).

### 4.2 Parallel builders needed a mid-build reconciliation
**What happened:** the frontend (M4) landed before the backend's API (M3) existed, so it built
against a self-inferred contract for at least the `/apply-fix` action (confirmed in code: `web/
src/lib/api/types.ts:176`, "speculative ... endpoint name"). When the real API landed, an
apply-fix endpoint reconciliation had to be relayed through the orchestrator.
**Root cause:** the existing parallel-builders rule (disjoint file boundaries, named owner for
*shared* files) assumes the shared interface already exists as a concrete artifact. Here, the
interface itself didn't exist yet at dispatch time — both builders were racing toward it, one by
inference. The rule that would have prevented this (freeze a minimal contract stub before
dispatch, so neither side infers) is missing.
**Classification:** generalizable. See P6.

### 4.3 A demo-blocking bug survived a 97/100 SOLID verdict
**What happened:** `solution-verifier` scored the built solution SOLID at 97/100 — before the
`recall_latency_ms` bug was found. Every gate the rubric checks (build, tests, lint, security,
success criteria) was green because none of them exercised the real frontend against the real
backend; the mock frontend client and the isolated backend tests each looked correct in
isolation.
**Root cause:** `solution-rubric`/`solution-verifier` do not require an integrated,
real-frontend-against-real-backend smoke test for UI projects. The orchestrator's own later
initiative (live `make demo-local` testing) is what caught it — a good instinct, but not yet a
required gate, so it's not guaranteed to happen on the next project.
**Classification:** generalizable, and the highest-severity lesson from this project (a SOLID
verdict contained a demo-blocking bug). See P1.

### 4.4 The hackathon eligibility floor was tracked, but its live status wasn't gated through the build
**What happened:** `REQUIREMENTS.md` (SC-3) and `PLAN.md` §6 *did* capture the CockroachDB
tool-count requirement at intake, including an explicit "minimum bar is 2 of 4" fallback
identifying which 2 tools were safest (vector index + `ccloud` CLI). But `ccloud auth login` was
never completed (blocked on cloud access), and nothing re-checked "are we still at ≥2 genuinely
used?" as a running gate through the build/verify loop the way SC-1/SC-2/SC-5/SC-6 were. The gap
(1-of-4, later 1-of-2-planned) was only caught at the very end, by `doc-writer`'s honesty check
while writing the tool-usage checklist — and closed just in time with a substitute tool
(CockroachDB Agent Skills review).
**Root cause:** intake correctly captured the *requirement*; the loop didn't carry it forward as
a *tracked, re-verified gate* the way functional success criteria are — it was implicitly
deferred to the docs stage, where it happened to be caught.
**Classification:** generalizable, refine (not "add capture at intake" — that already exists).
See P3.

### 4.5 SECURITY.md and DEVPOST.md went stale mid-flight
**What happened:** the docs commit (`ff3b42d`) landed *after* the STRIDE fixes (F1/F3, same
day) and correctly reflects them — but *before* three more fixes that landed the next morning
(`f0d8dde` missing index, `d486f03` statement timeout, `515b5f3` lease fencing — exactly the 3
CockroachDB-review findings chosen for remediation). `SECURITY.md` at `HEAD` still reads:
*"remediation of the 3 worth fixing before demo is tracked separately, not yet applied as of
this writing"* — which is now false; all 3 were applied 3 commits later and never folded back.
**Root cause:** docs were dispatched once, mid-flight, while a second and later expert-review
pass (the CockroachDB-specific review, itself a late addition triggered by the eligibility gap
in §4.4) was still producing fixes. Reordering the *standard* workflow wouldn't fully have
prevented this, because the CockroachDB review wasn't in the original sequence at all — it was
added later as a consequence of §4.4. What's missing is a final freshness sweep, done once,
right before `ACCEPTANCE.md` is finalized, regardless of how many extra review passes happened
in between.
**Classification:** generalizable. See P2.

---

## 5. Root-cause → lesson map

| # | Issue | Root cause | Severity | Proposal |
|---|---|---|---|---|
| 1 | SOLID verdict (97/100) shipped with a demo-blocking bug | No required integrated real-FE-vs-real-BE smoke test | High | P1 |
| 2 | SECURITY.md claimed an unfixed finding 3 commits after it was fixed | No final docs-freshness gate before acceptance | Medium-High | P2 |
| 3 | Eligibility floor (≥2 tools) not tracked as a running gate through build/verify | Intake capture ≠ carried-forward tracking | Medium | P3 |
| 4 | v1 plan hedged a probe instead of running it (caught 1 round later anyway) | Example/Gotcha gap, not a process gap | Low | P4 (optional) |
| 5 | Dead dispatch (session limit) + classifier-down dispatches both handled correctly, but ad hoc | Existing "delegation-degraded" guardrail doesn't name these triggers | Medium | P5 |
| 6 | Frontend inferred an API contract the backend hadn't built yet | Parallel-builders rule assumes the shared interface already exists | Medium | P6 |
| 7 | Late tool-usage gap only caught by doc-writer's honesty check | Worked, but relies on one role's discipline rather than a required check | Low (reinforce, don't fix) | P7 |

---

## 6. Project-specific notes (not generalized)

- The CockroachDB vector-index opclass gotcha (`vector_l2_ops` default vs. required
  `vector_cosine_ops`, async background-job build) is real and non-obvious, but it's
  CockroachDB-specific domain knowledge, not a generic agency-process lesson. It's already
  correctly captured in `docs/COCKROACHDB_REVIEW.md` and `PLAN.md` §3.1/§11 for this project and
  any future CockroachDB project in this codebase family.
- `ccloud auth login` and Bedrock Anthropic model access were both blocked on external
  account/cloud actions outside the agency's control (console forms, pending host); this is a
  project-specific dependency-availability issue, not a process failure.
- The lease-fencing gap found by the CockroachDB review (`agent/persist.py`) and fixed in
  `515b5f3` is a project-specific correctness fix; useful as an interesting example but not
  proposed as a new generic rule since it's already caught by "the gate is run, not claimed"
  discipline applied by that specific expert review.

---

## 7. Bottom line

The plan loop, the parallel-builder file-boundary rule, and the "independently re-verify before
trusting" instinct all worked as designed and caught real defects cheaply. The two costliest
gaps were: (1) no required integration smoke test between a real frontend and a real backend,
which let a demo-blocking bug hide behind a 97/100 SOLID verdict, and (2) no final
docs-freshness sweep, which let `SECURITY.md` go stale by exactly the fixes that mattered most.
Both are closed with additive, evidence-backed proposals in `SKILL-UPDATES.md`, gated on
explicit approval before anything is applied.
