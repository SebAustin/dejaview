# DejaView

**An incident-response agent that never forgets.**

DejaView is an on-call triage copilot built for the CockroachDB × AWS "Build with Agentic
Memory" hackathon. When a new incident fires, it embeds the incident, runs a **distributed
vector search over CockroachDB** for similar past incidents, and proposes a diagnosis and
remediation — **citing the prior incident and its similarity score**, never hiding the
evidence. Every resolution becomes new memory the moment it's recorded, and the agent's own
execution state is checkpointed into CockroachDB step by step, so a killed process resumes
mid-triage instead of starting over. The theme isn't a slogan here: CockroachDB is the *only*
datastore in the system, and it holds both the agent's semantic memory (what it has learned)
and its own execution memory (where it left off).

<!-- screenshot: incident board (list view, active incidents grouped, dark "mission control" theme) -->
<!-- screenshot: incident detail — recalled memories panel mid-choreography, similarity score visible -->
<!-- screenshot: incident detail — reasoning timeline with tool calls and state transitions -->

**Status:** runs fully locally today (verified end-to-end below). Cloud deployment (AWS
Lambda + S3/CloudFront + a CockroachDB Cloud cluster) is prepared as code
(`infra/template.yaml`, validated with `sam validate --lint`) but has **not been deployed
yet** — it's pending CockroachDB Cloud cluster provisioning and an AWS Bedrock Anthropic
model-access approval. Live demo URL: `<DEPLOYED_URL_PENDING>`.

---

## Quickstart (local, no AWS account required)

This is the primary "try it now" path. Everything below runs against a local CockroachDB
binary with a deterministic, no-network-calls fake LLM client — no AWS credentials needed.

### Prerequisites

