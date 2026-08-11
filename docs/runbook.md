# DejaView — Runbook

How to run, operate, monitor, and troubleshoot DejaView. Covers the **local** path (fully
verified, working today) and the **prepared-but-not-deployed** cloud path.

---

## 1. Local operation (verified path)

### 1.1 Start everything

```bash
# 1. Local CockroachDB (in its own terminal, or backgrounded)
cockroach start-single-node --insecure --store=/tmp/dejaview-crdb

# 2. Once, or after schema changes
cockroach sql --insecure -e "CREATE DATABASE IF NOT EXISTS dejaview;"
export DATABASE_URL="postgresql://root@localhost:26257/dejaview?sslmode=disable"
export API_KEY="local-demo-key"
make migrate

# 3. Seed + run the demo scenario + leave the API server up
make demo-local
```

`make demo-local` prints a summary block (incident ids, cited similarity, final state) and
then blocks with the server running — `Ctrl+C` to stop it. It is safe to re-run: it re-seeds
a fresh corpus and fires a fresh demo incident each time (uses `dejaview.*` tables in the
database pointed to by `DATABASE_URL`; it does not drop/recreate the schema).

### 1.2 Talk to the running API directly

```bash
curl -H "x-api-key: $API_KEY" http://127.0.0.1:8080/incidents
curl -H "x-api-key: $API_KEY" http://127.0.0.1:8080/incidents/<incident-id>
```

See [`docs/API.md`](API.md) for the full endpoint reference.

### 1.3 Fire more chaos incidents at a running server

```bash
uv run python -m chaos.cli --base-url http://127.0.0.1:8080 --api-key "$API_KEY" --count 3
```

These are triaged by `agent.fake_client.RuleBasedLLMClient` by default (a small
deterministic autopilot, not the scripted SC-1 script) — see §1.5 for going live with
Bedrock.

### 1.4 Run the dashboard against the local API

```bash
cd web
npm install
cp .env.example .env.local
# edit .env.local: VITE_MOCK=0, VITE_API_BASE_URL=http://127.0.0.1:8080, VITE_API_KEY=<same as $API_KEY>
npm run dev
```

Or, with zero backend at all, leave `VITE_MOCK=1` (the `.env.example` default) to replay a
canned version of the same story from an in-memory fixture.

### 1.5 Going live with real Bedrock locally

```bash
export AWS_LIVE=1
# needs AWS credentials in the environment with bedrock:InvokeModel
make demo-local
```

`AWS_LIVE=1` swaps both the one-shot demo scenario and the running server's background
triage client from the deterministic fake to `agent.bedrock_client.BedrockLLMClient`. Titan
embeddings work unconditionally; Claude Converse additionally requires Anthropic model
access to be approved on the AWS account (see §4). Run `make smoke-bedrock` first to check
which of the two is currently reachable without spending a full demo run.

### 1.6 Tests and CI-equivalent checks

```bash
make ci              # lint + format-check + full coverage-gated suite (348 tests) + pip-audit
make test-unit        # fast, no DB
make test-integration # needs a local cockroach binary (or TEST_DATABASE_URL)
cd web && npm test    # dashboard unit/component tests — wired into CI's `web` job
```

`.github/workflows/ci.yml` also runs (matching what `make ci` covers locally, plus the web
side): a `web` job (`tsc -b --noEmit`, `oxlint`, `vitest`, `npm run build`), a `security` job
(`pip-audit` + `npm audit --omit=dev`), and a `secrets` job (`gitleaks`, pinned version, scanning the push/PR commit range).

### 1.7 Memory-vs-no-memory baseline comparison

```bash
export DATABASE_URL=... API_KEY=...   # already migrated (make migrate)
make baseline
```

