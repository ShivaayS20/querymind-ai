# PROGRESS — QueryMind AI

This file is updated at the end of every day. Status values: Not started · In progress · Done.

| Day | Topic | Status | Tests (passed / failed) | Notes |
| --- | --- | --- | --- | --- |
| 1 | Foundation: repo, Docker, schema, roles, RLS | Done | 58 / 0 | See "Day 1" below |
| 2 | Analytics views, auth, dataset API, isolation tests | Done | 93 / 0 | See "Day 2" below |
| 3 | Upload validation, staging load, job runner | Not started | | |
| 4 | Cleaning rules, core load, reconciliation, Olist load | Not started | | |
| 5 | sqlguard + metric registry + metrics/dashboard API | Not started | | |
| 6 | Root-cause analysis engine | Not started | | |
| 7 | LLM layer, question understanding, LangGraph, audit | Not started | | |
| 8 | Ad-hoc Text-to-SQL, evidence, verifier, /ask | Not started | | |
| 9 | Forecasting, anomalies, benchmark and evaluation | Not started | | |
| 10 | React frontend, demo checklist, README, Definition of Done | Not started | | |

## Day 1 — Foundation (2026-12-13)

**Checklist**
- [x] Health endpoint returns OK for both engines: `{"status":"ok","databases":{"app_rw":"ok","analyst_ro":"ok"}}`
- [x] All Day 1 tests pass: `docker compose exec api pytest -q` → **58 passed, 0 failed** (1 third-party DeprecationWarning from starlette's TestClient)
  - `test_constraints.py` 16 · `test_permissions.py` 21 · `test_rls.py` 14 · `test_migrations.py` 6 · `test_health.py` 1
- [x] Ruff clean: `docker compose exec api ruff check .` → All checks passed
- [x] CI workflow `.github/workflows/ci.yml` runs the same steps (init script → `alembic upgrade head` → ruff → pytest) against a `postgres:16` service. Written but not yet run on GitHub: the repo has no remote yet.
- [x] `alembic current` → `0001_foundation (head)`

**Also checked by hand:** after the test run, no `qm_test_*` databases remain. `set_config` EXECUTE is held only by `postgres`, `qm_owner` and `app_rw`. PUBLIC has only CONNECT on `querymind` (no TEMP).

## Day 2 — Analytics views, auth, dataset API (2026-12-13)

**Checklist**
- [x] Views return the hand-calculated values for both capability variants (`test_views.py`: dataset A Olist-like `unknown`, dataset B `present` with refunds and discounts).
- [x] Every isolation test passes (`test_isolation.py`): bound to A, no rows of B through any view; no context → error; `set_config` refused; direct `core` access refused; `dataset_id` must be a positive `int`.
- [x] Auth and dataset routes work with the shared error shape (`test_auth_api.py`).
- [x] `docker compose exec api pytest -q` → **93 passed, 0 failed**. `ruff check .` clean.
- [x] Manual check: `POST /api/auth/login` as `demo@querymind.local` returns a token, `/api/auth/me` returns the user, and a wrong password returns `{"error":{"code":401,"message":"invalid email or password","details":null}}`.

**Notes**
- `error.code` is the HTTP status as an integer (spec §12 lists the codes as numbers).
- `region` in the views is the macro-region code (N, NE, CO, SE, S).
- The demo user is seeded at startup (lifespan) from `DEMO_EMAIL` / `DEMO_PASSWORD`, which are added to `.env.example`. If the user already exists, it is left unchanged.
- The engines in `app/db.py` are now created lazily, so tests can point the app at their throwaway database.
- `ruff format` was applied to the backend.

## Deviations from spec

- **Role defaults and the `set_config` privilege are set in `backend/db-init/01-init.sh`, not in the Alembic migration** (Day 1 lists them under migrations). `ALTER ROLE … SET` needs CREATEROLE, and changing `set_config`'s ACL needs the function owner (the superuser). `qm_owner` is deliberately neither. Spec §5.1 allows `postgres` for one-time setup. The `set_config` revoke is applied to `template1` before the app database is created, so every database created later (including test databases) inherits it.
- **`qm_owner` has `CREATEDB`** so the test suite can create and drop a throwaway database per session (Day 1 §5 option). It still has `NOSUPERUSER NOBYPASSRLS NOCREATEROLE`.
- **Alembic refuses to run as a superuser** (guard in `migrations/env.py`). This is an addition, not a change: superuser-owned owner-rights views would bypass RLS.
- **Choices the spec leaves open:** `audit_runs.run_id` is a `uuid`. `customers.state` has an FK to `geo_regions`. `refunds (dataset_id, order_id, line_number)` has an FK to `order_items`, checked only when `line_number` is set. `audit_queries.validation_status` ∈ {passed, rejected}. `eval_results` stores pass flags as `pass_flags jsonb`.

## New dependencies (with reason)

- Day 2: `pyjwt` — JWT signing and verification (named in the Day 2 plan). Password hashing uses stdlib `hashlib.scrypt`.
- Day 1 baseline as listed in the Day 1 plan: fastapi, uvicorn[standard], pydantic-settings, sqlalchemy, psycopg[binary], alembic, pytest, httpx, ruff. Pinned in `backend/pyproject.toml`.

## Open items

- The CI workflow has not run on GitHub yet (no remote). Run it after the first push.
- The local `.env` was generated locally with random passwords. Keep it, or replace the values **before** wiping `pgdata`, because roles are only created on the first start of an empty volume.

## Measured results (fill only from real runs)

| Measure | Value | Source (command / run id) |
| --- | --- | --- |
| Olist rows loaded per table | | |
| Reconciliation summary | | |
| SQL execution success | | |
| Metric/RCA answer correctness | | |
| Ad-hoc answer correctness | | |
| Unsupported-claim rate (first drafts) | | |
| Unsafe SQL rejected | | |
| p50 / p95 latency | | |
| Forecast MAE / RMSE vs baseline | | |
