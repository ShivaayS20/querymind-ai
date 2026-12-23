# PROGRESS — QueryMind AI

This file is updated at the end of every day. Status values: Not started · In progress · Done.

| Day | Topic | Status | Tests (passed / failed) | Notes |
| --- | --- | --- | --- | --- |
| 1 | Foundation: repo, Docker, schema, roles, RLS | Done | 58 / 0 | See "Day 1" below |
| 2 | Analytics views, auth, dataset API, isolation tests | Done | 93 / 0 | See "Day 2" below |
| 3 | Upload validation, staging load, job runner | Done | 121 / 0 | See "Day 3" below |
| 4 | Cleaning rules, core load, reconciliation, Olist load | Done | 177 / 0 | Olist loaded 2026-12-14; see "Day 4" below |
| 5 | sqlguard + metric registry + metrics/dashboard API | Done | 309 / 0 | See "Day 5" below |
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

## Day 3 — Upload validation, staging load, job runner (2026-12-13)

**Checklist**
- [x] Upload validation behaves as in §6.2 (`test_upload_api.py`, 15 tests): wrong extension → 400, fake XLSX → 400, file over the limit → 413, total over the limit → 413, more than 6 files → 400, missing file → 422, missing column → 422 (lists `freight_value`), non-UTF-8 CSV → 400, sellers file → 422 "not used by olist_v1", duplicate name → 409. A valid upload (CSV, or with an XLSX file) creates the dataset, 6 files and a queued job. A simulated DB failure after storing leaves no rows and no files.
- [x] Staging loads through the job runner (`test_runner.py`, 14 tests): concurrent claims are unique, stale → requeued, third stale attempt → failed "interrupted repeatedly", deterministic error → failed with no retry and staging cleared, transient error → requeued until 3 attempts, `load_staging` is idempotent (same counts twice), and retry requeues only failed jobs (409 otherwise, 409 when files are missing).
- [x] Restart recovery works, both in tests and manually. Manual run on the live stack:
  - I uploaded the fixture CSVs (`scratch_upload.py`) → `202 {dataset_id: 1, job_id: 1}`. The job loaded staging and stopped at the Day 3 stub: `failed / validate / attempt 1`.
  - I then set the job to `running` with a 10-minute-old heartbeat and ran `docker compose restart api`. The log showed `stale jobs: 1 requeued, 0 failed`, and the job re-ran as attempt 2.
- [x] `pytest -q` → **121 passed, 0 failed**. Ruff clean.

