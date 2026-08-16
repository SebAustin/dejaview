.PHONY: sync lint format format-check test-unit test-integration test coverage audit ci migrate smoke-bedrock api-local seed demo-local demo-video baseline build-ApiFunction build-AgentFunction build-SweeperFunction

# One-time / per-dependency-change environment sync.
sync:
	uv sync --all-groups

lint:
	uv run ruff check .

format:
	uv run ruff format .

format-check:
	uv run ruff format --check .

# Pure-logic + mocked-DB tests only — no live CockroachDB required. Fast feedback loop;
# NOT the coverage gate (see `coverage` below) — store-module SQL paths are exercised by
# the integration suite against a real cluster, not re-mocked here (PLAN.md §8).
test-unit:
	uv run pytest -m "not integration" -q

# Requires a `cockroach` binary on PATH (or TEST_DATABASE_URL pointing at a live cluster).
test-integration:
	uv run pytest -m integration -q

# Full suite (unit + integration), matches local dev machines with `cockroach` installed.
test:
	uv run pytest -q

# The NFR-6/SC-5 coverage gate (>=80% overall: memory/ + agent/ + api/), measured over the
# FULL suite (unit + integration together) — see Makefile/CI comments for why.
coverage:
	uv run pytest --cov --cov-report=term-missing

# Dependency vulnerability scan (SECURITY.md F5) — scans every package pinned in uv.lock
# (runtime + dev) for known CVEs and fails on any finding.
audit:
	uv run pip-audit

# Apply memory/schema.sql (incl. the cosine-opclass vector index) and wait for the
# background index-build job. DATABASE_URL must be set (see .env.example).
migrate:
	uv run python -m memory.migrate

# Live Bedrock smoke test — NOT part of `ci`/the test gate. Needs real AWS credentials;
# costs a few cents. Degrades gracefully if Anthropic access is still pending (PLAN.md R3b).
smoke-bedrock:
	uv run python -m scripts.smoke_bedrock

# Local dev API server (no Lambda). DATABASE_URL/API_KEY must be set (see .env.example).
api-local:
	uv run python -m api.local_server

# Seed a believable historical incident corpus (FR-11). DATABASE_URL must be set/migrated.
seed:
	uv run python -m chaos.seed

# The full local SC-1 demo (M5): boots the local API server, seeds the corpus, fires the
# "resolve A -> similar B -> cites A" scenario, and leaves the server running. Mock-free of
# AWS cost by default (agent.fake_client); set AWS_LIVE=1 to swap in real Bedrock/Titan.
# DATABASE_URL/API_KEY must be set and the schema already migrated (`make migrate`).
demo-local:
	uv run python -m scripts.demo_local

# Recording-paced presenter mode (scripts/demo_video/): the full hackathon story — seeded
# corpus, the vector-index EXPLAIN proof, a new incident, the agent's recall + proposed fix,
# the memory-vs-no-memory comparison, a real kill/resume, and the resolution that creates a
# new recallable memory — as 8 paced, banner'd beats against a real local CockroachDB, with
# structured-log noise suppressed for legibility. Leaves the local API server running
# afterward. Pass ARGS="--no-pause --json-out /path/to/evidence.json" for CI/gate runs or to
# capture machine-readable evidence. DATABASE_URL/API_KEY must be set and the schema already
# migrated (`make migrate`).
demo-video:
	uv run python -m scripts.demo_video $(ARGS)

# Memory-vs-no-memory baseline comparison (PLAN.md §12, chaos/baseline.py): runs the same
# SC-1-anchored incident through the real agent loop twice — search_memory genuinely offered,
# then genuinely withheld from toolConfig (agent.loop.run_agent_loop's tool_names, not just a
# fake client choosing not to call it) — against the SAME local CockroachDB, idempotently
# re-seeded, and prints a side-by-side comparison table. Deterministic fake LLM client only
# (see chaos/baseline.py's module docstring) — no AWS/Bedrock credentials or cost required.
# DATABASE_URL/API_KEY must be set and the schema already migrated (`make migrate`).
baseline:
	uv run python -m chaos.baseline

# The mandatory pre-done gate: lint + format check + full coverage-gated test suite + audit.
ci: lint format-check coverage audit

# --- AWS SAM custom build targets (infra/template.yaml Metadata: BuildMethod: makefile) ---
# Invoked by `sam build` as `make build-<FunctionLogicalId>`, cwd = this repo root (the
# functions' CodeUri), with $ARTIFACTS_DIR set to the per-function build output directory.
# Cross-installs manylinux2014_x86_64/cp313 wheels directly via pip (PLAN.md §2.5) — no
# Docker/`--use-container` required — and copies only the packages each function actually
# imports, instead of `sam build`'s default "copy the whole CodeUri tree" behavior (which
# would drag in web/, tests/, chaos/, docs/, uv.lock, etc.; `.samignore` is not reliably
# honored by `sam build`'s CopySource step, so this Makefile builder replaces it).
build-ApiFunction:
	python3 -m pip install -r requirements.txt \
		--platform manylinux2014_x86_64 --implementation cp --python-version 3.13 \
		--abi cp313 --only-binary=:all: -t "$(ARTIFACTS_DIR)"
	cp -r api "$(ARTIFACTS_DIR)/api"
	cp -r agent "$(ARTIFACTS_DIR)/agent"
	cp -r memory "$(ARTIFACTS_DIR)/memory"

# agent/handler.py + agent/loop.py never import api/ — no need to ship it here.
build-AgentFunction:
	python3 -m pip install -r requirements.txt \
		--platform manylinux2014_x86_64 --implementation cp --python-version 3.13 \
		--abi cp313 --only-binary=:all: -t "$(ARTIFACTS_DIR)"
	cp -r agent "$(ARTIFACTS_DIR)/agent"
	cp -r memory "$(ARTIFACTS_DIR)/memory"

# agent/sweeper_handler.py needs the exact same agent/+memory/ footprint as AgentFunction —
# a separate target only because SAM's makefile BuildMethod requires one literally named
# build-<LogicalId> (infra/template.yaml SweeperFunction).
build-SweeperFunction:
	python3 -m pip install -r requirements.txt \
		--platform manylinux2014_x86_64 --implementation cp --python-version 3.13 \
		--abi cp313 --only-binary=:all: -t "$(ARTIFACTS_DIR)"
	cp -r agent "$(ARTIFACTS_DIR)/agent"
	cp -r memory "$(ARTIFACTS_DIR)/memory"
