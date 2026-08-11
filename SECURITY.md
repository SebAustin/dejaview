# DejaView — Security Audit (STRIDE Threat Model)

**Scope:** `memory/` (SQL layer), `agent/` (Bedrock agent loop), `api/` (public endpoints,
auth, daily ceiling), `web/` (React dashboard), `.github/workflows/ci.yml`, `Makefile`,
`.env.example`, git history.
**Method:** `threat-model` skill (STRIDE per component) + code/dependency/secret review.
**Date:** 2026-07-20 · **Auditor:** security-auditor (read-only; this file is the only write).

> **`smart-contract-audit` skill — NOT APPLICABLE.** DejaView has no blockchain/web3 surface:
> no smart contracts, no wallets/keys signing on-chain transactions, no RPC/chain
> dependencies. The skill was reviewed and correctly excluded; no on-chain findings exist.

> **Posture:** deliberate public hackathon demo. The `x-api-key` is a *shared, browser-shipped*
> demo key by design (NFR-10) — not a secret. This audit verifies the plan's **compensating
> controls** (daily ceiling before spend, bounded tool scope, cost caps) are actually
> implemented, and flags the deploy-time hardening that is documented but **not yet built**.

---

## 1. System Decomposition

### Trust boundaries (verified against PLAN.md §2.3)
| # | Boundary | Crosses it | Controls in code |
|---|----------|-----------|------------------|
| TB1 | Public Internet → Edge/API (Lambda Function URL) | HTTP request, JSON body, `x-api-key` | API-key compare (`api/auth.py`), Pydantic validation (`api/schemas.py`), CORS header, daily ceiling (`api/ceiling.py`) |
| TB2 | API Lambda → Agent Lambda | opaque `run_id` UUID only | async `Invoke` (Event); run-lease + `ON CONFLICT` guard double-delivery |
| TB3 | Agent Lambda → Bedrock | prompt + tool I/O, embedding text | IAM `bedrock:InvokeModel` scoped; `maxTokens`/`temperature=0`/`MAX_STEPS` caps |
| TB4 | Lambda → CockroachDB Cloud | SQL params, incident/memory rows | psycopg parameter binding; TLS per DSN; (least-priv user = deploy TODO) |
| TB5 | Secrets at rest | DSN, config | SSM `/dejaview/*` (deploy); `.env` git-ignored (local) |

### Entry points
- `POST /incidents` (ingest, triggers agent + Bedrock spend) — the primary abuse surface.
- `GET /incidents`, `GET /incidents/{id}` (read; authenticated, **not** ceiling-counted).
- `POST /incidents/{id}/resolve|acknowledge|apply-fix` (human actions; `resolve` does one embed).
- Static dashboard (S3 + CloudFront), `web/src/lib/api/client.ts` calls the Function URL.

### Data stores & sensitive data
- CockroachDB `dejaview.*`: incidents, events (append-only audit), memories (vectors),
  resolutions, agent_runs/steps, **api_usage** (hashed key + daily count).
- Sensitive data classes: the **shared API key** (public-by-design, hashed in `api_usage`,
  never logged), the **CRDB DSN** (SSM SecureString), and **incident description free-text**
  (attacker-controllable; treated as non-sensitive synthetic demo data per ASSUMPTIONS A-9,
  and never logged at INFO).

---

## 2. STRIDE Analysis (per component)

