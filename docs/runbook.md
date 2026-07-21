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
make ci              # lint + format-check + full coverage-gated suite + pip-audit
make test-unit        # fast, no DB
make test-integration # needs a local cockroach binary (or TEST_DATABASE_URL)
cd web && npm test    # dashboard unit/component tests (not yet wired into CI)
```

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
actual / 100% forecasted monthly spend. No dashboards or alerting beyond this are built —
correctly scoped as out-of-bounds for a hackathon demo (`REQUIREMENTS.md` Non-goals).

---

## 4. Common failures & troubleshooting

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

---

## 5. Known gaps (tracked, not hidden)

- Cloud deployment has not been executed (§2).
- The least-privilege CockroachDB SQL user has not been applied anywhere yet
  (`SECURITY.md` F2, HIGH).
- `web/`'s `vitest` suite is not wired into CI (`.github/workflows/ci.yml`'s web job is
  commented out pending that work).
- CockroachDB tools 2–4 (ccloud CLI, Managed MCP Server, Agent Skills Repo) were not used in
  this build — see the README's honesty table.
