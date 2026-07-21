-- infra/grants.sql
-- Least-privilege CockroachDB SQL user for the deployed Lambdas (PLAN.md §9 NFR-2,
-- SECURITY.md F2 — HIGH: "Least-privilege CRDB SQL user not implemented"). Provisioning
-- infra can't be run from this codebase (no cluster credentials here), so this file is the
-- code-owned artifact an fde/operator runs VERBATIM against the target cluster at
-- provision time, with the `ccloud`-provisioned ADMIN identity (never a Lambda credential).
--
-- Deliberately NOT executed by `memory/migrate.py` — schema DDL and privilege grants are
-- different concerns with different required identities (schema owner vs. admin), and
-- rerunning migrations must never accidentally touch grants.
--
-- Usage (after `memory/schema.sql` has already been applied — the GRANTs below target
-- tables that must already exist):
--   cockroach sql --url "$CRDB_ADMIN_DSN" -f infra/grants.sql
-- or paste into the CockroachDB Cloud SQL console.
--
-- After running, capture `SHOW GRANTS FOR dejaview_app;` in docs/ACCEPTANCE.md
-- (SECURITY.md §6 deploy-gate checklist) before wiring the Lambda DSN to this user.

-- Replace 'CHANGE_ME_STRONG_PASSWORD' with a freshly generated secret before running this
-- file. NEVER commit the real password — it belongs in SSM SecureString
-- /dejaview/db_password (PLAN.md §9 NFR-1), not in this repo.
CREATE USER IF NOT EXISTS dejaview_app WITH PASSWORD 'CHANGE_ME_STRONG_PASSWORD';

-- Table-level least privilege: SELECT/INSERT/UPDATE only, across all seven `dejaview`
-- application tables (memory/schema.sql). No DELETE (the app is append-only/soft-state by
-- design — no `memory/*_store.py` module ever issues a DELETE), no DDL, no
-- CREATEDB/CREATEROLE/admin. Schema migrations (`memory/migrate.py`) run under a
-- schema-owning identity, never under this runtime credential.
GRANT SELECT, INSERT, UPDATE ON TABLE dejaview.incidents        TO dejaview_app;
GRANT SELECT, INSERT, UPDATE ON TABLE dejaview.incident_events  TO dejaview_app;
GRANT SELECT, INSERT, UPDATE ON TABLE dejaview.memories         TO dejaview_app;
GRANT SELECT, INSERT, UPDATE ON TABLE dejaview.resolutions      TO dejaview_app;
GRANT SELECT, INSERT, UPDATE ON TABLE dejaview.agent_runs       TO dejaview_app;
GRANT SELECT, INSERT, UPDATE ON TABLE dejaview.agent_run_steps  TO dejaview_app;
GRANT SELECT, INSERT, UPDATE ON TABLE dejaview.api_usage        TO dejaview_app;

-- Verify least privilege BEFORE pointing any Lambda's DATABASE_URL at this user:
--   SHOW GRANTS FOR dejaview_app;
-- Expected: SELECT/INSERT/UPDATE on the seven dejaview.* tables above, and NOTHING else —
-- no CREATE*, no DROP, no GRANT, no admin/system privileges. Paste the output verbatim into
-- docs/ACCEPTANCE.md as the F2 remediation evidence.
--
-- If `memory/schema.sql` ever adds a new table, add a matching GRANT line here and re-run
-- this file (the CREATE USER is idempotent via IF NOT EXISTS; GRANT is idempotent too).