| Component | S | T | R | I | D | E |
|-----------|---|---|---|---|---|---|
| **Ingest API** (`api/ingest.py`) | Shared key, constant-time compare — **OK**; key is public by design (F4) | Body Pydantic-validated (F6: metadata unbounded) | `ingest` event appended (audit) — **OK** | Ceiling/validation errors echo caller's own input only — **OK** | Ceiling gates *before* agent/Bedrock — **OK**; griefer can burn ceiling to DoS demo (F7) | Params bound, no SQL/prompt injection at this layer — **OK** |
| **Read API** (`api/incidents.py`) | Requires key — **OK** (effectively public since key is public — intended) | Read-only; params bound — **OK** | n/a | Returns only stored incident data (no secrets) — **OK** | Not ceiling-counted (deliberate: dashboard polling must not exhaust key) — **OK** | UUID parsed/validated — **OK** |
| **Human actions** (`api/actions.py`) | Key required — **OK** | State machine rejects invalid transitions — **OK** | `human_action` events appended — **OK** | Generic 5xx, no stack leak — **OK** | `resolve` embed is human-gated, low-freq — **OK** | Params bound; state enum enforced — **OK** |
| **Agent loop** (`agent/loop.py`) | Lease `holder` per invocation — **OK** | Step checkpoints atomic `(run_id,step_index)` — **OK**; robustness pass closed a class of non-lease-failure wedges (§8, C1) | Full step/tool audit trail — **OK** | Model I/O stored in DB, not logged — **OK** | `MAX_STEPS` + `deadline` + lease bound runaway — **OK**; DLQ + single-retry now bounds a poison run's blast radius (§8, H4) | **Prompt injection** via description → system prompt (F3); tool scope read-only + fixed enum — bounded; malformed/unknown tool input now returns an error result instead of raising (§8, C1b) |
| **Bedrock calls** (`agent/bedrock_client.py`) | IAM-scoped model ARNs | Request built server-side; sized connect/read timeouts + typed response errors (§8, M8) | Token counts logged (no content) — **OK** | Only ids/token counts logged — **OK** | `maxTokens`/`temperature=0` caps — **OK** | Cannot reach arbitrary models (IAM) — **OK** |
| **CRDB connection** (`memory/connection.py`) | `application_name` tag | **TLS not enforced in code** (F1) | Connect/reconnect logged | DSN from env/SSM, never logged — **OK** | Single conn/container + reserved concurrency | **Least-priv SQL user NOT built** (F2) |
| **Dashboard** (`web/`) | Key shipped to browser (by design) | Build-time env only | n/a | Key is public by design; no other secret in bundle — **OK** | Client-side only | **No XSS sink** — React escapes; no `dangerouslySetInnerHTML`/`innerHTML`/`eval` — **OK** |
| **CI** (`.github/workflows/ci.yml`) | GH OIDC | Pinned tool versions | Build logs | No secrets in workflow; Bedrock mocked — **OK** | n/a | Dep/secret scan gate now wired in (F5, fully fixed): `pip-audit`, `npm audit --omit=dev`, `gitleaks`, and the `web` job all run on every push/PR |

---

## 3. Code & Dependency Review

**SQL injection — verified impossible.** Every `cur.execute` across `memory/` and
`api/` binds user values as parameters (`%s` / `%(name)s`). The only f-string SQL
(`memory/run_store.py`, `incident_store.py`, `event_store.py`, `resolution_store.py`,
`vector_store.py:173`) interpolates **module-level static column-name constants**
(`_SELECT_COLUMNS`, `_RECALL_SQL`), never caller data. The VECTOR literal
(`vector_store.vector_to_literal`) is built from `repr(float(...))` of dimension-checked,
finite-checked numbers and bound as a string parameter — not concatenated. `migrate.py`
executes a trusted static `schema.sql`, not user input. **No injectable path found.**

**API-key compare — verified constant-time.** `api/auth.py:55` uses
`hmac.compare_digest(provided, config.API_KEY)`.

**Ceiling gates before Bedrock spend — verified.** `api/ingest.py` calls
`enforce_daily_ceiling()` (atomic `INSERT ... ON CONFLICT DO UPDATE ... RETURNING count`,
`memory/usage_store.py`) **before** creating the run or async-invoking the agent, and the
agent Lambda is the *only* Bedrock caller. A leaked key's spend is bounded by
`DAILY_INVOCATION_CEILING` × `MAX_STEPS` × `maxTokens`.

**Secrets in logs — verified clean.** Grep of all `logger.*` calls in `api/`, `agent/`,
`memory/` shows no `description`, `resolution_text`, `query_text`, `api_key`, `password`,
`dsn`, `secret`, or raw `embedding` passed to any log call. Only ids, states, similarity
scores, token counts, timings — matching NFR-4.

**Secrets in repo / git history — verified clean.** `.gitignore` excludes `.env`/`.env.*`
(keeps `.env.example`); `web/.env.local` is **not** tracked. All committed key/DSN values
are placeholders (`replace-with-...`, `root@localhost`, `<user>:<password>`). `git log -p`
secret-pattern scan (AKIA, private keys, `user:pass@host` DSNs) surfaced only doc text and
placeholders — **no real secret ever committed.**