Runs the exact same incident through the real agent loop twice against the same seeded
CockroachDB: once with `search_memory` offered, once with it genuinely withheld from the
model's `toolConfig` (not just "the fake client chooses not to call it" — `agent.loop
.run_agent_loop`'s `tool_names` parameter actually narrows what's handed to `converse()`).
Prints a side-by-side comparison table (similarity, whether a precedent was cited, steps
taken, token counts, final incident state) and optionally writes machine-readable JSON
(`--json-out path.json`). Deterministic fake LLM clients only — no AWS/Bedrock credentials or
cost required. Safe to re-run repeatedly against the same database (the seed corpus is
idempotent — see the "Memory vs. no-memory baseline" section of the [README](../README.md)).

---

## 2. Cloud deployment (prepared, not yet executed)

**Current state:** `infra/template.yaml` (AWS SAM) defines both Lambdas, IAM roles, the
S3+CloudFront dashboard, and an AWS Budgets alarm. It passes `sam validate --lint`. It has
**not** been deployed — no live Lambda, no live CloudFront URL, no CockroachDB Cloud cluster
exists for this project yet. This section documents the prepared path for whoever runs it
next, not a completed operation.

### 2.1 Preconditions before deploying

1. A CockroachDB Cloud serverless cluster in `us-east-1`, with `memory/schema.sql` applied
   (incl. waiting for the vector-index background build job) and `infra/grants.sql` run
   against it to create the least-privilege `dejaview_app` SQL user (`SECURITY.md` finding
   F2 — currently unresolved, must happen before any deploy).
2. AWS Bedrock Anthropic model access approved on the target account (Titan is independent
   of this and works immediately).
3. Two SSM `SecureString` parameters created *before* `sam deploy` runs (CloudFormation's
   `resolve:ssm-secure` dynamic references require the parameter to already exist and pins an
   explicit version number):
   - `/dejaview/<stage>/database_url` — the `dejaview_app` connection string,
     `sslmode=verify-full`.
   - `/dejaview/<stage>/api_key` — the shared demo API key.
4. `aws sts get-caller-identity` to confirm the deploying identity, and a
   `sam deploy --no-execute-changeset` dry run before the real deploy.

### 2.2 Deploy

```bash
sam build -t infra/template.yaml
sam deploy --guided -t infra/template.yaml   # first time; writes samconfig.toml
# subsequent deploys:
sam deploy -t infra/template.yaml
```

Outputs include `ApiFunctionUrl` (feed into `web/.env.local`'s `VITE_API_BASE_URL` before
building the dashboard), `CloudFrontDomainName` (the public demo URL — SC-4), and
`WebBucketName` / `CloudFrontDistributionId` for the dashboard publish step:

```bash
cd web && VITE_MOCK=0 VITE_API_BASE_URL=<ApiFunctionUrl> VITE_API_KEY=<key> npm run build
aws s3 sync web/dist s3://<WebBucketName>
aws cloudfront create-invalidation --distribution-id <CloudFrontDistributionId> --paths '/*'
```

### 2.3 Deploy-gate checklist

Before the URL is shared publicly, confirm the items in `SECURITY.md` §6 — the least-privilege
SQL user is live (not `root`), `sslmode=verify-full` on the deployed DSN, `CORS_ALLOWED_ORIGIN`
resolves to the real CloudFront origin (the template wires this automatically), the Budgets
alarm is active, and CI's dependency/secret scan is green.

---

## 3. Monitoring

**Local:** the API server and agent loop log structured JSON to stdout
(`aws-lambda-powertools` Logger) — every log line carries `incident_id`/`run_id` where
relevant, similarity scores and token counts, never incident description text or secrets
(`SECURITY.md` verified this by grep). Watch the terminal running `make demo-local`, or
redirect it to a file.

**Deployed (once live):** CloudWatch Logs per function (`/aws/lambda/dejaview-api-<stage>`,
`/aws/lambda/dejaview-agent-<stage>`); `Tracing: Active` (X-Ray) is enabled in
`infra/template.yaml` for both functions. The AWS Budgets alarm notifies by email on 80%
actual / 100% forecasted monthly spend.

**Agent Lambda failure destination (H4, deployed only):** `AgentFunction` is configured with
`EventInvokeConfig.MaximumRetryAttempts: 1` and an `OnFailure` destination pointing at an SQS
dead-letter queue (`AgentFunctionDlq`, 14-day retention). A message landing there means a run
checkpointed itself `failed` and the single retry also gave up, or — worse — the failure was so
severe even that checkpoint didn't land. Separately, `SweeperFunction` (EventBridge-scheduled,
`agent/sweeper.py`) reclaims runs left `running` with an expired lease by a container that died
without raising at all (OOM kill, hard timeout). `AgentFunctionDlqDepthAlarm`
(CloudWatch, `ApproximateNumberOfMessagesVisible >= 1`) notifies the `OpsAlertsTopic` SNS topic
(email, `BudgetNotificationEmail`) whenever this happens — treat any message in this queue as a
signal to go investigate the referenced `run_id` in `agent_run_steps`/`incident_events`
directly (see §4 below), not as noise to dismiss.

No dashboards or alerting beyond the above are built — correctly scoped as out-of-bounds for a
hackathon demo (`REQUIREMENTS.md` Non-goals).

---

## 4. Common failures & troubleshooting

### 4.1 "An agent run is wedged — how do I recover the incident?"

An agent run can only get stuck in `running` if a container crashes hard enough to lose the
process entirely (a lease-fenced/checkpointed step failure is now self-healing — see C1/H2 in
`SECURITY.md` §8, `agent/loop_recovery.py`). If you still see an incident sitting in
`diagnosing`/`awaiting_human` with no progress (a stale lease, a bug, or nobody following up):

1. **Check whether it's actually stuck, or just slow/legitimately mid-lease.** `GET
   /incidents/{id}` shows the latest `agent_run` row, including `status` and `step_index`.
   `agent_runs.locked_until` (visible via `cockroach sql`) tells you whether the lease is still
   live — if it's expired, a fresh invocation (or the next `POST /incidents/{id}/abandon` call
   below) can proceed without waiting further.
2. **Force it out of limbo:** `POST /incidents/{id}/abandon` (H5) — force-transitions the
   incident straight to `stale`, bypassing the agent entirely, from any non-terminal state:

   ```bash
   curl -X POST -H "x-api-key: $API_KEY" -H "content-type: application/json" \
     -d '{"reason": "wedged, nobody chasing this"}' \
     http://127.0.0.1:8080/incidents/<incident-id>/abandon
   ```

   `reason` is optional (max 2,000 chars) and recorded as a `human_action` audit event. Fails
   with `409` only if the incident is already terminal (`resolved`/`failed`/`stale`) — the
   error body names the current state explicitly (`{"error": "...", "current_state": "..."}`).
3. **Deployed only:** cross-check the agent Lambda's DLQ (`AgentFunctionDlq`) and its depth
   alarm (§3 above) — a message there confirms the run's own async invocation gave up, which
   corroborates that `abandon` (rather than "just wait") is the right call.

This endpoint is the human's side of the same coin the C1/H2/H4 fixes are the system's side
of: the system no longer silently wedges a run, and a human always has a one-call way out of
whatever residual case still needs a person (see `docs/API.md`).

### 4.2 Other symptoms

| Symptom | Likely cause | Fix |
|---|---|---|
| `make migrate` hangs or fails | No `cockroach` process running, or `DATABASE_URL` unset/wrong | Confirm `cockroach start-single-node --insecure` is up (`cockroach sql --insecure -e "SELECT 1;"`); confirm `DATABASE_URL` matches its port/user. |
| `make demo-local` exits with `error: DATABASE_URL and API_KEY must be set` | Env vars not exported in the shell running the command | `export DATABASE_URL=... API_KEY=...` before running, or use `.env` + a loader. |
| `EXPLAIN` on recall shows a full scan | The vector index was created without `vector_cosine_ops`, or the background index-build job hasn't finished yet | Confirm `memory/schema.sql` has the opclass (it does, by default — this only bites if the DDL is hand-edited); re-run `make migrate` and wait for its `migration_jobs_settled` log line before querying. See [ADR-0004](adr/0004-vector-cosine-ops-opclass.md). |
| `chaos.demo_scenario.DemoScenarioError: no memories recalled` | The database wasn't seeded before the demo scenario ran | Run `make seed` (or let `make demo-local` do it — it seeds automatically) before firing the demo incident directly. |
| Dashboard shows a "Degraded" banner | The API server isn't reachable at `VITE_API_BASE_URL`, or `VITE_API_KEY` doesn't match `API_KEY` | Confirm the local server is running (`curl .../health`) and the dashboard's `.env.local` values match the server's environment. |
| `401 missing or invalid x-api-key` from any endpoint | `x-api-key` header missing, or doesn't match the server's `API_KEY` | Every request (including `GET`) needs the header; check for stray whitespace or an unexported env var. |
| `429` on `POST /incidents` | The per-key daily invocation ceiling (`DAILY_INVOCATION_CEILING`, default 200) was hit | Expected behavior (a cost guardrail, `SECURITY.md`) — raise the env var for local testing, or wait for the next UTC day. |
| `scripts/smoke_bedrock.py` reports `SKIP (expected)` for Claude | Anthropic model access not yet approved on the AWS account (Titan is unaffected) | Not a bug — resubmit once Bedrock model access is approved. Everything else in the system (tests, `make demo-local`) works without it via the fake client. |
| `sam validate` / `sam deploy` fails | No CockroachDB Cloud cluster / SSM parameters provisioned yet, or AWS credentials not configured | Deployment is prepared but not yet executed — work through §2.1's preconditions first; this is expected until that provisioning happens. |
| Integration tests fail with "no cockroach binary on PATH" | `make test-integration` / `make test` needs a real `cockroach` binary | Install it (`brew install cockroachdb/tap/cockroach` or see cockroachlabs.com/docs/releases) or set `TEST_DATABASE_URL` to point at an already-running cluster. |
| (Deployed) A message appears in `AgentFunctionDlq` / the DLQ depth alarm fires | An agent run's async invocation failed and gave up (`MaximumRetryAttempts: 1`, H4) — either it checkpointed itself `failed` cleanly, or failed too hard for even that | Inspect the referenced `run_id`'s `agent_run_steps`/`incident_events` for the failure detail (`agent/loop_recovery.py::abandon_run_on_error` records the exception type/message in the terminal step); if the incident itself is still stuck, use `POST /incidents/{id}/abandon` (§4.1) to give the human a clean exit. |

---

## 5. Known gaps (tracked, not hidden)

- Cloud deployment has not been executed (§2).
- The least-privilege CockroachDB SQL user has not been applied anywhere yet
  (`SECURITY.md` F2, HIGH) — the one remaining MUST-DO deploy-gate item.
- Unbounded ingest `metadata` size (`SECURITY.md` F6) and the `CORS_ALLOWED_ORIGIN` default
  `*` (F4, tightened automatically at deploy via the SAM template, but still a local-dev
  default worth knowing about) remain open, low-severity.
- CockroachDB tools 2–3 of 4 (`ccloud` CLI, Managed MCP Server) were not used in this build —
  see the README's honesty table. (Tool 4, the Agent Skills Repo, *was* used — see
  `docs/COCKROACHDB_REVIEW.md`.)
