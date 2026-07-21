# DejaView — Deployment Runbook

Status: **prepared, not deployed.** Every artifact below has been built and validated
locally/read-only. No AWS resource has been created and no cost has been incurred by this
preparation pass. See "Gated production deploy" for the exact commands that require your
explicit go-ahead, and "What's still blocked" for the three external prerequisites that are
not yet in hand.

This is a hackathon demo deploy (PLAN.md Non-goals: no multi-region, no full auth, no
auto-remediation) — the runbook below is scoped accordingly: one region (`us-east-1`), one
environment at a time (`dev`/`staging`/`prod` selected by the `Stage` parameter), single
shared demo API key.

---

## 1. What's ready

| Artifact | Path | Validated how |
|---|---|---|
| SAM template (2 Lambdas, Function URL, IAM, S3+CloudFront+OAC, Budgets alarm) | `infra/template.yaml` | `sam validate --lint` + `aws cloudformation validate-template` (both pass, §3) |
| Lambda build requirements (pinned, mirrors `uv.lock`) | `requirements.txt` | `sam build` installed real `manylinux2014_x86_64`/`cp313` wheels from it (§4) |
| Custom Lambda packaging (per-function, no Docker needed) | `Makefile` targets `build-ApiFunction` / `build-AgentFunction` | `sam build` succeeded using them (§4) |
| Least-privilege CockroachDB SQL user grants | `infra/grants.sql` | Pre-existing (SECURITY.md F2 remediation); run once against the prod cluster before pointing any Lambda DSN at it |
| Web production build script (phase 2, post-Lambda-deploy) | `infra/deploy_web.sh` | Not executed (mutates real S3/CloudFront) — logic exercised manually via its constituent commands (§6) |
| Production dashboard build | `web/dist/` | `npm run build` ran for real (§5) — **but built with local-dev env values; must be rebuilt with the live API URL before actually publishing, see §6** |

## 2. What's still blocked (external, not fixable from this codebase)

