# DejaView — Requirements

Source of truth for scope: `/Users/sebastienhenry/.claude/plans/cockroachdb-aws-swift-reddy.md` (approved). This document formalizes it into testable requirements. Concept, stack, and tool choices are locked — not re-litigated here.

## 1. Problem Statement & Target Users

**Target users:** on-call software engineers and SRE teams at small-to-mid-size engineering orgs who triage production incidents under time pressure.

**Problem:** Incident knowledge is tribal and ephemeral. The same class of incident (DB connection exhaustion, memory leak, cert expiry) recurs across weeks or months, but the fix that worked last time lives in someone's memory, a Slack thread, or a stale postmortem doc — not in a system the on-call engineer can query at 3am. Responders re-derive diagnoses they (or a teammate) already solved.

**Job to be done:** When a new incident fires, instantly answer "have we seen this before, and what fixed it?" — with evidence (similarity score, timeline of what was tried, what worked) — so the responder acts on precedent instead of starting from zero.

**Core differentiator (per hackathon theme):** the agent's value is inseparable from its durable memory. CockroachDB is not a logging sink bolted on after the fact — it is the substrate the agent reasons over (vector recall) and the substrate that makes the agent itself resumable (agent-run state survives process death).

## 2. Functional Requirements

| ID | Requirement |
|----|-------------|
| FR-1 | **Incident ingestion API.** A POST endpoint accepts an incident payload (service name, severity, free-text description, structured metadata), validates it, creates an `incidents` row in state `open`, and returns the incident ID. |
| FR-2 | **Agent triage loop.** On ingestion, an agent process (Lambda + Bedrock Claude) transitions the incident to `diagnosing`, embeds the incident description (Titan Embed v2), and produces a diagnosis + suggested next action grounded in recalled memory. |
| FR-3 | **Vector-search memory recall.** The agent queries CockroachDB's distributed vector index over `memories`/`resolutions` for the top-K most similar past incidents and surfaces each with a cosine similarity score. Scores are included in both the agent's reasoning context and the API/dashboard response — never hidden. |
| FR-4 | **Transactional incident state machine.** Incident state (`open → diagnosing → mitigated → resolved`, plus `failed`/`stale` as needed) is stored and transitioned via CockroachDB transactions with explicit retry handling for serialization conflicts (SQLSTATE 40001). Invalid transitions are rejected. |
| FR-5 | **Append-only event timeline.** Every agent step, tool call, state transition, and human action is written to an append-only `incident_events` table with a monotonic sequence number and timestamp, forming a full audit trail per incident. |
| FR-6 | **Resolution capture becomes new memory.** When an incident is marked resolved (by agent proposal + human confirmation, or direct human entry), the resolution text is embedded and persisted as a new row in `memories`/`resolutions`, immediately eligible for recall by future incidents. |
| FR-7 | **Agent-run persistence & resumability.** Each agent invocation's loop state (current step, partial reasoning, tool-call history) is checkpointed to an `agent_runs` table. A killed/restarted Lambda invocation resumes from the last checkpoint in CockroachDB rather than restarting the incident from scratch. |
| FR-8 | **Dashboard — incident list.** The web dashboard shows a list/table of incidents with status, severity, service, and created/updated timestamps, refreshable without a full page reload. |
| FR-9 | **Dashboard — incident detail.** Detail view shows the full agent reasoning timeline (from FR-5) alongside a "recalled memories" panel listing similar past incidents with similarity scores and links to their resolutions. |
| FR-10 | **Chaos/incident simulator.** A `chaos/` script generates realistic incident scenarios (DB connection exhaustion, memory leak, cert expiry, and at least 2 more classes) and fires them at the ingestion API. It supports a scripted "resolve A, then fire similar B" sequence for the demo. |
| FR-11 | **Seed data.** A seed script pre-populates CockroachDB with a baseline set of historical resolved incidents/resolutions (with embeddings) so vector recall has real matches on first run, before any live demo incident is fired. |
| FR-12 | **Manual resolution entry.** Since the agent does not auto-remediate (see Non-goals), the API/dashboard provides a path for a human to mark an incident resolved with free-text resolution notes, triggering FR-6. |

## 3. Non-Functional Requirements

| ID | Requirement |
|----|-------------|
| NFR-1 | **Secrets management.** No secrets committed to the repo. Local dev uses `.env` (git-ignored, `.env.example` committed). Deployed Lambda reads secrets from AWS SSM Parameter Store (or Secrets Manager) at cold start, not from function config plaintext where avoidable. |
| NFR-2 | **Least-privilege DB user.** The CockroachDB SQL user used by the deployed Lambda has grants scoped to `SELECT/INSERT/UPDATE` on the application schema only — no `CREATEDB`/`CREATEROLE`/admin privileges. Cluster/user provisioning uses a separate admin credential, used only locally via `ccloud`. |
| NFR-3 | **Input validation.** All API boundaries validate request bodies against an explicit schema (e.g., Pydantic) and reject malformed input with 4xx and a descriptive error — never pass unvalidated input to SQL or the LLM prompt unescaped. |
| NFR-4 | **Structured logging.** Lambda functions emit structured (JSON) logs correlated by `incident_id` / `agent_run_id`. No incident description PII or secrets are logged at INFO level. |
| NFR-5 | **CRDB transaction-retry handling.** All multi-statement writes to CockroachDB use a shared retry-with-backoff helper for serialization errors (40001), exercised by both the memory layer and the state-machine layer — not duplicated ad hoc. |
| NFR-6 | **Test coverage ≥80%** on core modules: memory layer (`memory/`), retry logic, and the agent loop's decision/state-transition code, measured by a coverage tool in CI. |
| NFR-7 | **Cost.** Stay within CockroachDB Cloud free tier limits (single serverless cluster, us-east-1). AWS costs limited to Bedrock pay-per-token (est. low single-digit dollars for full dev + demo cycle) plus Lambda/S3/CloudFront usage that stays within AWS Free Tier. Estimated cost is documented before first live Bedrock calls. |
| NFR-8 | **Single region now, multi-region path documented.** The demo cluster and Lambda run in `us-east-1` only. `docs/ARCHITECTURE.md` describes the production multi-region path (CRDB multi-region survival goals, Lambda@Edge/regional replicas) without provisioning it. |
| NFR-9 | **License.** Repository root contains a visible OSI license file — MIT or Apache-2.0 — as required by the submission rules. |
| NFR-10 | **Public demo availability.** The CloudFront-served dashboard and its backing API are reachable over public HTTPS without requiring judges to hold AWS/CockroachDB credentials; access control (if any) is a single shared demo API key, not a full auth system. |