- Python 3.13+ and [`uv`](https://docs.astral.sh/uv/)
- A local `cockroach` binary (tested against v26.2.3) — `brew install cockroachdb/tap/cockroach`
  or see [cockroachlabs.com/docs/releases](https://www.cockroachlabs.com/docs/releases)
- Node.js + `npm` (for the dashboard, `web/`)

### 1. Install dependencies

```bash
uv sync --all-groups
```

### 2. Start a local CockroachDB node

```bash
cockroach start-single-node --insecure --store=/tmp/dejaview-crdb
```

In another terminal:

```bash
cockroach sql --insecure -e "CREATE DATABASE dejaview;"
```

### 3. Configure environment

```bash
cp .env.example .env
# Edit .env: at minimum set
#   DATABASE_URL=postgresql://root@localhost:26257/dejaview?sslmode=disable
#   API_KEY=<any-local-value>
export $(grep -v '^#' .env | xargs)   # or use direnv / your own loader
```

### 4. Apply the schema (incl. the vector index)

```bash
make migrate
```

This applies `memory/schema.sql` and polls `SHOW JOBS` until the background vector-index
build finishes.

### 5. Run the demo

```bash
make demo-local
```

This seeds a believable ~14-day incident history (`chaos/seed.py`, deterministic fake
embeddings by default), starts the local API server at `http://127.0.0.1:8080`, then fires
the SC-1 story: a new "checkout-api connection pool exhausted, again" incident is posted
through the real ingest API, the real agent loop runs against the real CockroachDB, and it
recalls the seeded precedent. A verified sample run from this repo:

```
[4/4] Demo scenario complete:
      incident B:                    0a3f9609-6974-4352-b8a7-e3705741a90d
      cited precedent (incident A):  3bfe9cb6-eefe-4375-b2e4-a94709bc7a1f
      similarity:                    0.9683
      final incident state:          awaiting_human
```

The server keeps running afterward — `curl -H "x-api-key: $API_KEY" http://127.0.0.1:8080/incidents`
or point the dashboard at it (next step). Fire more incidents with
`uv run python -m chaos.cli --base-url http://127.0.0.1:8080 --api-key "$API_KEY"`.

To use real AWS Bedrock (Titan embeddings + Claude reasoning) instead of the deterministic
fake client, set `AWS_LIVE=1` before running (needs AWS credentials with
`bedrock:InvokeModel`; see [Which AWS services](#which-aws-services-we-used-and-how) for the
Claude-access caveat).

### 6. Run the dashboard against the local API

In a new terminal:

```bash
cd web
npm install
cp .env.example .env.local
# edit .env.local: VITE_MOCK=0, VITE_API_BASE_URL=http://127.0.0.1:8080, VITE_API_KEY=<the same API_KEY>
npm run dev
```

Open the printed local URL — the incident board shows the seeded history plus the demo
incident, and its detail page shows the recalled-memory panel with the similarity score.
(The dashboard also has a zero-backend mock mode — `VITE_MOCK=1`, the `.env.example`
default — that replays the same story from an in-memory fixture if you just want to see the
UI.)

---

## Architecture

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the full component diagram, data flow,
data model, and the CockroachDB-specific gotchas we hit. Short version: two Python Lambda
handlers (`api/`, an ingest+read API; `agent/`, a step-checkpointed Bedrock tool-use loop)
share one Python package (`memory/`) that is the *only* code allowed to touch SQL, plus a
static React dashboard (`web/`) and a local chaos simulator (`chaos/`).

---

## Which CockroachDB tools we used, and how

This is a judged checklist item — an honest accounting, including what we did **not** get to:

| Tool | Status | Evidence |
|---|---|---|
| **1. Distributed Vector Indexing** | ✅ **Genuinely used, in the production code path, verified.** | `memory/schema.sql` defines `CREATE VECTOR INDEX memories_embedding_cos_idx ON dejaview.memories (embedding vector_cosine_ops)` — every incident triage calls `memory/vector_store.py::recall`, which issues `ORDER BY embedding <=> $1 LIMIT $2` against it. `tests/integration/test_vector_index.py::test_explain_shows_vector_index_scan_not_full_scan` asserts `EXPLAIN` shows a real index scan, not a full table scan. We independently re-ran that `EXPLAIN` locally while writing this doc and got:<br>`• vector search` `table: memories@memories_embedding_cos_idx` `target count: 5` (under a lookup join) — no full scan. A plain `CREATE VECTOR INDEX` (no opclass) silently defaults to L2 and full-scans a cosine query; see [ADR-0004](docs/adr/0004-vector-cosine-ops-opclass.md). |
| **2. `ccloud` CLI** | ❌ **Not used yet — honestly incomplete.** | `ccloud` v0.8.23 is installed locally but was never authenticated during this build, and no cloud cluster was ever provisioned or connected to (`memory/certs/` is empty except a placeholder `.gitkeep`). All verification in this repo (schema, vector index, recall, resumability) ran against a **local single-node `cockroach` binary**, not CockroachDB Cloud. `infra/grants.sql` (a plain SQL least-privilege-grants script, run via `cockroach sql`, not `ccloud`) is prepared for whoever provisions the real cluster. Cloud provisioning is pending the user's CockroachDB Cloud account access. |
| **3. Managed MCP Server** | ❌ **Not used.** | No MCP config file (e.g. `.mcp.json`) exists anywhere in this repo. Development did not use a CockroachDB MCP server for schema inspection in this session. |
| **4. Agent Skills Repo** | ✅ **Genuinely used, substantive.** | The `cockroachdb-developer` agent skill was used to review our actual `memory/schema.sql`, `memory/retry.py`, `memory/connection.py`, `memory/vector_store.py`, and `agent/persist.py` — not a rubber stamp: the review spun up a real local cluster, applied our schema verbatim, and reproduced findings with live `EXPLAIN` output. Full writeup at [`docs/COCKROACHDB_REVIEW.md`](docs/COCKROACHDB_REVIEW.md), including 6 real findings (a missing index causing a full scan, a lease-fencing gap under concurrent Lambda invocation, and a filtered-recall index-usage gotcha), all severity MEDIUM/LOW/none CRITICAL/HIGH, and confirmation of what the codebase already got right (idempotent checkpoint writes, correct 40001 retry semantics, the vector opclass choice). Three of the findings were fixed on the strength of that review — see the commits referencing "COCKROACHDB_REVIEW.md" in git log. |

**Net: 2 of 4 tools are genuinely evidenced in the shipped system** — the vector index (production
hot path) and the Agent Skills-driven schema/query review (development-time, but substantive and
cited). We're surfacing the other two plainly rather than papering over them: the `ccloud` CLI and
the Managed MCP Server were part of the plan (see `PLAN.md` §6) but did not happen in this build —
both are gated on cloud-account access that was still pending when this doc was written.

---

## Which AWS services we used, and how

| Service | Status | Detail |
|---|---|---|
| **Bedrock — Titan Embed Text v2** (`amazon.titan-embed-text-v2:0`) | ✅ Live-verified. | Embeds incident text and resolution text into the 1024-dim normalized vectors CockroachDB indexes (`agent/bedrock_client.py::embed`). Verified live against the real AWS account per `PLAN.md` §11: returns 1024 floats, correctly normalized. `make smoke-bedrock` re-checks this. |
| **Bedrock — Claude (Sonnet 4.6, Converse + tool use)** | ⚠️ Built and wired, access pending during development. | `agent/loop.py` drives a bounded Converse tool-use loop (`agent/bedrock_client.py::converse`) against `us.anthropic.claude-sonnet-4-6` (the cross-region inference-profile prefix is required — the bare model id fails with "on-demand throughput isn't supported"). Anthropic model access on this AWS account was **blocked pending an AWS "use case details" form** for the duration of this build (Titan was unaffected). `scripts/smoke_bedrock.py` detects and reports that exact condition rather than masking it. Every test and `make demo-local` run uses a deterministic fake client (`agent/fake_client.py`) instead — same tool-calling contract, no network, no cost, fully reproducible. |
| **Lambda** | 🔧 Prepared, not deployed. | `agent/handler.py` / `api/app.py` are the two Lambda entrypoints (async agent loop; public ingest+read API via a **Function URL**, not API Gateway — see [ADR-0003](docs/adr/0003-lambda-function-url-over-api-gateway.md)). `infra/template.yaml` (AWS SAM) defines both functions, least-privilege IAM roles, reserved concurrency, and passed `sam validate --lint`. Not yet deployed — see [runbook](docs/runbook.md) for the prepared deploy path. |
| **S3 + CloudFront** | 🔧 Prepared, not deployed. | `infra/template.yaml` provisions an OAC-restricted S3 bucket (no public bucket policy) behind CloudFront with a locked-down CSP and security headers, for the static `web/` build. Not yet live. |
| **SSM Parameter Store** | 🔧 Prepared, not deployed. | The DSN and API key are read via CloudFormation `{{resolve:ssm-secure:...}}` dynamic references in `infra/template.yaml`, never as literals in the template or in Lambda env-var config at rest. |
| **AWS Budgets** | 🔧 Prepared, not deployed. | `infra/template.yaml` provisions a monthly `AWS::Budgets::Budget` cost alarm (default $10) with actual + forecasted notifications. |

---

## Tech stack

- **Backend:** Python 3.13, `psycopg[binary]` 3 (CockroachDB driver), `boto3` (Bedrock),
  `pydantic` (request validation), `aws-lambda-powertools` (structured logging), `uv`
  (packaging/lockfile).
- **Database:** CockroachDB (local single-node for dev/CI; CockroachDB Cloud serverless
  planned for deploy), sole datastore — no cache, no queue.
- **Agent:** AWS Bedrock Converse API (Claude Sonnet 4.6 reasoning, Titan Embed Text v2
  embeddings), a bounded tool-use loop checkpointed into CockroachDB every step.
- **Frontend:** React 19 + Vite + TypeScript, hand-built components (no UI framework),
  `react-router-dom`, polling-based live updates (no websockets — Lambda Function URLs don't
  support them).
- **Testing:** `pytest` + `pytest-cov` (Python), `vitest` + Testing Library (web), a local
  `cockroach` binary for integration tests (no Docker).
- **CI:** GitHub Actions — lint, unit tests, integration tests with a real local CockroachDB
  and an 80% coverage gate, a `web` job (tsc/oxlint/vitest/build), dependency audit
  (`pip-audit` + `npm audit --omit=dev`), and a pinned `gitleaks` secret scan.
- **IaC (prepared):** AWS SAM (`infra/template.yaml`).

---

## Project layout

```
dejaview/
├── agent/       # Bedrock Converse tool-use loop, tools, prompts, fake+real LLM clients
├── api/         # Lambda-shaped ingest/read/action handlers, routing, auth, validation
├── memory/      # schema.sql, migrations, connection/retry, vector store, all table stores
├── web/         # React + Vite + TypeScript dashboard (see web/README.md)
├── chaos/       # incident simulator (6 scenario classes), seed corpus, SC-1 demo sequence
├── scripts/     # make demo-local, make smoke-bedrock entrypoints
├── infra/       # AWS SAM template (prepared, not yet deployed), CRDB grants script
├── tests/       # unit/ integration/ e2e/
├── docs/        # this documentation set
├── PLAN.md, REQUIREMENTS.md, SECURITY.md, ASSUMPTIONS.md   # design/process record
└── README.md, LICENSE (MIT), .env.example, pyproject.toml, uv.lock
```

---

## Testing

```bash
make ci        # lint + format-check + full coverage-gated test suite + dependency audit
```

`make ci` runs `ruff check`, `ruff format --check`, `pytest --cov` (unit + integration
together, an 80% gate on `memory/` + `agent/` + `api/`), and `pip-audit`. See the verbatim
`make ci` output captured in this repo's build log for the current pass/fail counts and
coverage percentage.

`.github/workflows/ci.yml` also runs a `web` job (`npm ci`, `npx tsc -b --noEmit`,
`npm run lint` (oxlint), `npm run test` (vitest, 119 tests / 13 files), `npm run build`), an
`e2e` job (`npm run test:e2e` — 18 Playwright tests in real Chromium that gate the responsive
breakpoints and a11y regressions, with the browser binary cached on the lockfile hash), and a
`secrets` job (`gitleaks`, pinned by action SHA and `GITLEAKS_VERSION`, scanning the push/PR commit range) —
closing SECURITY.md F5. The `security` job also runs `npm audit --omit=dev` in `web/`
alongside `pip-audit`. That gate caught a real finding while it was being wired in —
`react-router`/`react-router-dom` < 7.18.2 had a HIGH-severity advisory
([GHSA-qwww-vcr4-c8h2](https://github.com/advisories/GHSA-qwww-vcr4-c8h2)) — since fixed by
bumping the dependency to `7.18.2`; `npm audit --omit=dev` now reports 0 vulnerabilities. The
gate stayed deliberately blocking (not silenced) the whole time the finding was open, exactly
so it couldn't be missed.

Other useful targets: `make test-unit` (fast, no DB), `make test-integration` (needs a local
`cockroach` binary or `TEST_DATABASE_URL`), `make coverage`, `make lint`, `make audit`,
`make baseline` (see below).

---

## Memory vs. no-memory baseline (PLAN.md §12)

```bash
make baseline   # needs DATABASE_URL/API_KEY set and the schema already migrated
```

Automates the comparison PLAN.md §12 designed but never automated: `chaos/baseline.py` runs
the SAME incident through the real agent loop twice against the SAME seeded CockroachDB —
once with `search_memory` genuinely used, once with it genuinely withheld from the model's
`toolConfig` — and prints a side-by-side comparison table plus a machine-readable JSON
report (`--json-out`). `tests/e2e/test_baseline_comparison.py` asserts the qualitative claim
against a real local cluster: the memory-enabled arm recalls the seeded precedent above the
similarity threshold and its remediation genuinely quotes the historical fix text; the
no-memory arm cites nothing and reasons only from the incident report. A real captured run:

```
cited prior incident    yes                   no
top similarity          0.9683                n/a
search_memory called    yes                   no
steps taken              4                     3
final incident state    awaiting_human        awaiting_human
```

**The control is a real one, not a structural one.** `agent/loop.py::run_agent_loop` takes a
`tool_names` parameter that genuinely narrows the `toolConfig` handed to the model's
`converse()` call; the no-memory arm runs with `search_memory` excluded from that set, so its
schema is actually absent from what the model is offered — not merely "the fake client
chooses not to call it." As defense in depth, `agent.tools.execute_tool` also rejects a
withheld tool the model calls anyway with an error tool result (never a crash);
`tests/integration/test_agent_loop_robustness.py` proves this with a client that tries to
call `search_memory` despite it being withheld and asserts no vector recall occurs.

`chaos.seed.seed_database` is idempotent by default: repeated `make baseline` runs against
the SAME already-seeded database replace the prior corpus instead of accumulating duplicate
near-identical incidents (which used to be able to push the historical fix's memory row out
of the recall window and degrade the memory arm's remediation to quoting the symptom instead
of the fix). `tests/e2e/test_baseline_comparison.py` includes a test that runs the full
comparison twice against the same database and asserts the memory arm still cites the
correct historical fix both times.

---

## License

[MIT](LICENSE) © 2026 Sebastien Henry.