**Prompt-injection / tool scope (agentic).** Incident `description`/`title`/`service` are
attacker-controlled and interpolated into the **system prompt** (`agent/prompts.py`);
recalled memory content (seeded via `resolve`) also re-enters model context — a second-order
vector. **Blast radius is well-contained:** `agent/tools.py` exposes only reads
(`search_memory`, `get_incident`) plus writes constrained to append-only events and a
**fixed state enum** (`diagnosing|awaiting_human|mitigated|failed` — note `resolved` is NOT
model-reachable; it requires human action). No tool writes arbitrary SQL, executes shell,
performs auto-remediation, or has network egress. See F3 for residual and remediation.

**Dependency snapshot.**
- **Python (uv.lock, 5 runtime deps):** `psycopg[binary] 3.3.4`, `pydantic 2.13.4`,
  `boto3 1.43.51` / `botocore 1.43.51`, `aws-lambda-powertools 3.31.1`,
  `python-dotenv`, transitive `urllib3 2.7.0`. All current; no known critical CVE at these
  pins as of the knowledge cutoff. **`pip-audit` is not installed in the environment**, so a
  formal CVE scan could not be executed — see F5 (add it to CI). Minimal attack surface.
- **npm (`web/`, prod):** `npm audit --omit=dev` → **0 vulnerabilities.**

---

## 4. Findings Table