## 4. Non-Goals

- **Auto-remediation of real infrastructure.** The agent proposes diagnoses/fixes; it never executes changes against real systems. This is a deliberate, demo-safe, and honestly-disclosed limitation.
- **Video recording.** We deliver `docs/VIDEO_SCRIPT.md` (storyboard, <3 min) and a reliably reproducible demo; recording and editing is the user's task.
- **Devpost form submission.** We deliver `docs/DEVPOST.md` with all required answers; submitting the form is the user's task.
- **Multi-region CockroachDB provisioning.** Documented as a future path (NFR-8), not built.
- **Full auth / multi-tenancy.** A single shared demo API key is sufficient; no user accounts, roles, or tenant isolation.
- **Real alerting-tool integrations** (PagerDuty, Datadog, Opsgenie, etc.). The `chaos/` simulator stands in for real alert sources.
- **Native/mobile clients.** Web dashboard only.
- **Compliance certification** (SOC2, HIPAA, etc.) — out of scope for a hackathon demo.

## 5. Success Criteria

Each criterion must be checkable by a specific command or a specific manual step — no criterion is "done" on vibes.

| ID | Criterion | Verification |
|----|-----------|---------------|
| SC-1 | End-to-end demo scenario passes: incident A is resolved (FR-12/FR-6), similar incident B is fired (FR-10), and the agent's response cites A with a similarity score above the configured threshold. | `pytest tests/e2e/test_demo_scenario.py` (or documented `make demo`) exits 0 and prints the cited similarity score. |
| SC-2 | The vector index is actually used for recall, not a full table scan. | `EXPLAIN` / `EXPLAIN ANALYZE` output on the recall query shows an index scan on the vector index; captured in `tests/integration/` and/or `docs/ARCHITECTURE.md`. |
| SC-3 | All 4 targeted CockroachDB tools are evidenced in the repo/docs: (1) distributed vector index in `memory/schema.sql` + used in query, (2) `ccloud` CLI provisioning scripts in `infra/`, (3) Managed MCP Server config snippet documented in `README.md`, (4) Agent Skills Repo usage cited in `docs/DEVPOST.md`. | Manual checklist walkthrough recorded in `docs/ACCEPTANCE.md`, one line of evidence per tool. |
| SC-4 | Deployed demo URL is live and serves the dashboard. | `curl -I https://<cloudfront-domain>` returns `200`; incident list renders real data in a browser. |
| SC-5 | Repo passes lint and automated tests with required coverage. | `pytest --cov` exits 0 with ≥80% coverage on `memory/` + agent decision code; `ruff check .` and the web linter exit 0. |
| SC-6 | Agent-run resumability is demonstrated, not just claimed. | `tests/integration/test_resumability.py` kills/simulates termination of an in-progress agent run and asserts a subsequent invocation resumes from the persisted `agent_runs` checkpoint rather than restarting. |
| SC-7 | CI is green on the main branch. | GitHub Actions workflow run for the latest commit on `main` shows success. |
| SC-8 | License is visible at repo root. | `LICENSE` file present (MIT or Apache-2.0), rendered by GitHub's license detector. |
| SC-9 | README documents which CockroachDB tools and AWS services were used and how, per the hackathon's judged checklist. | Manual review of `README.md` against the submission requirements list. |

## 6. Constraints & Assumptions

(Full rationale and override instructions for every assumption below are logged in `ASSUMPTIONS.md`, including the credential-scope preflight for every external service.)

- CockroachDB Cloud **free tier**, serverless, AWS region `us-east-1`, is the only datastore — no auxiliary cache/queue service.
- AWS account `<AWS_ACCOUNT_ID>`; Bedrock model access for Claude + Titan Embed v2 already verified in `us-east-1`.
- `ccloud` CLI v0.8.23 already installed and available for provisioning scripts.
- Lambda runtime: Python 3.12 (fallback 3.13 if tooling requires it).
- Dashboard is a static React/Vite build served from S3 + CloudFront — no server-rendering requirement.
- Repository will be public with an MIT or Apache-2.0 license; publishing to GitHub happens only with explicit user confirmation (a publish action).
- No compliance regime applies; this is a hackathon demo, not a production system handling real incidents.
- Estimated Bedrock spend for the full build + demo cycle is a few dollars at most; if any single action would exceed low-single-digit dollars, it is flagged to the user before executing.
