# ADR-0003: Lambda Function URL, not API Gateway

## Context

The public ingest+read API needs one HTTPS endpoint judges can hit without holding AWS
credentials, protected by a single shared demo API key (NFR-10 — explicitly *not* a full
auth system; a hackathon demo, not a multi-tenant product). Two natural choices: a Lambda
Function URL, or API Gateway (REST or HTTP API) in front of the same Lambda.

## Decision

Use a Lambda **Function URL** (`AuthType: NONE`, app-level auth enforced in code via
`api/auth.py`'s constant-time `x-api-key` compare). Routing, CORS, and error-to-status-code
mapping all live in `api/router.py` rather than in infrastructure config.

## Consequences

**Positive:**
- Zero additional AWS resource to provision, configure, or pay for — Function URLs are free
  and native to Lambda.
- CORS is handled natively (`FunctionUrlConfig`), and the exact allowed origin is filled in
  from the CloudFront distribution created in the *same* SAM template
  (`infra/template.yaml`), so there's no manual two-step "deploy, then go add the CORS
  origin" dance.
- One fewer moving part between a judge's browser and the code that actually runs — easier
  to reason about, and easier to debug live.

**Negative / accepted trade-offs:**
- No built-in request throttling, usage plans, or per-route authorizers the way API Gateway
  provides out of the box. Mitigated by three independent layers: Lambda **reserved
  concurrency** (caps parallel executions, and therefore peak CockroachDB connections), a
  **per-API-key daily invocation ceiling** enforced in `api/ceiling.py` before any Bedrock
  call (429 before spend, backed by the `api_usage` table — itself in CockroachDB, which
  reinforces rather than undercuts the "memory" story), and an **AWS Budgets** cost alarm.
- No Cognito/IAM-authorizer integration if the project ever needed real multi-tenant auth —
  a deliberate non-goal here, not an oversight; explicitly out of scope per
  `REQUIREMENTS.md` §4.
- Because auth and CORS logic live in application code instead of infrastructure config,
  a mistake there is a code bug, not a config error caught by infra validation — offset by
  `tests/integration/test_api_read.py` and friends exercising the auth path directly.