**Notes and deviations**
- **Size limits:** Starlette parses the multipart body (into spooled temporary files) before the route runs. So the total limit is also checked early, from `Content-Length` in a middleware (413). The per-file and total limits are then enforced while each file is streamed to `UPLOAD_DIR`.
- **Error codes:** unsupported type, a fake XLSX, a non-UTF-8 CSV and too many files return 400 (the spec's code list has no 415). A dataset name that already exists returns 409.
- **Required columns:** for products, only `product_id` and `product_category_name` are required. Every other Olist column is kept in staging if present (NULL otherwise). Empty CSV cells are stored as NULL.
- **Staging key:** each staging table has the PK `(dataset_id, source_row)`, which also serves as the `dataset_id` index.
- **Job errors:** any error other than `DeterministicIngestionError` is treated as transient and requeued until `max_attempts`.
- **Retry and delete:** a manual retry resets `attempt` to 0. `DELETE` is refused with 409 while a job is running, and also removes the stored upload folder.
- **Dev helper:** `backend/scratch_upload.py` uploads a folder of files to the running API and prints the job's progress.

## Day 4 — Validation rules, core load, reconciliation (2026-12-13)

**Checklist**
- [x] **The Olist dataset is `ready`** (2026-12-14, dataset 2, `olist-full`). The 6 Kaggle CSVs were uploaded through `POST /api/datasets` and the job succeeded at `load_core` on attempt 3. Attempts 1 and 2 were lost to the planner-statistics bug below and to a code reload. The successful attempt ran from 17:02:44 to 17:03:02 UTC (17.6 s).
- [x] The quality report and reconciliation summary are returned (`GET /api/datasets/{id}/quality`, covered by `test_load_core.py::test_quality_endpoint`).
- [x] **Real counts recorded** (see "Measured results"):
  - Every file loaded with 0 rows rejected: customers 99,441 · orders 99,441 · order items 112,650 · payments 103,886 · products 32,951 · category translation 71.
  - `core`, after the dedupe by `customer_unique_id`: customers 96,096 · orders 99,441 (98,207 valid) · order items 112,650 · payments 103,886 · products 32,951 · refunds 0.
  - Coverage 2016-09-04 → 2018-10-17. 22 complete months: 2016-10, 2016-12, and every month from 2017-01 to 2018-08. Capabilities: refunds, discounts and tax all `unknown`.
  - Quality issues:
    - warning: `missing_category` 610 (defaulted to `unknown`), `order_without_items` 8 (valid orders, kept);
    - info: `order_without_items` 767 (cancelled/unavailable), `untranslated_category` 13, `delivered_without_delivered_at` 8.
  - Reconciliation: matched 98,400 · overpaid_installments 235 · mismatch 25 · invalid_payment 5 · no_payments 1 · no_items 775 (767 invalid + 8 valid). Dataset warning **false**: mismatch rates are 0.025% of valid orders and 0.0013% of the amount.
- [x] All tests pass: `pytest -q` → **174 passed, 0 failed**, and **177 passed, 0 failed** with the planner-statistics fix and its 3 tests. Ruff clean.
  - `test_validate_rules.py` (22): one fixture per §6.4 rule. Covers exact duplicate → dropped; key conflict → quarantined; required cast failure → quarantined below the threshold, and the job fails above 1%; missing required value; optional cast failure → defaulted; invalid status; negative item and payment amounts; 3 orphan kinds; delivered without `delivered_at` → kept/info; missing category → `unknown`/warning; untranslated → kept/info; unknown state → NULL/warning; orders without items (info if cancelled, warning if valid); zero valid orders → job fails; idempotency.
  - `test_load_core.py` (9): counts and status. Customer dedupe, where the most recent order's state wins (U1 → RJ). Olist `customer_id` → `customer_unique_id` with `source_customer_ref` kept. Item mapping (qty 1, discount and tax NULL). Category translated / untranslated / missing. A crash before commit leaves `core` empty and the dataset not ready. A rerun gives identical counts. A superseded attempt is rolled back.
  - `test_reconciliation.py` (15): every class. 0.05 → matched, 0.06 → mismatch. Overpaid with credit-card installments → `overpaid_installments`; without installments → mismatch. No payments, invalid payment (unknown type / amount 0), no items (cancelled info / valid warning). Dataset-level thresholds at and above 1% / 0.5%.
  - `tests/unit/test_completeness.py` (7): a sparse final month is partial; a month past `coverage_end` is partial; the first 3 months are compared with months 4–6; a zero-order gap month.
  - `test_runner.py`: a job now runs end to end to `ready` / `succeeded`.
- Manual check on the live stack: retrying the Day 3 fixture dataset (id 1) ran it to `ready`, `job succeeded / load_core / attempt 1`. Coverage 2018-01-10 → 2018-02-12, complete months `[2018-01-01]`, capabilities all `unknown`, reconciliation `matched: 3`, no warning.

**Notes and deviations**
- **Payment orphans:** besides the 3 orphan rules in §6.4, payments whose order is missing are quarantined (`orphan_payment_order`). `core.payments` has an FK to orders, so they cannot be loaded.
- **Unknown state:** a customer state that is not one of the 27 in `geo_regions` is set to NULL (`unknown_state`, warning, defaulted), because `core.customers.state` has an FK to `geo_regions`.
- **Cast-failure rate:** measured per staging table (rows with any required-column failure ÷ rows excluding exact duplicates). Above 1% raises `DeterministicIngestionError`. Optional columns (approved, carrier, delivered and estimated dates) are set to NULL instead (`cast_failure_optional`, info).
- **Duplicates first:** exact duplicates are dropped before key conflicts are checked, so a repeated identical row is not a conflict.
- **Reconciliation storage:** one `reconciliation` issue row per class (`affected_rows` = orders, `amount` = Σ|diff|, `details.sum_diff`), with `no_items` split by validity. Plus one `reconciliation_dataset` row holding the warning flag and rates. The rates use valid orders only.
- **First 3 months:** each is compared with the median of months 4–6, which is how I read the §6.4 rule.
- **Customer row counts:** `rows_loaded` / `rows_rejected` per file count staging rows. For customers, `rows_loaded` counts staging rows before the dedupe by `customer_unique_id`.
- **Job ownership:** `load_core` marks the job `succeeded` inside its own transaction, and rolls back if the job is no longer running under the same attempt.
- **Planner statistics (found on the real Olist load, 2026-12-14):** right after `COPY`, the staging tables had no statistics. PostgreSQL estimated 1 row and chose a nested loop for the `key_conflicts` check. That one UPDATE on 99,441 customers ran for over 3 minutes without finishing; the same query with statistics is a hash join. Fix: migration `0005_analyze_function` adds `meta.analyze_ingestion_tables()`, a `SECURITY DEFINER` function owned by `qm_owner`. It takes no arguments and runs `ANALYZE` on the fixed list of 6 staging and 6 core tables. EXECUTE is granted only to `app_rw`. Ingestion calls it at the end of `load_staging` and after the core inserts in `load_core` (same transaction, so the new rows are counted). After the fix, the staging load took 13 s and validation 4 s. Tested in `test_analyze_function.py` (3 tests: `app_rw` may call it; `analyst_ro` may not; no PUBLIC grant).

## Day 5 — sqlguard, metric registry, metrics and dashboard API (2026-12-13)

**Checklist**
- [x] The attack suite passes 100%: `eval/sql_attacks.yaml` has **65 attacks, all rejected with the expected code**, and 12 valid queries that pass and re-render to a stable form (`tests/unit/test_sqlguard_attacks.py`, 82 tests).
- [x] Every metric matches the fixtures (`test_metrics.py`, 27 tests): all 17 §7.2 metrics on dataset A (Olist-like) and B (refunds/discounts present). Covers series by day/week/month with gaps filled, breakdowns that sum to the total, cohorts, growth vs the same-length prior period, `not_available` with no query run, revenue labels and caveat, `partial_period`, every template passing sqlguard, an invalid template failing the load, and the SHA-256 sync to `meta.metric_definitions`.
- [x] Executor (`test_executor.py`, 10 tests): `pg_sleep` times out in the database (test-only bypass of the function allow-list); truncation; one `audit_queries` row for every success, rejection, failure and timeout; the preview has at most 20 rows and no `order_id` / `customer_id`; RLS binding per call; no dataset context left on a pooled connection.
- [x] Dashboard and metrics API (`test_dashboard_api.py`, 13 tests): KPI values for Feb 2018 vs the 28 days before match the fixture; measure labels present (`item revenue` / `Item AOV` on A, `net revenue` / `Net AOV` on B); errors use the shared shape; another user gets 404.
- [x] `pytest -q` → **306 passed, 0 failed** at the end of Day 5 code, **309 passed, 0 failed** after the statistics fix. `ruff check .` and `ruff format --check .` clean.
- [x] **The Olist dashboard returns item revenue with its caveat** (real Olist, dataset 2, 2026-12-14):
  - `GET /dashboard?start=2017-01-01&end=2017-12-31` returned 200:
    - revenue **6,108,492.27**, labelled `item revenue`, with the spec's refunds/discounts caveat. Recomputed directly from `core` (Σ unit_price × quantity over valid 2017 orders) = 6,108,492.27, an exact match;
    - order volume **44,379**: all valid 2017 orders, including 4 with no items, which is why a direct item join counts 44,375;
    - `Item AOV` 137.64;
    - status `ok`; the previous period (2016-01-02 → 2016-12-31) is `partial_period`, with its incomplete months named in a caveat;
    - the 12-month series, the top-10 categories (`bed_bath_table` first) and 5 regions (SE first) were all returned.
  - `GET /metrics/refund_rate_value` → `status: not_available`, `value: null`, missing "refunds data is unknown in this dataset (needs present)".
  - The dashboard took 8.9 s end to end: 9 queries, each 0.5–2.0 s (see Open items).
- Earlier check on the small Olist-format fixture dataset (id 1):
  - `GET /dashboard` (default period 2018-01-10 → 2018-02-12) returned revenue 230.0 labelled `item revenue`, 2 orders and `Item AOV` 115.0. Caveats: the spec's refunds/discounts caveat and "incomplete months: 2018-02".
  - `GET /metrics/refund_rate_value` returned `status: not_available`, `value: null`, missing "refunds data is unknown in this dataset (needs present)".
  - On startup the registry synced 17 active rows to `meta.metric_definitions`.

**Notes and deviations**
- **`BEGIN READ ONLY`:** psycopg opens the transaction implicitly, and `SET TRANSACTION READ ONLY` is its first statement. That has the same effect as `BEGIN READ ONLY`. Queries run with `prepare=True`, which uses the extended protocol (one statement only, bound parameters). The transaction always ends with `ROLLBACK`.
- **Truncation:** sqlguard caps `LIMIT` at 1,000, so fetching 1,001 rows only shows truncation for SQL that has a higher limit. `truncated` is therefore true when more than 1,000 rows are fetched, **or** when the LIMIT that sqlguard added or lowered was reached. A query with an explicit `LIMIT 1000` that returns 1,000 rows is not marked truncated.
- **Oversized LIMIT:** per §9.3 step 6, it is lowered to 1,000, not rejected. So it is in the suite's `valid` list. `LIMIT (subquery)` and `FETCH FIRST` are rejected (`invalid_limit`).
- **Parameters:** templates use `:start` / `:end`, which are rendered as psycopg `%(name)s` placeholders. Positional `$1` is rejected. Literal `%` is escaped.
- **Stricter than the spec:**
  - Table functions in `FROM` (for example `generate_series`) are rejected as `forbidden_table`.
  - Schema-qualified functions (for example `pg_catalog.lower`) are rejected.
  - A quoted mixed-case schema such as `"Analytics"` is not the `analytics` schema and is rejected.
- **Registry shape:** besides the spec fields, each metric has `kind` (sum / ratio / growth / cohort), `measure`, `grains` and, for category breakdowns, a `category_template` on `analytics.order_line_facts`. With net revenue, an order's refunds are allocated to its lines in proportion to line item revenue, so category segments sum to the total (checked on dataset B: electronics 240 + toys 100 = 340). Ratios and growth are computed in Python from the numerator and denominator the SQL returns.
- **Week buckets** start on Monday (`date_trunc('week')`). Missing day/week/month buckets are returned as 0 for sums and `null` for ratios.
- **Cohort retention:** the cohorts are customers whose first valid order falls in the requested period. Repeat orders are counted from all valid orders of the dataset, for n = 1…6.
- **Audit:** each metrics or dashboard request creates one minimal `audit_runs` row (`route = 'api'`, finished as succeeded or failed), and every query is written to `audit_queries` with `origin = 'template'`. Audit writes use `app_rw` in their own transactions.
- **JSON numbers:** the engine works in exact `Decimal`. The API returns JSON numbers; counts stay integers.

## Deviations from spec

- **Role defaults and the `set_config` privilege are set in `backend/db-init/01-init.sh`, not in the Alembic migration** (Day 1 lists them under migrations). `ALTER ROLE … SET` needs CREATEROLE, and changing `set_config`'s ACL needs the function owner (the superuser). `qm_owner` is deliberately neither. Spec §5.1 allows `postgres` for one-time setup. The `set_config` revoke is applied to `template1` before the app database is created, so every database created later (including test databases) inherits it.
- **`qm_owner` has `CREATEDB`** so the test suite can create and drop a throwaway database per session (Day 1 §5 option). It still has `NOSUPERUSER NOBYPASSRLS NOCREATEROLE`.
- **Alembic refuses to run as a superuser** (guard in `migrations/env.py`). This is an addition, not a change: superuser-owned owner-rights views would bypass RLS.
- **Choices the spec leaves open:** `audit_runs.run_id` is a `uuid`. `customers.state` has an FK to `geo_regions`. `refunds (dataset_id, order_id, line_number)` has an FK to `order_items`, checked only when `line_number` is set. `audit_queries.validation_status` ∈ {passed, rejected}. `eval_results` stores pass flags as `pass_flags jsonb`.

## New dependencies (with reason)

- Day 5: `sqlglot` — the SQL parser sqlguard uses (in the fixed stack). `pyyaml` — reads `metrics/registry.yaml` and `eval/sql_attacks.yaml`.
- Day 3: `python-multipart` — FastAPI needs it for multipart uploads. `openpyxl` — XLSX uploads (in the fixed stack).
- Day 2: `pyjwt` — JWT signing and verification (named in the Day 2 plan). Password hashing uses stdlib `hashlib.scrypt`.
- Day 1 baseline as listed in the Day 1 plan: fastapi, uvicorn[standard], pydantic-settings, sqlalchemy, psycopg[binary], alembic, pytest, httpx, ruff. Pinned in `backend/pyproject.toml`.

## Open items

- **Metric query latency on full Olist:** the dashboard takes 8.9 s (9 queries of 0.5–2.0 s each), because the views aggregate the whole dataset in every query.
- The local `.env` was generated locally with random passwords. Keep it, or replace the values **before** wiping `pgdata`, because roles are only created on the first start of an empty volume.

## Measured results (fill only from real runs)

| Measure | Value | Source (command / run id) |
| --- | --- | --- |
| Olist rows loaded per table | customers 99,441 · orders 99,441 · order items 112,650 · payments 103,886 · products 32,951 · category translation 71; 0 rejected. `core` customers 96,096 after dedupe | dataset 2, job attempt 3, 2026-12-14 (`meta.dataset_files`, `core` counts) |
| Reconciliation summary | matched 98,400 · overpaid_installments 235 · mismatch 25 · invalid_payment 5 · no_payments 1 · no_items 775; warning false (0.025% of orders, 0.0013% of amount) | dataset 2, `GET /api/datasets/2/quality` / `meta.data_quality_issues` |
| SQL execution success | | |
| Metric/RCA answer correctness | | |
| Ad-hoc answer correctness | | |
| Unsupported-claim rate (first drafts) | | |
| Unsafe SQL rejected | 65 / 65 attack cases (100%) | `pytest tests/unit/test_sqlguard_attacks.py`, Day 5 |
| p50 / p95 latency | | |
| Forecast MAE / RMSE vs baseline | | |
