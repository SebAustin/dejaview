.PHONY: sync lint format format-check test-unit test-integration test ci migrate smoke-bedrock api-local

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

# Apply memory/schema.sql (incl. the cosine-opclass vector index) and wait for the
# background index-build job. DATABASE_URL must be set (see .env.example).
migrate:
	uv run python -m memory.migrate

# Live Bedrock smoke test — NOT part of `ci`/the test gate. Needs real AWS credentials;
# costs a few cents. Degrades gracefully if Anthropic access is still pending (PLAN.md R3b).
smoke-bedrock:
	uv run python scripts/smoke_bedrock.py

# Local dev API server (no Lambda). DATABASE_URL/API_KEY must be set (see .env.example).
api-local:
	uv run python -m api.local_server

# The mandatory pre-done gate: lint + format check + full coverage-gated test suite.
ci: lint format-check coverage
