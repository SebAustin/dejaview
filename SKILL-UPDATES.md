# SKILL-UPDATES.md — proposals from the DejaView retrospective

Status: **PROPOSED — none applied.** Every item below requires the user's explicit approval
before anything is written to a shared skill/agent file. If approved, changes land on
`skill-updates/dejaview-2026-07-21` in the canonical agency repo
(`https://github.com/SebAustin/ai-agency`, single source of truth at
`plugins/ai-project-agency/skills/**` / `plugins/ai-project-agency/agents/**`) and open a PR
against branch-protected `main` per `GOVERNANCE.md` — never a direct merge, never a hand-edit
of a generated port (`cursor/**`, `claude-ai/**`). Each item bumps `version` and adds a
`CHANGELOG.md` entry in the same PR. Nothing here is applied by this retrospective run.

All evidence below is drawn from this project's actual git history, `PLAN.md`, `ACCEPTANCE.md`,
`SECURITY.md`, and `docs/COCKROACHDB_REVIEW.md` — see `POSTMORTEM.md` for the full account.

---

## P1 — Require a real-frontend-against-real-backend smoke test before SOLID (UI projects)

**Verdict: ADOPT.**

**Target:**
- `plugins/ai-project-agency/skills/solution-rubric/SKILL.md` (criterion 2 "Correctness" guidance)
- `plugins/ai-project-agency/agents/solution-verifier.md` (evidence-gathering checklist)