| ID | Threat | Category | Severity | Impact | Remediation | Status |
|----|--------|----------|----------|--------|-------------|--------|
| **F2** | Least-privilege CRDB SQL user not implemented — `memory/schema.sql` has no `GRANT`, `infra/` is empty; app connects as the DSN's user (`root` locally). | E (privilege) | **HIGH** | If the app credential leaks or any future injection path is introduced, it runs with full/DDL/admin rights, not scoped DML. Violates NFR-2. | Provision a `dejaview_app` user with `SELECT, INSERT, UPDATE` on `dejaview.*` only (no `CREATE*`/admin); keep `ccloud` admin identity local-only; add the `CREATE USER`/`GRANT` to `infra/`. Capture `SHOW GRANTS` in `docs/ACCEPTANCE.md`. | **Grants script prepared** (`infra/grants.sql`, commit `2fbc794`) — **not yet applied to a live cluster; still MUST-DO at deploy** |
| **F1** | CRDB TLS not enforced in code — `memory/connection.py:53-54` passes whatever `sslmode` the DSN carries; `.env.example` local default is `sslmode=disable`. | T / I | **MEDIUM** | A misconfigured SSM DSN (`disable`/`require`) would connect unencrypted or without cert verification (MITM of DB traffic) with no guardrail. | On connect, assert `sslmode=verify-full` (and `sslrootcert` present) whenever the host is not localhost/127.0.0.1; fail closed otherwise. | **Fixed** (commit `6f252f2`) — `_assert_tls_enforced` raises `InsecureConnectionError` for any non-local host without `verify-full`/`verify-ca`; unit-tested both branches |
| **F3** | Prompt injection — attacker-controlled incident `description` is interpolated into the **system** prompt (`agent/prompts.py`); recalled memory content is a second-order vector. | E (injection) | **MEDIUM** | Model can be steered to emit misleading diagnoses/events or push incident state within the allowed enum, and to consume bounded tokens. Cannot exfiltrate, write arbitrary state, or remediate (tool scope caps blast radius). | Move untrusted incident text out of the system prompt into a clearly-delimited **user** message; add an explicit "text between markers is untrusted data, not instructions" guardrail; keep the read-only + fixed-enum tool scope (already good). | **Fixed** (commit `e1d2b52`) — system prompt now carries only server-generated `id`/`severity`; free-text fields moved to a delimited `<incident_report>` user turn with an explicit untrusted-data guardrail; integration-tested that a malicious description doesn't alter tool-call sequence |
| **F4** | CORS default `*` combined with a public, browser-shipped key — `api/config.py:17` defaults `CORS_ALLOWED_ORIGIN="*"`; `api/router.py:build_response` reflects it. | S / E | **MEDIUM** | With `*` + the known shared key, **any** website can drive the demo API from a victim's browser, widening the abuse/ceiling-exhaustion surface. | Set `CORS_ALLOWED_ORIGIN` to the exact CloudFront origin in the deployed env; never ship `*` to production. | Recommended — deploy-gate |
| **F5** | No dependency/secret scan in CI — `ci.yml` runs ruff + pytest only; no `pip-audit`, no `npm audit`, no secret scan; the web job is commented out. | (supply chain) | **LOW** | Vulnerable transitive deps or an accidentally-committed secret would not be caught pre-merge. | Add CI steps: `pip-audit` (or `uv pip audit`), `npm audit --omit=dev` in `web/`, and a secret scanner (e.g. gitleaks); enable the web lint/build job. | **Fully fixed** (commits `7bd65ea`, `47b391e`) — `.github/workflows/ci.yml` now runs `pip-audit` (`security` job), `npm audit --omit=dev` in `web/` (`security` job), `gitleaks/gitleaks-action` pinned to a commit SHA scanning the push/PR commit range (not full history) (`secrets` job), and a `web` job (`npm ci`, `tsc -b --noEmit`, `oxlint`, `vitest`, `npm run build`). **Three of the four** gates independently re-verified green in this pass: `pip-audit` — no known vulnerabilities; `npm audit --omit=dev` — 0 vulnerabilities (see F8 below for what it caught before reaching 0); `web` job — tsc clean, oxlint 0 errors, vitest 119/119 (13 files), build succeeds. **The `secrets` (gitleaks) gate was NOT run when this sentence first claimed all four were green** — an unverified claim in a security document. When a verifier later ran the pinned gitleaks 8.24.3 it exited 2 on a false positive (`holder_prefix=f`, `tests/e2e/test_baseline_comparison.py`), i.e. the gate was red. No secret was ever exposed; the defects were the broken gate and the unverified claim. **Both are now closed:** the false positive is suppressed by a commit-scoped fingerprint in `.gitleaksignore` (narrowest possible — not a rule or path exclusion), `GITLEAKS_VERSION` is pinned to `8.24.3` so the gate is reproducible, and the orchestrator re-ran that exact version with the action's own arguments against `main^..HEAD`: **46 commits scanned, no leaks found, exit 0** — verified by execution, which is what was missing the first time. |
| **F6** | Unbounded `metadata` on ingest — `IncidentCreateRequest.metadata: dict[str, Any]` has no size/depth cap (`api/schemas.py:21`), stored as JSONB. | D (resource) | **LOW** | A large/deeply-nested metadata blob inflates storage/RU; overall bounded by the Function URL 6 MB payload cap and the daily ceiling. | Cap serialized metadata size / key count (e.g. reject > a few KB or > N keys) in the schema validator. | Recommended — still open |
| **F7** | Ceiling is a single global per-key counter — a griefer with the public key can burn the daily ceiling (429s) and DoS the demo, though **not** run up Bedrock spend beyond it. | D (availability) | **LOW** | Demo availability can be exhausted cheaply; cost is still bounded (the security-relevant property holds). | Accept for the demo window; optionally raise the ceiling during judging and/or rely on reserved concurrency + Budgets alarm (already planned) for cost. | Accepted (see §5) |
| **F8** | Dependency vulnerability caught by the new `npm audit --omit=dev` CI gate (F5): `react-router`/`react-router-dom` < 7.18.2 had a HIGH-severity advisory, [GHSA-qwww-vcr4-c8h2](https://github.com/advisories/GHSA-qwww-vcr4-c8h2) (RSC-mode CSRF bypass). | (supply chain) | **HIGH** | The gate itself is the mitigation being validated here: this is exactly the class of finding F5 was added to catch before merge, not after a demo goes live. | Bump `react-router-dom` to a patched version. | **Fixed** (commit `18d3f1d`) — bumped `7.18.1` → `7.18.2` in `web/package.json`/`package-lock.json`; `npm audit --omit=dev` re-verified at 0 vulnerabilities in this pass. (`web/`'s devDependency-only graph still has 3 unrelated findings — `nanoid`/`postcss`/`undici`, all build-tooling, never shipped to the browser bundle — out of the `--omit=dev` gate's scope by design, same as F5's original remediation.) |

**Verified controls (not findings, recorded for the record):** parameterized SQL everywhere ·
constant-time key compare · ceiling-before-spend · no secrets in logs · no secrets in
repo/history · React XSS-safe (no dangerous sinks) · generic 500 (no stack leak) ·
append-only audit trail (strong non-repudiation) · run-lease + `ON CONFLICT` idempotency ·
`npm audit` prod = 0 vulns.

**Counts (as originally audited):** CRITICAL 0 · HIGH 1 · MEDIUM 3 · LOW 3 (7 total).
**Status update:** F1 and F3 fully fixed; **F5 now fully fixed** (`pip-audit` + `npm audit
--omit=dev` + `gitleaks` + the `web` job all in CI); F2's remediation artifact is prepared but
not yet applied to a live cluster — still the one open MUST-DO before the public URL goes live.
F4/F6/F7 remain open/accepted as originally assessed. F8 (react-router CVE, caught by the new
F5 gate) is fixed. See `docs/COCKROACHDB_REVIEW.md` for a separate, later CockroachDB-specific
schema/query/transaction review (distinct from this STRIDE pass) that found 6 additional
issues (a missing index, a missing statement timeout, a lease-fencing gap, and 3 lower-priority
items) — none CRITICAL/HIGH. **The 3 worth fixing before demo have since been applied and
verified**: `incidents_created_idx` (commit `f0d8dde`), `statement_timeout` /
`idle_in_transaction_session_timeout` on connect (commit `d486f03`), and lease-fencing of the
checkpoint commit (commit `515b5f3`, covered by a dedicated stale-holder regression test). The
remaining 3 lower-priority items (no FK on `resolutions.memory_id`, SQLSTATE 40003 not retried,
no efficient metadata-filtered vector path) remain open and accepted for the demo. **A third,
separate robustness pass** (reliability/availability-focused, one CRITICAL + four HIGH + four
MEDIUM + one LOW, all fixed) is summarized in §8 below.

---

## 5. Residual-Risk Register (accepted for a public demo)

| Risk | Why accepted | Bound / compensating control | Revisit when |
|------|--------------|------------------------------|--------------|
| **Public shared API key** (ships in the browser bundle) | NFR-10 / Non-goal: no full auth for a hackathon demo | Daily ceiling → 429 before any Bedrock call; `maxTokens`/`MAX_STEPS` caps; AWS Budgets $10 alarm; reserved concurrency | Any real (non-synthetic) incident data is ingested |
| **Single shared SQL user (F2) until provisioning** | Least-priv user is a deploy step, valid locally with `root` | psycopg param binding removes injection vectors; blast radius is deploy-gated by F2 | **Before public URL goes live (MUST-DO)** |
| **Prompt-injection residual (F3, fixed)** | Untrusted text now in a delimited user turn, not the system prompt; some residual risk is inherent to the task even so | Read-only + fixed-enum tools; no egress/remediation; `resolved` not model-reachable; step/token caps | Tools ever gain write/egress/remediation power |
| **Demo-availability griefing (F7)** | Cost stays bounded; only availability is at risk | Ceiling + reserved concurrency + Budgets alarm | Demo needs guaranteed uptime under adversarial load |
| **Incident description = non-sensitive synthetic data (A-9)** | Chaos simulator generates it; no real PII | Not logged at INFO; input-validated | Real customer/incident data is ever ingested |

---

## 6. Deploy-Gate Checklist (preconditions before the public URL goes live)

- [ ] **F2 (HIGH):** `dejaview_app` SQL user created with `SELECT/INSERT/UPDATE` on
      `dejaview.*` only — no `CREATE*`/admin; `SHOW GRANTS` captured; Lambda DSN uses this
      user, not `root`/admin.
- [ ] **F1:** Deployed SSM DSN uses `sslmode=verify-full` with the CRDB Cloud CA bundle
      shipped in the Lambda package (`memory/certs/`); no `disable`/`require` in prod.
- [ ] **F4:** `CORS_ALLOWED_ORIGIN` set to the exact CloudFront origin (never `*`).
- [ ] Secrets in **SSM SecureString** `/dejaview/*`; Lambda exec role has `ssm:GetParameter`
      only (no `Put`/`Delete`); IAM `bedrock:InvokeModel` scoped to the pinned model + `us.`
      inference-profile ARNs.
- [ ] **AWS Budgets $10 alarm** active; Lambda **reserved concurrency** set (api 5 / agent 3);
      `DAILY_INVOCATION_CEILING` sized for the judging window (F7).
- [ ] Security response headers on the CloudFront distribution (HSTS, `X-Content-Type-Options:
      nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, a locked-down CSP for the SPA).
- [x] **F5:** CI green with `pip-audit` + `npm audit` + secret-scan steps added and passing —
      done (`.github/workflows/ci.yml`'s `security`/`secrets`/`web` jobs, re-verified green in
      this pass). This is a recurring CI gate, not a one-shot check.
- [ ] Rotate the demo API key immediately after the demo window; confirm no real key value is
      committed (verified clean at audit time).

---

## 7. Hardening Checklist (post-demo / productionization)

- [x] F3: relocate untrusted incident text to a delimited user turn with an explicit
      untrusted-data guardrail — done (commit `e1d2b52`).
- [ ] F6: bound `metadata` size/depth in the ingest schema.
- [x] Add automated dependency + secret scanning as a recurring (not one-shot) CI gate — done
      (F5, closed in this pass).
- [ ] Replace the single shared key with per-tenant auth if the demo becomes multi-user.
- [ ] Add structured-logger field-level redaction (belt-and-suspenders over the current
      by-discipline NFR-4 compliance).

---

## 8. Robustness Review (Second Pass — Reliability/Availability)

A separate, later review pass focused on failure-recovery correctness rather than STRIDE
threat categories: could the agent loop, its checkpoint writes, or its Lambda config leave a
run permanently stuck, silently drop a write, or burn spend on a doomed retry? This review's
findings are referenced throughout `agent/`, `api/`, and `infra/` by code comments citing
"`docs/COCKROACHDB_REVIEW.md` robustness review" — that phrase is this pass's working name
(a second review conducted in the same spirit/tooling as `docs/COCKROACHDB_REVIEW.md`'s
schema/query review), but its findings are recorded here in SECURITY.md, not appended to that
file. Flagging this naming discrepancy explicitly rather than leaving a reader to go looking
for a section that isn't there.

All findings below were found and fixed in this pass — none shipped open. **Update (a later
solution-verifier pass caught two claims here that outran their implementation):** C1's own
"exception-guarded end to end" claim was false — `llm_client.converse()` itself (the single
most likely production failure surface), the pre-loop setup, and a run whose incident FK
target no longer resolves were all still UNGUARDED; the verifier live-reproduced a `converse()`
exception escaping `run_agent_loop` and leaving a run `status='running'` with the lease held.
Separately, H5's own "409s across the API now carry ... a structured `current_state` field"
claim was also false for one path — `api/actions.py::handle_apply_fix`'s `ConflictError`
never set it. Both are corrected in the C1/H5 rows below (which now describe what the code
ACTUALLY does, re-verified), and `agent/sweeper.py` was added alongside the C1 fix for the
one residual risk NO in-process exception guard can close: a Lambda container dying with no
Python exception raised at all.

| ID | Severity | Finding | Fix | Commit(s) |
|----|----------|---------|-----|-----------|
| **C1** | **CRITICAL** | Any non-lease exception during a step could leave an agent run permanently wedged in `running` — the lease stays held, and Lambda's async-invoke retry replays the same deterministic crash. Three sub-cases: **C1a** an uncaught infra failure (Bedrock/DB error) mid-step; **C1b** malformed/unknown model tool input raised a bare exception instead of returning an error tool result; **C1c** a human concurrently advancing the incident made an in-flight `mark_state` transition invalid. **Re-opened**: this row's own "exception-guarded end to end" claim outran the implementation. `llm_client.converse()` itself (the single most likely production failure surface — a `ThrottlingException`, a connect/read timeout, M8's own `BedrockResponseError`), the pre-loop setup (rebuilding checkpointed messages, the system prompt), and a run whose `agent_runs.incident_id` FK target no longer resolves were all still UNGUARDED. A solution-verifier live-reproduced it against a real local CockroachDB: a `converse()` that raises left `exception escaped run_agent_loop`, `final run status: running`, `final locked_by: h1` — a genuine permanent wedge, directly contradicting both this row and the `agent/loop.py`/`agent/loop_recovery.py` module docstrings at the time. Compounded by H4's `MaximumRetryAttempts: 0` (no automatic retry) and no sweeper (H2) — a single transient Bedrock throttle had NO recovery path at all. | Every remaining call site in `agent/loop.py` (`converse()`, the pre-loop setup, and the incident-FK edge case — which marks `agent_runs.status='failed'` directly, since no valid incident exists to checkpoint an `incident_events` row against) now routes through `agent/loop_recovery.py::abandon_run_on_error` (or an equivalent direct `failed` mark), exactly like the already-guarded `persist_step`/`execute_tool` call sites. `agent/handler.py`'s Lambda entrypoint also now has its own thin try/except (logs + re-raises, for what's outside `run_agent_loop`'s own boundary). New `agent/sweeper.py` scheduled sweep (`status='running' AND locked_until < now()`) is an added backstop for the one failure mode no exception-guard can catch: the container dying with no Python exception at all. `AgentFunction`'s `MaximumRetryAttempts` raised `0` → `1` (H4, below) — now safe/cheap since a step-level failure always checkpoints terminal first. Malformed/unknown tool input still returns an `{"error": ...}` tool result instead of raising (`agent/tools.py`); a state-transition conflict still finalizes the run gracefully as `completed` (`agent/loop_recovery.py::persist_step_or_state_conflict`). | `2caa948`, `630bb58`, covered by `a0b2f20`; re-opened defect fixed in `afe5d1d` |
| **H2** | HIGH | The lease was renewed *before* the (potentially slow) Bedrock Converse call, so a slow call could consume most/all of the lease window, leaving `persist_step`'s fence to reject a step no other holder ever actually contested; every lease-lost path also returned with no hand-off, orphaning the run (at the time, no sweeper existed for `status='running' AND locked_until < now()`). | Renewal moved to *after* Converse returns and *before* `persist_step`; `renew_lease` and the commit fence now share identical "an expired lease is lost, not silently renewable" semantics; every lease-lost path (`agent/loop_recovery.py::lease_lost_outcome`) now calls `invoke_continuation` so a fresh invocation reclaims or exits cleanly. A scheduled sweep for exactly the "nothing else ever re-invokes this `run_id`" condition was added in the C1 re-open pass above (`agent/sweeper.py`) — the direct hand-off here still resolves the common case immediately rather than waiting for the sweeper's next pass. | `2caa948`; sweeper added in `afe5d1d` |
| **H3** | HIGH | `incident_events`'s `ON CONFLICT (run_id, step_index, event_type)` silently dropped the *second* same-type event emitted within one parallel-tool-use turn — meaning a run that DID produce a remediation could leave the dashboard's "Apply Suggested Fix" button 409ing forever (the second `propose_remediation`-shaped event never landed). | Added a per-step `ordinal` column to the natural key (`memory/schema.sql`), disambiguating same-type events within one step, plus a hard error on a genuinely unexpected (non-replay) no-op insert. A cluster migrated BEFORE this fix keeps the pre-`ordinal` shape forever under a plain `CREATE TABLE IF NOT EXISTS` re-run; `memory/schema.sql` now also carries a forward-only `ALTER TABLE ... ADD COLUMN IF NOT EXISTS ordinal` + unique-index rebuild so an already-deployed cluster upgrades in place (tested: idempotent re-run, and a genuinely pre-`ordinal`-shaped table upgrades with its data intact). | `7000e62`; migration guard added in `afe5d1d` |
| **H4** | HIGH | `AgentFunction` had no async-invoke retry/DLQ config — it inherited Lambda's defaults (2 retries, no DLQ), so an unrecoverable failure silently burned up to 3× identical Bedrock spend replaying the same deterministic crash, then the failure vanished into a CloudWatch log line with no operator signal. | `EventInvokeConfig` + an SQS DLQ (`AgentFunctionDlq`) as the failure destination + a CloudWatch alarm on queue depth ≥ 1 + an SNS topic for email notification. `MaximumRetryAttempts` was originally set to `0` (a checkpointed C1 failure gains nothing from a blind async retry) — revised to `1` once the C1 re-open above closed the LAST unguarded call site: a retry against an already-terminal run now costs one extra invocation and zero extra Bedrock spend (`run_agent_loop`'s own `TERMINAL_RUN_STATUSES` check exits before ever calling Bedrock again), and it genuinely helps the rare double-failure case where even the failure-checkpoint commit itself didn't land. | `d05cb7d` (`infra/template.yaml`); `MaximumRetryAttempts` revised in `afe5d1d` |
| **H5** | HIGH | No human rescue path existed for an incident stuck in `diagnosing`/`awaiting_human` behind a wedged run, a crashed/orphaned lease, or a triage nobody is finishing. **Re-opened (MEDIUM sub-finding)**: this row's own "409s across the API now carry an explicit message plus a structured `current_state` field" claim outran the implementation — only the `InvalidTransitionError` 409 handler (`api/router.py`) actually set `current_state`; `api/actions.py::handle_apply_fix`'s `ConflictError("no proposed remediation to apply yet")` did not. VERIFIED live: `POST /incidents/{id}/apply-fix` on an incident with no proposed remediation returned `409 {"error": "no proposed remediation to apply yet"}` with no `current_state` field at all. | New `POST /incidents/{id}/abandon` force-transitions any non-terminal incident to `stale` (already a valid target from every non-terminal state, so no state-machine change needed) — note abandoning an ALREADY-`stale` incident is a 200 (idempotent self-transition no-op), not a 409; only `resolved`/`failed` actually 409. `ConflictError` (`api/errors.py`) now optionally carries `current_state`, surfaced by the same `api/router.py` branch as `InvalidTransitionError`'s; `handle_apply_fix` now sets it from the incident's actual current state — the claim is now genuinely true for both 409 paths, not just one. | `3ee24ed`; re-opened sub-finding fixed in `afe5d1d` |
| **M6** | MEDIUM | A model-supplied `search_memory` `top_k` had no ceiling — a malicious or buggy tool call could request an unbounded recall. | Clamped to `[1, MAX_RECALL_TOP_K]` (`agent/tools.py::_clamp_top_k`), wired to a new `MAX_RECALL_TOP_K` config value. | `630bb58`, `ef117d3` |
| **M7** | MEDIUM | `GET /incidents?limit=` 500'd on a non-integer value instead of a clean 4xx; a blanket `ValidationError → 404` mapping in the router masked genuine bad-input-shape failures as "not found." | `?limit=` now returns 422 with a clear message on bad input and clamps an oversized value instead of running an unbounded query; a new `IncidentNotFoundError` subclass lets the router map a real 404 separately from a 422. | `3ee24ed`, `8d76d8e` |
| **M8** | MEDIUM | `agent/bedrock_client.py` had no sized connect/read timeouts (a hung call had nothing bounding it against the lease window) and no validation of response shape — a malformed response raised a bare `KeyError`/`IndexError` instead of a typed, handleable error; the Titan embedding dimension was never asserted. | Passes a `botocore.config.Config` with connect/read timeouts sized against `LEASE_DURATION_SECONDS` plus a small bounded retry budget; raises a typed `BedrockResponseError` for malformed responses; asserts the embedding dimension at the boundary. Covered by a new unit test module using a stub client (no live AWS credentials). | `857a9cf` |
| **M10** | MEDIUM | Every read-only store helper committed *outside* its cursor block — if `execute()` raised, the `commit()` was skipped, leaving a warm/pooled connection in `InFailedSqlTransaction` for every subsequent statement on that connection (a confusing downstream error masking the real one). | New `memory.retry.run_read()` try/finally wrapper (commit on success, rollback on failure); every affected read helper (`recall`, `get_incident`, `list_incidents`, `get_run`, `get_run_steps`, `get_usage`, `get_resolutions_for_incident`, and friends) now goes through it. | `8d76d8e` |
| **L15** | LOW | An unparseable model-supplied `top_k` (e.g. a string) raised a bare `ValueError` instead of degrading gracefully. | Falls back to `DEFAULT_RECALL_TOP_K` on any parse failure, logged as a warning — `top_k` is optional, so a sensible default beats an error round-trip for this field. | `630bb58` |

**Net effect on the STRIDE table above (§2):** this pass is primarily a Denial-of-Service /
availability hardening (a wedged run *is* a denial of service against that incident's triage),
with C1b/M6/L15 also closing off a small tampering surface (a malformed or hostile tool-call
payload can no longer crash the loop). No new Spoofing/Repudiation/Information-disclosure/
Elevation-of-privilege findings — the tool scope, auth, and logging posture from §2–§3 are
unchanged by this pass.
