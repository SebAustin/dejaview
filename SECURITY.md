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
| **Agent loop** (`agent/loop.py`) | Lease `holder` per invocation — **OK** | Step checkpoints atomic `(run_id,step_index)` — **OK** | Full step/tool audit trail — **OK** | Model I/O stored in DB, not logged — **OK** | `MAX_STEPS` + `deadline` + lease bound runaway — **OK** | **Prompt injection** via description → system prompt (F3); tool scope read-only + fixed enum — bounded |
| **Bedrock calls** (`agent/bedrock_client.py`) | IAM-scoped model ARNs | Request built server-side | Token counts logged (no content) — **OK** | Only ids/token counts logged — **OK** | `maxTokens`/`temperature=0` caps — **OK** | Cannot reach arbitrary models (IAM) — **OK** |
| **CRDB connection** (`memory/connection.py`) | `application_name` tag | **TLS not enforced in code** (F1) | Connect/reconnect logged | DSN from env/SSM, never logged — **OK** | Single conn/container + reserved concurrency | **Least-priv SQL user NOT built** (F2) |
| **Dashboard** (`web/`) | Key shipped to browser (by design) | Build-time env only | n/a | Key is public by design; no other secret in bundle — **OK** | Client-side only | **No XSS sink** — React escapes; no `dangerouslySetInnerHTML`/`innerHTML`/`eval` — **OK** |
| **CI** (`.github/workflows/ci.yml`) | GH OIDC | Pinned tool versions | Build logs | No secrets in workflow; Bedrock mocked — **OK** | n/a | **No dep/secret scan gate** (F5); web job commented out |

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
| **F5** | No dependency/secret scan in CI — `ci.yml` runs ruff + pytest only; no `pip-audit`, no `npm audit`, no secret scan; the web job is commented out. | (supply chain) | **LOW** | Vulnerable transitive deps or an accidentally-committed secret would not be caught pre-merge. | Add CI steps: `pip-audit` (or `uv pip audit`), `npm audit --omit=dev` in `web/`, and a secret scanner (e.g. gitleaks); enable the web lint/build job. | **Partially fixed** (commit `7bd65ea`) — `pip-audit` runs in CI as a `security` job (0 findings); `npm audit`, a secret scanner, and the web lint/build CI job are still not wired in |
| **F6** | Unbounded `metadata` on ingest — `IncidentCreateRequest.metadata: dict[str, Any]` has no size/depth cap (`api/schemas.py:21`), stored as JSONB. | D (resource) | **LOW** | A large/deeply-nested metadata blob inflates storage/RU; overall bounded by the Function URL 6 MB payload cap and the daily ceiling. | Cap serialized metadata size / key count (e.g. reject > a few KB or > N keys) in the schema validator. | Recommended |
| **F7** | Ceiling is a single global per-key counter — a griefer with the public key can burn the daily ceiling (429s) and DoS the demo, though **not** run up Bedrock spend beyond it. | D (availability) | **LOW** | Demo availability can be exhausted cheaply; cost is still bounded (the security-relevant property holds). | Accept for the demo window; optionally raise the ceiling during judging and/or rely on reserved concurrency + Budgets alarm (already planned) for cost. | Accepted (see §5) |

**Verified controls (not findings, recorded for the record):** parameterized SQL everywhere ·
constant-time key compare · ceiling-before-spend · no secrets in logs · no secrets in
repo/history · React XSS-safe (no dangerous sinks) · generic 500 (no stack leak) ·
append-only audit trail (strong non-repudiation) · run-lease + `ON CONFLICT` idempotency ·
`npm audit` prod = 0 vulns.

**Counts (as originally audited):** CRITICAL 0 · HIGH 1 · MEDIUM 3 · LOW 3 (7 total).
**Status update:** F1 and F3 fully fixed; F5 partially fixed (pip-audit only); F2's remediation
artifact is prepared but not yet applied to a live cluster. F4/F6/F7 remain open/accepted as
originally assessed. See `docs/COCKROACHDB_REVIEW.md` for a separate, later CockroachDB-specific
schema/query/transaction review (distinct from this STRIDE pass) that found 6 additional
issues (a missing index, a missing statement timeout, a lease-fencing gap, and 3 lower-priority
items) — none CRITICAL/HIGH. **The 3 worth fixing before demo have since been applied and
verified**: `incidents_created_idx` (commit `f0d8dde`), `statement_timeout` /
`idle_in_transaction_session_timeout` on connect (commit `d486f03`), and lease-fencing of the
checkpoint commit (commit `515b5f3`, covered by a dedicated stale-holder regression test). The
remaining 3 lower-priority items (no FK on `resolutions.memory_id`, SQLSTATE 40003 not retried,
no efficient metadata-filtered vector path) remain open and accepted for the demo.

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
- [ ] **F5:** CI green with `pip-audit` + `npm audit` + secret-scan steps added and passing.
- [ ] Rotate the demo API key immediately after the demo window; confirm no real key value is
      committed (verified clean at audit time).

---

## 7. Hardening Checklist (post-demo / productionization)

- [ ] F3: relocate untrusted incident text to a delimited user turn with an explicit
      untrusted-data guardrail.
- [ ] F6: bound `metadata` size/depth in the ingest schema.
- [ ] Add automated dependency + secret scanning as a recurring (not one-shot) CI gate.
- [ ] Replace the single shared key with per-tenant auth if the demo becomes multi-user.
- [ ] Add structured-logger field-level redaction (belt-and-suspenders over the current
      by-discipline NFR-4 compliance).