**Evidence:** `solution-verifier` scored DejaView SOLID at 97/100. The dashboard's Recalled
Memories panel hung indefinitely against the real API because `api/incidents.py` hardcoded
`recall_latency_ms: None` — invisible to 232 backend tests, ruff, `pip-audit`, and 34 green
frontend tests (`web`'s vitest suite runs against a **mock** client, per `PLAN.md` §5/M4). Only
the orchestrator's own initiative — opening the dashboard against a real, live local API
(`make demo-local`) — caught it, *after* the SOLID verdict (fixed in `62d0baa`). Nothing in the
rubric or the verifier's checklist required this integration to actually be exercised end to
end before declaring SOLID.

**Exact change:**

In `solution-rubric/SKILL.md`, under "## Criterion guidance", add:

```markdown
- **Real-frontend-against-real-backend, for any project with a UI.** A green frontend test
  suite run against a mock/stub API and a green backend test suite run in isolation do NOT,
  together, prove the two actually work against each other. Before a UI project can score
  above 3 on Correctness, at least one integration smoke test must exercise the real built
  frontend against the real running backend (not a mock client, not a stubbed server) for at
  least one full round trip that touches every field the UI renders — a null/placeholder field
  that only a live call would populate (timing, computed scores, generated ids) is exactly the
  class of bug unit/mocked-integration tests structurally cannot catch.
```

In `solution-verifier.md`, under "Gather evidence", add:

```markdown
- For UI projects: run an integration smoke test with the real built frontend pointed at the
  real running backend (not mocks on either side) and confirm every field the UI renders is
  populated with real data, not a placeholder/null the mock happened to satisfy. Treat "the
  frontend test suite is green" and "the backend test suite is green" as necessary, not
  sufficient, when the two have never actually talked to each other.
```

This tightens the SOLID gate (adds a required check); it does not relax anything.

---

## P2 — Mandatory docs-freshness sweep before `ACCEPTANCE.md` is finalized

**Verdict: ADOPT** (as a final gate, not just a reordering — see reasoning below).

**Target:** `plugins/ai-project-agency/skills/agency-orchestration/SKILL.md`, workflow step 6
("Acceptance").

**Evidence:** `docs/DEVPOST.md`'s honesty check triggered a *second*, later CockroachDB-specific
expert review (`docs/COCKROACHDB_REVIEW.md`), which found and fixed 3 issues (`f0d8dde`,
`d486f03`, `515b5f3`) — all landing **after** the docs commit (`ff3b42d`). `SECURITY.md` at
`HEAD` (§4) still reads *"remediation of the 3 worth fixing before demo is tracked separately,
not yet applied as of this writing"* — false as of the very next commits. Simply moving
doc-writer's dispatch to "after all code-fix dispatches" would not have prevented this, because
the CockroachDB review that produced these 3 fixes wasn't in the original planned sequence at
all — it was added later, itself a consequence of a gap docs surfaced. The structural fix is a
freshness sweep at the one point that's guaranteed to run last: right before `ACCEPTANCE.md` is
written.

**Exact change:** in step 6 ("Acceptance") of `agency-orchestration/SKILL.md`, change:

```markdown
6. **Acceptance.** Output `ACCEPTANCE.md`: pass/fail per success criterion, build log,
   built/deferred/next.
```

to:

```markdown
6. **Acceptance.** Before writing `ACCEPTANCE.md`, run a **docs-freshness sweep**: re-read
   `SECURITY.md`, `README.md`, and any submission-facing doc for status claims ("not yet
   fixed", "pending", "as of this writing", finding IDs marked open) and cross-check each
   against the actual current `HEAD` (`git log` since that doc's last commit). Any claim the
   later commits have made false gets corrected in the same pass — this is required even when
   no code changed since docs were written, and especially when a later review pass (security,
   domain-expert, or otherwise) added fixes after the docs commit. Then output `ACCEPTANCE.md`:
   pass/fail per success criterion, build log, built/deferred/next.
```

This adds a mandatory check; it does not remove or weaken any existing step.

---

## P3 — Track externally-imposed eligibility criteria with the same rigor as functional success criteria, every round

**Verdict: REFINE, not "add capture at intake" as originally framed** — intake capture already
happened and worked; the gap is downstream tracking.

**Target:** `plugins/ai-project-agency/agents/solution-verifier.md`.

**Evidence:** `REQUIREMENTS.md` (SC-3) and `PLAN.md` §6 *already* captured the CockroachDB
tool-count requirement at intake, including an explicit "minimum bar is 2 of 4" fallback with
named tools. This was not a requirements-analyst gap. What was missing: nothing re-verified
"are we still at ≥2 genuinely used?" as a running per-round gate the way SC-1/SC-2/SC-5/SC-6
were tracked through the build/verify loop. `ccloud auth login` silently never completed
(blocked on external cloud access), and the shortfall (1-of-4 realized) was caught only at the
very end by `doc-writer`'s honesty check — a lucky catch, not a guaranteed one, since it depends
entirely on one role's diligence rather than a required check earlier in the loop.

**Exact change:** in `solution-verifier.md`, under "Gather evidence", add:

```markdown
- Check every success criterion, including externally-imposed eligibility/competition
  constraints (e.g. "must use ≥N of M sponsor tools/services", license requirements, submission
  format rules) with the same per-round rigor as functional criteria — do not implicitly defer
  eligibility checks to `doc-writer`. If an eligibility criterion depends on an external action
  that hasn't completed (e.g. a credential/login step blocked on account access), flag it as a
  FIX-loop defect (assign to `fde` or the orchestrator to resolve or find a substitute) rather
  than letting it surface for the first time at the docs stage.
```

---

## P4 — Codify the "hedged probe" failure pattern as a `## Gotchas` example in `architect.md` (optional, low-priority)

**Verdict: ADOPT as low-priority polish** — the underlying mechanism already works (`plan-rubric`
caps Feasibility at 3 for an unprobed dependency; `architect.md` already requires a
"Live-environment probe" section), and it caught this exact case in one cheap REVISE round. No
new rule needed. This is documentation reinforcement, not a process fix.

**Target:** `plugins/ai-project-agency/agents/architect.md` — append a `## Gotchas` section
(none currently exists in this file).

**Evidence:** `PLAN.md` v1 wrote "vector-index DDL flagged as a probe" — hedge language that
reads like a completed action but wasn't one. `plan-critic` correctly caught it (D1, 78/100)
and the architect then actually ran the probe in v1.2, recording concrete findings (default
index = L2 = full scan; `vector_cosine_ops` opclass required; async background-job build must
be fenced). One iteration, low cost — but a first-pass hedge is exactly the anti-pattern the
"Live-environment probe" instruction exists to prevent.

**Exact change:** append to `architect.md`:

```markdown
## Gotchas
- Writing "flagged as a probe" or "TODO: verify against the live service" in the plan is not
  the same as running the probe, and reads to a skeptical reviewer as an unaddressed
  Feasibility gap (caps the score at 3 under `plan-rubric`). If a live-dependency probe is
  planned but not yet run, either run it before submitting the plan, or state explicitly in the
  plan that it is deliberately deferred and why — don't phrase a deferred action as if it were
  already a finding.
```

---

## P5 — Generalize "independently re-verify" to name two encountered trigger conditions: dead dispatch and classifier-down completion

**Verdict: ADOPT.**

**Target:** `plugins/ai-project-agency/skills/agency-orchestration/SKILL.md`, the "Delegation-degraded
fallback" paragraph (currently written only for "subagent launcher unavailable").

**Evidence:** Two distinct incidents this project, same correct response pattern both times:
1. A builder dispatch for M5 died mid-work on a session/turn limit; its work was complete but
   uncommitted. The orchestrator independently re-ran `make ci` and a live `make demo-local`
   against the actual working tree before trusting and committing it — rather than assuming
   failure and rebuilding, or assuming success and committing blindly.
2. Two subagent dispatches completed while the safety classifier was down, self-flagging
   "verify before acting." The orchestrator independently re-verified both (git diff scope,
   re-ran `make ci`, re-ran the specific new test) before trusting them.

The existing "Delegation-degraded fallback" clause already establishes this exact posture for
one trigger (launcher outage: independent verification roles stay non-skippable). It doesn't
yet name these two other real, encountered conditions, so the next orchestrator has to
improvise the same correct call from first principles instead of following a named pattern.

**Exact change:** in `agency-orchestration/SKILL.md`, expand:

```markdown
**Delegation-degraded fallback.** If the subagent launcher is unavailable (infrastructure
outage), the orchestrator may build inline to keep momentum, but the independent verification
roles (`plan-critic`, `solution-verifier`, `security-auditor`) are **non-skippable**: retry
their dispatch until infrastructure recovers, or hold the SOLID verdict until an independent
pass has run. Inline building without independent verification never qualifies as done.
```

to:

```markdown
**Delegation-degraded fallback.** If the subagent launcher is unavailable (infrastructure
outage), the orchestrator may build inline to keep momentum, but the independent verification
roles (`plan-critic`, `solution-verifier`, `security-auditor`) are **non-skippable**: retry
their dispatch until infrastructure recovers, or hold the SOLID verdict until an independent
pass has run. Inline building without independent verification never qualifies as done.

This same posture applies whenever a dispatch's own completion signal is unreliable or
missing — treat "done" as unverified until you independently re-run the actual gate:
- **A dispatch dies mid-task** (session/turn limit, crash) but leaves uncommitted working-tree
  changes. Don't assume failure and silently redo the work from scratch, and don't assume
  success and commit blindly — inspect the diff, re-run the project's real gate (build/tests,
  and a live smoke test for user-facing changes) against the actual working tree, then decide.
- **A dispatch completes while a safety/moderation layer (e.g. the safety classifier) was
  unavailable**, even if it self-flags "verify before acting." Independently re-verify before
  trusting: check the diff stays within the dispatched scope, re-run the full gate, and re-run
  any specific new test the dispatch claims to have added.
```

---

## P6 — Freeze a shared interface contract before dispatching parallel builders on either side of it

**Verdict: ADOPT.**

**Target:** `plugins/ai-project-agency/skills/agency-orchestration/reference.md`, "Parallel
builders — full rules" section.

**Evidence:** M4 (frontend dashboard) landed (`17375b6`, 11:12) before M3 (the ingest/read/action
API, `6b6e170`, 11:46) existed. The frontend built against its own inferred contract for at
least the apply-fix action — confirmed in the shipped code's own comment:
`web/src/lib/api/types.ts:176`, *"speculative `/apply-fix` endpoint name"*. When the real API
landed, reconciling the guessed shape against the real one had to be relayed through the
orchestrator mid-build. The existing rule ("name the owner of any shared/interface file... one
builder edits it, the other consumes it") assumes the interface already exists as a concrete
artifact at dispatch time; here it didn't yet exist on either side, so both builders were racing
toward it and one guessed.

**Exact change:** in `reference.md`, extend the "Parallel builders — full rules" bullet list:

```markdown
- **Disjoint file boundaries.** Each builder owns an explicit, non-overlapping set of paths.
  Name the owner of any shared/interface file (e.g. a grader or schema both touch) — exactly
  one builder edits it; the other consumes it.
```

to add a new bullet immediately after it:

```markdown
- **Freeze the contract before dispatch, not mid-build.** If the parallel milestones share an
  API/data contract that doesn't exist yet at dispatch time (e.g. a frontend milestone and the
  backend milestone it will call), write a minimal interface stub first — endpoint
  shapes/request-response schema, even a few lines — as a concrete, named-owner artifact both
  builders read. Neither builder infers the other side's not-yet-built contract from
  assumption; if the stub needs to change once the real implementation lands, that's a
  single explicit reconciliation step, not a guess baked into a parallel wave.
```

---

## P7 — Reinforce doc-writer's honesty check: never claim usage of a tool/service that wasn't actually exercised

**Verdict: ADOPT** (reinforce a pattern that already worked once — don't leave it to individual
judgment on the next project).

**Target:** `plugins/ai-project-agency/agents/doc-writer.md`.

**Evidence:** `docs/DEVPOST.md` explicitly states `ccloud` CLI and the Managed MCP Server were
**not used**, rather than padding the plan's original "target all 4 CockroachDB tools" claim.
That refusal to overclaim is what made the 1-of-4 eligibility gap fixable before submission —
it triggered the CockroachDB Agent Skills review that closed the gap with a second, genuinely-
used tool (`docs/COCKROACHDB_REVIEW.md`). This worked because of a specific instinct
(`doc-writer` treating "was this actually used" as a fact to verify, not a box to check); it is
currently implicit in the more general "verify before you document" bullet, which is phrased
around commands/paths, not usage claims about tools/services/integrations.

**Exact change:** in `doc-writer.md`, extend the existing bullet:

```markdown
- **Verify before you document.** Actually run each command and check each path you put in the
  docs (a quickstart that doesn't run is a bug). Detect the VCS with `git rev-parse` /
  `git status`, not by globbing for a `.git` directory — a worktree or nested checkout will
  fool a Glob-only check.
```

to:

```markdown
- **Verify before you document.** Actually run each command and check each path you put in the
  docs (a quickstart that doesn't run is a bug). Detect the VCS with `git rev-parse` /
  `git status`, not by globbing for a `.git` directory — a worktree or nested checkout will
  fool a Glob-only check.
- **Never claim usage of a tool, service, or integration that wasn't actually exercised** —
  even one the plan originally targeted. Verify tool/service-usage claims (grep the codebase,
  check for the actual config/credential/call) with the same rigor as command and path claims.
  When a targeted tool/service/eligibility requirement was NOT met, say so explicitly and
  prominently (a dedicated "not used" note, not a buried caveat) rather than omitting it or
  softening it — this is what lets the gap get fixed before submission instead of discovered
  after.
```

---

## Summary of verdicts

| # | Proposal | Verdict |
|---|---|---|
| P1 | Required real-FE-vs-real-BE smoke test before SOLID | Adopt |
| P2 | Mandatory docs-freshness sweep before `ACCEPTANCE.md` | Adopt |
| P3 | Track eligibility criteria per-round in `solution-verifier` | Adopt (refined scope) |
| P4 | `architect.md` Gotcha: hedge-vs-probe | Adopt (optional/low-priority) |
| P5 | Name dead-dispatch + classifier-down as independent-re-verify triggers | Adopt |
| P6 | Freeze interface contract before parallel dispatch | Adopt |
| P7 | Doc-writer: never claim unexercised tool usage | Adopt |

No proposal here weakens or removes any existing guardrail, rubric threshold, or the SOLID
gate; all seven either tighten an existing check or name/document a pattern that already
occurred and was already handled correctly, so it recurs by design rather than by luck next
time.

**Awaiting explicit approval before any of P1–P7 is applied.** On approval, I will apply only
the approved items, on a `skill-updates/dejaview-2026-07-21` branch in the canonical
`ai-agency` repo, with the required `version` bump, `CHANGELOG.md` entry, and regenerated ports
in the same PR — never a direct edit to this project's checked-out copies of those files, and
never a merge without a human admin decision.