1. **CockroachDB Cloud connection string.** SQL creds + CA cert are in hand for cluster
   `<CRDB_CLUSTER_ID>` (PLAN.md §11), but the **connection host is still
   pending**. Until it lands: `memory/certs/` has no real CA bundle (only `.gitkeep`), and
   the M0.5 provision gate (`python infra/verify_prod_vector_index.py` — not yet needed/built
   since the gate can't run without a host) cannot execute. **Nothing in this PR can proceed
   past this without the host.**
2. **Bedrock Anthropic model access.** Blocked account-wide pending the AWS "use case
   details" form (PLAN.md §11 R3b). Titan Embed v2 is unaffected and already verified working.
   The agent Lambda will deploy fine either way (IAM permissions don't require access to be
   granted), but live triage calls to `us.anthropic.claude-sonnet-4-6` /
   `...claude-haiku-4-5...` will fail until this clears. Run
   `uv run python -m scripts.smoke_bedrock` to check current status without deploying anything.
3. **Explicit user go-ahead to run `sam deploy` / provision real AWS resources.** Per the
   agency's guardrails, this preparation pass does not create any billable resource. §7 below
   is the exact gated command sequence — do not run it until you've reviewed this file and
   said go.

Until (1) and (2) clear, `sam deploy` would produce a Lambda stack that starts but can't
actually connect to CockroachDB or get a Sonnet/Haiku response — it is technically deployable
today but **not yet functionally demoable**. Prioritize unblocking (1) before spending the
deploy step.

---

## 3. Template validation (already run, read-only, no resources created)

```console
$ sam --version
SAM CLI, version 1.163.0

$ sam validate --lint -t infra/template.yaml --region us-east-1
.../infra/template.yaml is a valid SAM Template

$ aws cloudformation validate-template --template-body file://infra/template.yaml --region us-east-1
{
    "Parameters": [ ...10 parameters, all with defaults... ],
    "Description": "DejaView — incident-response agent ...",
    "Capabilities": ["CAPABILITY_AUTO_EXPAND"]   # expected: the AWS::Serverless transform macro
}
```

Both commands are read-only (`ValidateTemplate`/local lint) — no changeset, no stack, no
resource, no cost. `CAPABILITY_AUTO_EXPAND` in the response is expected and required at
deploy time because of the `AWS::Serverless-2016-10-31` transform; it is not itself a grant
of anything dangerous.

## 4. `sam build` (local compile/package only — no AWS resources)

```console
$ sam build -t infra/template.yaml --region us-east-1 --build-dir .aws-sam/build
Building codeuri: <repo root> runtime: python3.13 architecture: x86_64 functions: ApiFunction
ApiFunction: Running CustomMakeBuilder:CopySource
ApiFunction: Running CustomMakeBuilder:MakeBuild
... pip install -r requirements.txt --platform manylinux2014_x86_64 --implementation cp \
    --python-version 3.13 --abi cp313 --only-binary=:all: -t <artifacts dir> ...
Using cached psycopg_binary-3.3.4-cp313-cp313-manylinux2014_x86_64.manylinux_2_17_x86_64.whl (5.2 MB)
Using cached pydantic_core-2.46.4-cp313-cp313-manylinux_2_17_x86_64.manylinux2014_x86_64.whl (2.1 MB)
Successfully installed ... (16 packages)
cp -r api  <artifacts dir>/api
cp -r agent <artifacts dir>/agent
cp -r memory <artifacts dir>/memory
Building codeuri: <repo root> runtime: python3.13 architecture: x86_64 functions: AgentFunction
... (same, minus api/) ...
Build Succeeded
```

Confirmed this is genuinely local/free: `sam build` only invokes `pip install --target` and
`cp`, writing to `.aws-sam/build/` (git-ignored). No `aws` API calls, no network egress
beyond PyPI wheel downloads, no CloudFormation/Lambda/S3 calls.

**Why a custom `Makefile` builder instead of the default `python3.13` auto-builder or
`--use-container`:** this repo is a monorepo (`agent/`, `api/`, `memory/`, `web/`, `chaos/`,
`tests/`, `docs/` all under one root) with `CodeUri: ../` pointing at the repo root so both
Lambdas can share `memory/`. SAM's default builder copies **the entire `CodeUri` tree**
verbatim (`sam build`'s `CopySource` step reads `.gitignore`, not a documented, reliably
honored `.samignore` — confirmed empirically: a `.samignore` at the repo root did not
exclude `web/`, `tests/`, `chaos/`, `docs/`, etc., and the resulting package was 189 MB with
macOS-native, Lambda-incompatible wheels). The `Makefile` `build-ApiFunction`/
`build-AgentFunction` targets (added to the existing root `Makefile`, invoked by
`Metadata.BuildMethod: makefile`) instead:
- cross-install real Lambda-compatible wheels directly via
  `pip install --platform manylinux2014_x86_64 --implementation cp --python-version 3.13
  --abi cp313 --only-binary=:all:` — **no Docker/`--use-container` required** (this machine
  has Docker available via `colima`, confirmed working, and would be the fallback if a
  future dependency ever lacks a manylinux wheel), and
- copy only the packages each function actually imports (`agent/api/memory` for the API
  function; `agent/memory` for the agent function — confirmed via import graph, `api/` never
  imports from `agent/`'s Lambda handler and `agent/handler.py` never imports `api/`).

Result: **68 MB / 67 MB unzipped per function** (down from 189 MB), well under the Lambda
250 MB unzipped package limit, and `file .aws-sam/build/ApiFunction/psycopg_binary/*.so`
confirms real `ELF 64-bit ... x86-64 ... linux-gnu` binaries — not macOS Mach-O — so the
package is actually loadable inside the Lambda runtime, not just locally importable.

## 5. `web/` production build

```console
$ cd web && npm run build
> web@0.0.0 build
> tsc -b && vite build
...
dist/assets/index-Y0mro04I.js    275.47 kB │ gzip: 86.92 kB
dist/assets/index-HMSflWBp.css    63.17 kB │ gzip: 27.00 kB
✓ built in 180ms
```

Passes the type-check (`tsc -b`) and produces `web/dist/`. Bundle size (87 kB JS + 27 kB CSS
gzipped) is well inside the web performance rules' "Landing page" budget (150 kB JS / 30 kB
CSS). **This build used `web/.env.local`'s current values
(`VITE_MOCK=0`, `VITE_API_BASE_URL=http://127.0.0.1:8080`, a local demo key) — it is a local
dev build, not the artifact to publish.** See §6 for the real ordering.

## 6. The Lambda-URL-first ordering dependency (why web/ can't be built for prod yet)

`web/src/lib/api/client.ts` reads `VITE_API_BASE_URL`/`VITE_API_KEY` — Vite **inlines** these
into the JS bundle at build time (they are not runtime-configurable once built). But the API
Function URL is an AWS-generated hostname (`https://<id>.lambda-url.us-east-1.on.aws`) that
doesn't exist until *after* `ApiFunction`'s `AWS::Lambda::Url` resource is created. So the
deploy is necessarily two phases, in this order:

1. **Deploy the Lambda stack** (`sam deploy`, §7) → read the `ApiFunctionUrl` /
   `CloudFrontDomainName` / `WebBucketName` / `CloudFrontDistributionId` stack outputs.
2. **Build + publish the dashboard against that URL** — `infra/deploy_web.sh` (prepared,
   **not run**) does exactly this: reads the four outputs above via
   `aws cloudformation describe-stacks`, runs
   `VITE_MOCK=0 VITE_API_BASE_URL=<output> VITE_API_KEY=<key> npm run build`, syncs
   `web/dist/` to the `WebBucket` (long-cache hashed assets, no-cache `index.html`), and
   invalidates the CloudFront distribution.

This ordering is why `infra/template.yaml`'s `ApiFunction` environment sets
`CORS_ALLOWED_ORIGIN: !Sub "https://${CloudFrontDistribution.DomainName}"` as a CloudFormation
intrinsic (resolved automatically within the single stack) rather than requiring a manual
second `sam deploy` once the CloudFront domain is known — but the *web build* itself still
can't be pre-baked, because Vite env vars are compiled in, not read at runtime.

---

## 7. Gated production deploy — DO NOT RUN WITHOUT EXPLICIT USER GO-AHEAD

Everything above this line is safe to re-run at will (read-only or local-only). Everything
below **creates real, billable AWS resources** (Lambda functions, an S3 bucket, a CloudFront
distribution, an AWS Budgets alarm, IAM roles) and requires your explicit go, per the
agency's guardrails. Do not run these until (a) the CockroachDB Cloud host lands (§2.1) and
you've applied `memory/schema.sql` + `infra/grants.sql` against it, and (b) you've said go.

### 7.0 One-time prerequisites (still mutating, still gated — do in order)

```bash
# a) Apply schema + wait for the vector-index build job, against the PROD cluster once the
#    host is known (PLAN.md M0.5 gate). Use the ccloud-provisioned ADMIN DSN here, not the
#    app user (that user doesn't exist yet — this migration creates the tables it grants on).
DATABASE_URL="postgresql://<admin-user>:<password>@<prod-host>:26257/dejaview?sslmode=verify-full&sslrootcert=memory/certs/root.crt" \
  uv run python -m memory.migrate

# b) Least-privilege app user (SECURITY.md F2) — run infra/grants.sql VERBATIM with the admin
#    identity (never a Lambda credential). Replace the placeholder password first.
cockroach sql --url "$CRDB_ADMIN_DSN" -f infra/grants.sql
# then capture the output of this and paste into docs/ACCEPTANCE.md per the file's own header:
cockroach sql --url "$CRDB_ADMIN_DSN" --execute "SHOW GRANTS FOR dejaview_app;"

# c) Store the app-user DSN + demo API key as SecureString SSM parameters — infra/template.yaml
#    resolves these via {{resolve:ssm-secure:...}} dynamic references at deploy time; they must
#    exist FIRST. Generate a fresh random API key, don't reuse anything from .env.example.
aws ssm put-parameter --name /dejaview/dev/database_url --type SecureString --overwrite \
  --value "postgresql://dejaview_app:<password>@<prod-host>:26257/dejaview?sslmode=verify-full&sslrootcert=memory/certs/root.crt" \
  --region us-east-1
aws ssm put-parameter --name /dejaview/dev/api_key --type SecureString --overwrite \
  --value "$(openssl rand -hex 32)" --region us-east-1

# Note each parameter's returned Version number — infra/template.yaml's
# DatabaseUrlSsmParameterVersion / ApiKeySsmParameterVersion parameters (default 1) must
# match, since `resolve:ssm-secure` requires an explicit version, not "latest".
```

### 7.1 Deploy the Lambda + Function URL + S3/CloudFront + Budgets stack

```bash
# First run (creates the samconfig.toml — review the generated file, it has no secrets in it):
sam deploy --guided \
  --template-file infra/template.yaml \
  --stack-name dejaview-dev \
  --region us-east-1 \
  --capabilities CAPABILITY_IAM CAPABILITY_AUTO_EXPAND \
  --parameter-overrides Stage=dev BudgetNotificationEmail=henry.sebastien1982@gmail.com

# Subsequent deploys (uses the saved samconfig.toml):
sam build -t infra/template.yaml --region us-east-1
sam deploy
```

`CAPABILITY_IAM` is required because the stack creates the two least-privilege execution
roles (`dejaview-api-role-dev`, `dejaview-agent-role-dev`); `CAPABILITY_AUTO_EXPAND` for the
SAM transform. Neither capability grants anything beyond what `infra/template.yaml` already
defines (no wildcard IAM anywhere in this template — verify with
`aws cloudformation get-template --stack-name dejaview-dev | grep -i '"Action"'` post-deploy
if you want a second look before trusting it).

### 7.2 Publish the dashboard (after 7.1 completes)

```bash
STACK_NAME=dejaview-dev AWS_REGION=us-east-1 \
  VITE_API_KEY="<the same value you put in /dejaview/dev/api_key>" \
  ./infra/deploy_web.sh
```

### 7.3 Confirm

```bash
aws cloudformation describe-stacks --stack-name dejaview-dev --region us-east-1 \
  --query "Stacks[0].Outputs"
```

---

## 8. Rollback

- **Bad Lambda deploy (app-level bug, stack itself healthy):** `sam deploy` with the
  previous git commit's `infra/template.yaml`/source checked out — CloudFormation performs
  an in-place update, previous Lambda versions are not kept by default (no
  `AutoPublishAlias`/versioning configured in this template, deliberately, to keep the demo
  simple), so "rollback" here means "redeploy the last-known-good commit," not "revert to a
  Lambda version." If tighter rollback is needed later, add `AutoPublishAlias` + a
  provisioned alias pointer — out of scope for the demo window.
- **Bad stack update (CloudFormation-level failure):** CloudFormation auto-rolls-back a
  failed `UPDATE` to the last stable state by default; no action needed beyond re-running
  `sam deploy` with a fix. For a failed *first* create, `aws cloudformation delete-stack
  --stack-name dejaview-dev` cleans up fully (the `WebBucket` has `DeletionPolicy: Retain`,
  so it survives a stack delete on purpose — empty it manually with `aws s3 rm
  s3://<bucket> --recursive` before deleting for real, or leave it if you plan to redeploy
  into the same stack name).
- **Bad web publish:** `infra/deploy_web.sh` re-run against a previous `web/dist/` (rebuild
  from a previous commit) fixes forward; the bucket has versioning enabled
  (`VersioningConfiguration: Enabled`), so a previous object version can also be restored
  directly via `aws s3api list-object-versions` / `copy-object` without a rebuild, then
  `aws cloudfront create-invalidation --paths "/*"`.
- **Compromised/leaked API key:** rotate immediately —
  `aws ssm put-parameter --name /dejaview/dev/api_key --type SecureString --overwrite --value "$(openssl rand -hex 32)"`,
  bump `ApiKeySsmParameterVersion` in the next `sam deploy` (SecureString dynamic references
  need the new version explicitly), then re-run `infra/deploy_web.sh` with the new key so the
  dashboard bundle matches. SECURITY.md §6 also calls for rotating the demo key immediately
  after the judging window closes, independent of any incident.
- **Runaway cost:** the AWS Budgets alarm (`CostBudgetAlarm`, $10/month default) notifies by
  email at 80% actual / 100% forecasted; the per-key daily invocation ceiling (429 before any
  Bedrock call) and Lambda reserved concurrency (5 api / 3 agent) already bound worst-case
  spend independent of the alarm (SECURITY.md §9/R7). If needed, the fastest hard stop is
  `aws lambda put-function-concurrency --function-name dejaview-agent-dev
  --reserved-concurrent-executions 0` (blocks all agent invocations, api Lambda still serves
  reads) or deleting the Function URL (`aws lambda delete-function-url-config --function-name
  dejaview-api-dev`) to take the public endpoint down entirely.

## 9. Post-deploy smoke-test checklist

Run in order once §7 has actually executed:

1. **Health check.**
   ```bash
   curl -sS -i "$(aws cloudformation describe-stacks --stack-name dejaview-dev --region us-east-1 \
     --query "Stacks[0].Outputs[?OutputKey=='ApiFunctionUrl'].OutputValue" --output text)"
   ```
   Expect `200 {"status": "ok"}` (the router's `/`/`/health`/`/healthz` route, `api/router.py`).
2. **Fire a live chaos incident against the deployed API.**
   ```bash
   uv run python -m chaos.cli --count 1 --seed 20260721 \
     --base-url "<ApiFunctionUrl output, no trailing slash>" \
     --api-key "<the value in /dejaview/dev/api_key>"
   ```
   Confirm it returns a `201` with an `incident_id`, and that CloudWatch Logs for
   `dejaview-agent-dev` show the loop actually ran (`agent_handler_done` log line) — this
   requires Bedrock Anthropic access to be unblocked (§2.2); until then expect the loop to
   fail at the first `converse()` call, which is a known/expected gap, not a deploy defect.
3. **Confirm the dashboard renders the SC-1 story.** Open
   `https://<CloudFrontDomainName output>` — expect the incident board to load, the fired
   incident to appear, and (once Bedrock is unblocked and `chaos.seed` has been run against
   the prod cluster) clicking into a similar incident to show the memory panel citing the
   seeded `ANCHOR_INCIDENT` resolution with similarity ≥ 0.75 (`chaos/seed.py`,
   `tests/e2e/test_demo_scenario.py`'s live-URL variant).
4. **Confirm CORS is locked down, not `*`.**
   ```bash
   curl -sS -I -X OPTIONS "<ApiFunctionUrl>/incidents" \
     -H "Origin: https://evil.example.com" | grep -i access-control-allow-origin
   ```
   Expect the CloudFront domain (or nothing useful to `evil.example.com`), never `*` —
   SECURITY.md F4 deploy-gate item.
5. **Confirm the AWS Budgets alarm exists.**
   ```bash
   aws budgets describe-budgets --account-id "$(aws sts get-caller-identity --query Account --output text)"
   ```
   Expect `dejaview-dev-cost-guardrail` at the configured `$10` limit (PLAN.md M0.5 verification command).
6. **Confirm reserved concurrency is actually applied** (not just configured in the template):
   ```bash
   aws lambda get-function-concurrency --function-name dejaview-api-dev
   aws lambda get-function-concurrency --function-name dejaview-agent-dev
   ```
   Expect `5` and `3` respectively.
