# QueryMind AI — Root-Cause Analysis & Grounded SQL Decision Intelligence System

> Project specification · **v2.0** · December 2026
> Status: implementation-ready. No code has been written yet.

---

## 1. Overview

QueryMind AI explains **why** a business metric changed. A user uploads business data, for example the Olist e-commerce dataset, and asks a question such as *"Why did revenue decrease last month?"*. QueryMind then:

1. resolves the question into exact metrics and time periods;
2. runs deterministic, read-only SQL against PostgreSQL;
3. decomposes the change into ranked contributing factors;
4. returns an answer whose every number is verified against logged query results.

**The core principle:** the LLM understands the question and writes the explanation, but it **never produces a number**. Every figure comes from an executed and audited query, or from an evaluated model run.

**The primary differentiators:**

- **Root-cause analysis:** an exact revenue bridge (volume vs. AOV), plus ranked contributions by category, region and customer type.
- **Grounded SQL:** queries are validated with sqlglot, executed under a read-only role, and isolated by row-level security (RLS). Answers are checked against the evidence before they are returned.

### Design decisions

| # | Decision | Reason |
| --- | --- | --- |
| D1 | **Hybrid query generation.** Metric and root-cause questions use registry SQL templates; the LLM only picks the metric, periods and dimensions. Free-form LLM SQL is used only for ad-hoc questions. | The headline feature must never depend on unreliable free-form SQL. |
| D2 | **"Revenue" resolves to net revenue when the data supports it, and to item revenue otherwise.** The measure used is always labelled. | Revenue stays consistent everywhere, and the system never pretends refunds or discounts are zero. |
| D3 | **"Last month" means the last complete month in the dataset,** not the calendar month. | Olist is historical, and its edge months are nearly empty. |
| D4 | **Modular monolith:** one FastAPI process, one PostgreSQL database, one React app. | The system is maintained by a single developer. |
| D5 | **Ingestion runs as jobs stored in PostgreSQL,** not as FastAPI `BackgroundTasks`. | Jobs survive restarts, can be retried, and need no extra infrastructure. |
| D6 | **Isolation and permissions are enforced by the database** (roles, owner-rights views, forced RLS), not by prompts. | SQL safety must hold even if the application-level validator fails. |
| D7 | **Code computes every percentage and share before the LLM sees anything.** | The verifier can then check each number by exact match. |

---

## 2. Problem and Solution

**Problem.** When revenue drops, a dashboard shows the drop but not the reason. Analysts have to write SQL across several tables, split the change into volume and AOV, slice it by category, region and customer segment, and check refunds and cancellations. This is slow, needs SQL skills, and gives inconsistent results when people define "revenue" differently.

"Chat with your database" tools make this worse. An LLM that writes free-form SQL and summarises the output can invent numbers or assert causes the data does not support.

**Solution.** QueryMind rests on three layers of trust:

| Layer | Guarantee |
| --- | --- |
| Trusted data | Uploads are validated, reconciled and mapped to a canonical schema. A quality report and the dataset's capabilities are recorded. |
| Trusted metrics | Every metric is defined once, in a versioned registry. The dashboard, the agent and the root-cause analysis all use the same definitions. |
| Controlled AI | A LangGraph workflow runs bounded steps, read-only SQL, deterministic decomposition and number-level answer verification. Every step is audited. |

---

## 3. Tech Stack

| Area | Technology | Purpose |
| --- | --- | --- |
| Frontend | React + TypeScript (Vite), react-plotly.js | The single-page app and its charts |
| Backend | Python 3.12, FastAPI, Pydantic, pydantic-settings | REST API, request validation, configuration |
| Database | PostgreSQL 16; SQLAlchemy Core + psycopg 3; Alembic | Data storage, RLS, migrations |
| AI | LangGraph; one LLM provider behind a small interface, plus a fake provider | Agent workflow and structured outputs |
| SQL safety | sqlglot (PostgreSQL dialect) | AST validation and re-rendering of SQL |
| Analytics / ML | Pandas, NumPy, scikit-learn, XGBoost | Forecasting and anomaly detection |
| Files | openpyxl | Reading Excel uploads |
| Quality | Pytest, Ruff, httpx (API tests) | Linting and tests |
| Delivery | Docker, Docker Compose, GitHub Actions | Local environment and CI |

**Not used:** Redis, Celery, Kafka, Streamlit, vector databases, microservices, or an ORM-heavy domain layer. The schema is small and fixed, so the agent's context comes straight from the view catalogue and the metric registry; no vector database is needed.

---

## 4. Architecture

```
React SPA ──REST/JSON──► FastAPI (one process)
                          ├─ api/          routes, auth, request/response schemas
                          ├─ ingestion/    upload, Olist profile, validation, job runner
                          ├─ metrics/      registry (YAML) → parameterised SQL templates
                          ├─ sqlguard/     sqlglot validator + read-only executor
                          ├─ rca/          bridge, contributions, ranking, drill-down, history
                          ├─ agent/        LangGraph graph, nodes, prompts, evidence, verifier
                          ├─ llm/          provider interface, real provider, fake provider
                          ├─ ml/           forecasting, anomaly detection, evaluation
                          └─ audit/        run / step / query logging
                               │ app_rw (writes)          │ analyst_ro (read-only)
                               ▼                          ▼
                     PostgreSQL 16:  staging → core (forced RLS) → analytics views │ meta
                                                                External LLM API ◄─ llm/
```

**Rules that keep the architecture honest:**

- Only `sqlguard/` executes analytical SQL. Metric templates, root-cause queries and ad-hoc queries all go through it, as `analyst_ro`.
- Only `llm/` calls the LLM. Nodes receive the provider through dependency injection, so tests use the fake provider.
- The frontend never computes metrics. It renders the API's values and evidence.

### 4.1 Repository layout

```
querymind/
  backend/
    app/  main.py  config.py  db.py  api/  ingestion/  metrics/  sqlguard/  rca/  agent/  llm/  ml/  audit/
    metrics/registry.yaml
    migrations/            Alembic: schemas, tables, roles, grants, RLS, views, seed regions
    eval/benchmark.yaml    benchmark questions + expected results
    eval/sql_attacks.yaml  unsafe-SQL test cases
    tests/  unit/  integration/  agent/
    Dockerfile  pyproject.toml
  frontend/  src/pages/  src/components/  src/api/  Dockerfile
  docker-compose.yml       db, api, web; named volumes: pgdata, uploads
  .github/workflows/ci.yml
  README.md  docs/decisions.md
```

---

## 5. Database Design

### 5.1 Schemas and roles

| Schema | Contents | Owner | Access |
| --- | --- | --- | --- |
| `staging` | Raw uploaded rows, stored as text, with `dataset_id` and `source_row` | `qm_owner` | `app_rw` read/write |
| `core` | Typed canonical tables (forced RLS) | `qm_owner` | `app_rw` read/write, with RLS applied |
| `analytics` | Owner-rights views: the semantic layer | `qm_owner` | `analyst_ro` SELECT only |
| `meta` | Users, datasets, jobs, quality, metrics, audit, forecasts, evaluation | `qm_owner` | `app_rw` read/write |

| Role | Used by | Privileges |
| --- | --- | --- |
| `postgres` | One-time setup | **Never used by the app.** Superusers bypass RLS. |
| `qm_owner` | Alembic only | Owns all objects. `NOSUPERUSER NOBYPASSRLS`. |
| `app_rw` | API, ingestion runner, audit | DML on `staging`, `core` and `meta`. Not an owner and `NOBYPASSRLS`, so RLS applies to it. |
| `analyst_ro` | `sqlguard` executor only | `USAGE` on `analytics` and `SELECT` on its views, nothing else. Role defaults: `default_transaction_read_only = on`, `statement_timeout = 5s`, `idle_in_transaction_session_timeout = 10s`. |

**Hardening:**

- `CREATE` on `public` and `TEMPORARY` on the database are revoked from `PUBLIC`.
- `EXECUTE` on `pg_catalog.set_config(text, text, boolean)` is revoked from `PUBLIC` and granted only to `qm_owner` and `app_rw`.

**Views use owner rights, not `security_invoker`.** A `security_invoker` view would require granting `analyst_ro` SELECT on the `core` tables. The analytics views are therefore owned by `qm_owner`, which is never a superuser. Every `core` table has `ENABLE` and `FORCE ROW LEVEL SECURITY`, so the RLS policies still filter rows read through a view. The policies read the *calling session's* dataset context.

### 5.2 Core tables

Every `core` business table carries `dataset_id` (FK to `meta.datasets`, `ON DELETE CASCADE`). Primary and foreign keys are composite and include `dataset_id`. Money is stored as `numeric(12,2)`. **A NULL amount means "unknown", never zero.**

| Table | Key | Columns and rules |
| --- | --- | --- |
| `customers` | (dataset_id, customer_id) | `customer_id` = the real customer (Olist `customer_unique_id`); `zip_prefix`, `city`, `state` (char 2) |
| `products` | (dataset_id, product_id) | `category` NOT NULL (`'unknown'` when missing), `category_source` |
| `orders` | (dataset_id, order_id) | FK → customers. `source_customer_ref` (Olist per-order `customer_id`). `status` CHECK in {created, approved, invoiced, processing, shipped, delivered, canceled, unavailable}. `is_valid` = generated, stored: `status NOT IN (canceled, unavailable)`. `ordered_at` NOT NULL; `approved_at`, `shipped_at`, `delivered_at`, `estimated_delivery_date` |
| `order_items` | (dataset_id, order_id, line_number) | FK → orders and products. `seller_id`. `quantity` > 0. `unit_price` ≥ 0. `discount_amount` ≥ 0 or NULL. `shipping_amount` ≥ 0. `tax_amount` ≥ 0 or NULL |
| `payments` | (dataset_id, order_id, payment_seq) | FK → orders. `payment_type`, `installments` ≥ 0, `amount` ≥ 0 |
| `refunds` | (dataset_id, refund_id) | FK → orders. `line_number` nullable. `refunded_at` NOT NULL. `amount` > 0. `reason` |
| `geo_regions` | state_code | Reference table with no `dataset_id` and no RLS: Brazilian state → macro-region (N, NE, CO, SE, S). Seeded by migration. |

**Timestamps** are stored as `timestamp` (dataset-local time) and documented as such.

**Indexes:**
- `orders (dataset_id, ordered_at) INCLUDE (status, customer_id)`
- `orders (dataset_id, customer_id, ordered_at)`
- `order_items (dataset_id, product_id)`
- `customers (dataset_id, state)`
- `refunds (dataset_id, order_id)`

**Relationships:**

```
customers 1─* orders 1─* order_items *─1 products
              orders 1─* payments
              orders 1─* refunds
customers.state *─1 geo_regions
```

### 5.3 Meta tables

| Table | Purpose and key columns |
| --- | --- |
| `users` | `user_id`, `email` (unique), `password_hash`, `created_at` |
| `datasets` | `dataset_id`, `owner_user_id`, `name` (unique per owner), `source_profile` (`olist_v1` / `sales_v1`), `import_options` (jsonb, `sales_v1` only), `status` (uploaded / validating / loading / ready / failed), `currency`, `coverage_start`, `coverage_end`, `complete_months` (date[]), `capabilities` (jsonb), `error_message`, `created_at`, `ready_at` |
| `dataset_files` | `file_id`, `dataset_id`, `logical_table`, `original_filename`, `storage_path`, `sha256`, `size_bytes`, `rows_read`, `rows_loaded`, `rows_rejected`. Unique on (dataset_id, logical_table). |
| `ingestion_jobs` | `job_id`, `dataset_id`, `status` (queued / running / succeeded / failed), `stage`, `attempt`, `max_attempts` (3), `heartbeat_at`, `error_message`, timestamps. A partial unique index allows only one active job per dataset. |
| `data_quality_issues` | `issue_id`, `dataset_id`, `file_id`, `check_name`, `severity` (info / warning / error), `column_name`, `affected_rows`, `amount`, `action_taken` (kept / dropped / defaulted / quarantined), `details` |
| `metric_definitions` | (`metric_key`, `version`) PK, `display_name`, `description`, `formula`, `unit`, `requires`, `allowed_dimensions`, `template_sha256`, `is_active`. This is a synced copy of `registry.yaml`, which is the source of truth. |
| `audit_runs` / `audit_steps` / `audit_queries` | See §10 |
| `forecast_runs` | `forecast_run_id`, `dataset_id`, `model_name`, the train/validation/test windows, `horizon_days`, `mae`, `rmse`, `baseline_mae`, `baseline_rmse`, `selected` (bool), `predictions` (jsonb), `created_at` |
| `eval_runs` / `eval_results` | One benchmark execution (git commit, model, summary metrics) and one row per question (pass flags, latency, details) |

`meta` has no RLS. Every API access to `meta` filters by the authenticated user's ownership.

### 5.4 Analytics views (the only objects the agent can query)

| View | Grain | Columns |
| --- | --- | --- |
| `analytics.order_facts` | One order | `dataset_id`, `order_id`, `customer_id`, `status`, `is_valid`, `ordered_at`, `order_date`, `order_month`, `state`, `region`, `is_first_order` (first valid order of the customer), `item_revenue`, `discounts` (NULL if unknown), `refunds` (NULL if unknown), `net_revenue` (NULL unless capabilities allow), `revenue` (the dataset's resolved measure), `shipping`, `units` |
| `analytics.order_line_facts` | One order line | Order keys and dates, `is_valid`, `category`, `state`, `region`, `is_first_order`, `line_item_revenue`, `line_discount`, `line_shipping`, `quantity` |
| `analytics.payment_facts` | One payment | `order_id`, `order_month`, `is_valid`, `payment_type`, `installments`, `amount` |

The views read `meta.datasets.capabilities` with owner rights. This lets `net_revenue` and `revenue` be resolved inside the view, so ad-hoc SQL cannot mislabel item revenue as net revenue.

---

## 6. Data Ingestion (Olist profile `olist_v1`)

### 6.1 Source mapping

| Olist file | Target | Mapping |
| --- | --- | --- |
| `olist_customers_dataset.csv` | `customers` | Deduplicated on `customer_unique_id`. City and state come from the customer's most recent order. |
| `olist_orders_dataset.csv` | `orders` | `customer_id` → `customer_unique_id` via the customers file; the original value is kept as `source_customer_ref` |
| `olist_order_items_dataset.csv` | `order_items` | `order_item_id` → `line_number`; quantity = 1; `price` → `unit_price`; `freight_value` → `shipping_amount`; discount and tax = NULL |
| `olist_order_payments_dataset.csv` | `payments` | `payment_sequential` → `payment_seq`; `payment_value` → `amount` |
| `olist_products_dataset.csv` + `product_category_name_translation.csv` | `products` | English category; untranslated → Portuguese name (info issue); missing → `unknown` (warning issue) |

- **Files Olist does not need:** sellers, reviews and geolocation are rejected at upload with the message "not used by olist_v1".
- **Data Olist does not have:** refunds, discounts, tax and campaigns. Capabilities are `refunds: unknown`, `discounts: unknown`, `tax: unknown`. Vouchers are a payment type, not a discount.

### 6.2 Upload validation (synchronous, before a job is created)

- Up to 6 files per request, `.csv` or `.xlsx` only, 50 MB per file and 200 MB in total.
- CSV must decode as UTF-8. XLSX must have a ZIP signature and is read with openpyxl in read-only mode.
- Each file is identified by its **header signature** (exact required columns), not by its filename. Missing required files or columns → `422`, with a list of what is missing.
- Files are streamed to the `uploads` volume, and their SHA-256 is recorded. `datasets`, `dataset_files` and an `ingestion_jobs` row (`queued`) are inserted in **one transaction**, and the endpoint returns `202 Accepted`. If anything fails, nothing is committed and the stored files are removed.

### 6.3 Job execution and recovery

- **The runner** is started by the FastAPI lifespan and polls every few seconds. It claims one job with `FOR UPDATE SKIP LOCKED`, increments `attempt`, sets `running`, and works in `asyncio.to_thread`. It updates `heartbeat_at` about every 15 s.
- **Idempotent stages:**
  1. delete the dataset's staging rows, then `COPY` the files into staging;
  2. run the validation checks (§6.4);
  3. in **one transaction**, delete the dataset's `core` rows, `INSERT … SELECT` from staging into `core` with casts, write the quality issues and reconciliation results, set `coverage_*`, `complete_months`, `capabilities` and `status = ready`, and mark the job `succeeded`. A crash before this commit leaves `core` unchanged.
- **Recovery:** at startup and on every poll, a `running` job whose heartbeat is more than 2 minutes old is requeued if `attempt < 3`, and otherwise marked `failed`.
- **Deterministic failures** fail immediately, with no automatic retry: a required cast-failure rate above 1%, a missing required column, or zero valid orders. The stage and error are stored, staging rows are deleted, and `POST /datasets/{id}/retry` requeues the job by hand.
- Only datasets with status `ready` can be queried.

### 6.4 Validation and cleaning rules

| Check | Action |
| --- | --- |
| Exact duplicate rows | Dropped; issue recorded |
| Primary-key conflict with different content | Rows quarantined (not loaded); warning |
| Type casts (timestamps, numerics) | A failure in a required column → row quarantined; failure rate > 1% → job fails |
| Status outside the canonical set | Row quarantined; warning |
| Negative money or quantity ≤ 0 | Row quarantined; warning |
| Orphans: item → order, order → customer, item → product | Row quarantined; warning |
| `delivered` order without `delivered_at` | Kept; info |
| Missing category | Set to `unknown`; warning |
| Orders with no items | Kept (revenue 0); info if cancelled, warning if valid |

**Payment reconciliation** is a quality check only. It never changes revenue and never blocks a load.

- Per order: *expected* = Σ(unit_price × quantity) + Σ shipping − known discounts + known tax. *Paid* = Σ payments, across all types. *Diff* = paid − expected.
- Classes:
  - `matched`: |diff| ≤ 0.05
  - `overpaid_installments`: diff > 0.05 and the order has a credit-card payment with more than 1 installment. This is *possibly* interest; the source does not confirm it. Severity: info.
  - `mismatch`: any other |diff| > 0.05. Severity: warning.
  - `no_payments`: severity warning.
  - `no_items`: severity info if cancelled, warning if valid.
  - `invalid_payment`: an unknown type or an amount ≤ 0. Severity: warning.
- Dataset-level warning if `mismatch` orders exceed 1% of valid orders, or the absolute mismatch exceeds 0.5% of the expected total. These thresholds are configurable and must be reviewed against the actual Olist load.

**Coverage and period completeness:**

- `coverage_start` and `coverage_end` = the min and max `ordered_at` date.
- A month is **complete** only if:
  - its last day is ≤ `coverage_end`; and
  - its valid order count is ≥ 30% of the median of the previous 3 months (the first 3 months of a dataset are compared with the median of the months after them).
- `complete_months` stores the result.

### 6.5 Any sales file (profile `sales_v1`)

One Excel or CSV sales file with any column names, one row per sale or per item sold.

- **Preview** (`POST /datasets/preview`): finds the sheet and header row, suggests which column is which, and returns the result of reading the whole file: rows, orders, total sales, dates and problems. It stores nothing. The user corrects the columns and chooses the currency. The preview and the load use the same reader, so the total shown before import is the revenue after import.
- **Fields:** `order_date` and one of `line_total` / `unit_price` are required. Optional: `quantity`, `order_id`, `product`, `category`, `customer`, `region`, `state`, `status`, `discount`, `refund`, `shipping`. The confirmed columns are stored in `datasets.import_options`.
- **Loading** follows §6.3: `staging.sales_lines`, checks, then the same `core` tables. `order_items.line_amount` keeps the amount exactly as given; `orders.region` and `orders.state` hold the file's own places.

| Case | Action |
| --- | --- |
| Unreadable or missing date, amount or quantity | Row not loaded, reported. More than 5% of rows → the import is refused |
| Total and subtotal rows | Not loaded, reported |
| Negative amount or quantity (a return) | Not loaded, reported |
| Exact duplicate rows | Dropped only when a bill number is selected; otherwise both are sales |
| A bill number used on several days | One order per bill number and day |
| Cancelled rows | Not counted in revenue; an order is cancelled when all its rows are |
| Blank category | The product's category when the file gives it only one, otherwise `unknown`; reported |
| More than 500 different categories, regions or states | The import is refused: the wrong column was probably chosen |

- **Privacy:** customer names, phone numbers and e-mails are replaced by a one-way code before anything is stored in the database.
- **Missing columns:** a metric or breakdown that needs a column the file does not have answers "not available" (§7), never zero. Capabilities also cover `customers`, `categories`, `regions`, `states`, `shipping`, `cancellations` and `payments` for this profile.

---

## 7. Metrics and Deterministic Revenue Calculations

### 7.1 Registry

`backend/metrics/registry.yaml` defines each metric with these fields:

- `key`, `version`, `display_name`, `description`, `formula`, `unit`;
- `requires` (the capabilities it needs);
- `allowed_dimensions`;
- a SQL template against the analytics views.

**How templates are compiled:**

- Templates use bound parameters (`start`, `end`, and dimension filter values).
- `grain` (day, week or month) and dimension columns come from fixed, hard-coded lookups. User text is never placed into SQL.
- The registry is loaded at startup, validated (every template must parse and pass `sqlguard`), and synced to `meta.metric_definitions`.

### 7.2 Definitions

All metrics are calculated over **valid orders**, dated by `ordered_at`, in the dataset currency, unless stated otherwise.

The `capabilities` value per data type:

- `present`: the data exists;
- `none`: the source confirms it does not exist;
- `unknown`: the source does not have it.

| Metric | Definition | Requires |
| --- | --- | --- |
| `item_revenue` | Σ(unit_price × quantity). Excludes shipping and tax. | — |
| `net_revenue` | item_revenue − discounts − refunds. Refunds are attributed to the original order's month. | refunds and discounts ∈ {present, none} |
| `revenue` | `net_revenue` if available, otherwise `item_revenue`. The label is always returned. | — |
| `shipping_revenue` | Σ shipping_amount. Reported separately. | — |
| `order_volume` | COUNT(DISTINCT order_id) | — |
| `aov` | revenue ÷ order_volume, over the same orders and period. Labelled "Item AOV" when item revenue is used. | — |
| `revenue_growth` | (current − prior) ÷ prior, with the same measure in both periods | — |
| `revenue_by_category` / `revenue_by_region` / `revenue_by_state` | Revenue grouped by the dimension. Segment values sum to the total. | — |
| `new_vs_returning_revenue` | Revenue split by `is_first_order` | — |
| `refund_rate_value` | refunds ÷ item_revenue | refunds = present |
| `refund_rate_orders` | Orders with at least one refund ÷ order_volume | refunds = present |
| `cancellation_rate` | Cancelled or unavailable orders ÷ all orders placed | — |
| `cancelled_order_value` | Item value of cancelled or unavailable orders | — |
| `repeat_customer_share` | Customers with ≥ 2 valid orders ÷ customers with ≥ 1 | — |
| `cohort_retention` | The share of customers whose first valid order fell in month M who order again in month M + n, for n = 1…6 | — |

**How results are returned:**

- Every metric call returns `{value, unit, measure_used, status, caveats}`, where `status` is one of `ok`, `not_available` or `partial_period`.
- When a metric's requirements are not met, it returns `not_available` with the missing data named. No query is run and no value is returned.
- On Olist, `revenue` is **item revenue**, with this caveat: *"Refunds and discounts are not recorded in this dataset; revenue is before refunds and discounts."*
- The cancellation rate is never presented as a refund rate.

---

## 8. Root-Cause Analysis Engine

**Input:**

- the metric (`revenue`);
- the current period;
- the baseline period (default: the previous complete period of the same length);
- the dimensions (default: category, region, customer type).

Both periods must be complete, or the result carries a `partial_period` caveat.

**Steps (all deterministic, all through `sqlguard` as `analyst_ro`):**

1. **Totals.** R, N (order volume) and A (AOV) for both periods.
2. **Exact bridge.**
   - Volume effect = (N₁ − N₀) × (A₀ + A₁) / 2
   - AOV effect = (A₁ − A₀) × (N₀ + N₁) / 2
   - The two effects sum exactly to ΔR. The residual is asserted to be ≤ 0.01.
3. **Segment contributions.** For each dimension, each segment s gets:
   - ΔR_s = R_s,1 − R_s,0;
   - share = ΔR_s ÷ ΔR (a share can exceed 100% or be negative when segments offset each other);
   - the segment's own order-volume and AOV change.
   
   The top 10 segments by |ΔR_s| are kept, and the rest are grouped as "Other". The segment values of each dimension must sum to ΔR.
4. **Cancellation and refund impact.** Cancelled order value and cancellation rate in both periods. Refund impact is included only if refunds = present; otherwise it is listed as `not_available`.
5. **Ranking.** Factors from all dimensions are ranked by |ΔR_s|. Only segments moving in the same direction as ΔR count as contributors. Offsetting segments are listed separately.
6. **Drill-down (at most 1 level).** It runs when the top contributor has |share| ≥ 40% and |ΔR_s| ≥ 5% of R₀.
   - A category is split by region.
   - A region is split by category.
   - A customer type is split by category.
7. **Historical context.** The month-over-month change in revenue is ranked among the previous 12 complete months (for example, "largest decline in 12 months"), alongside the median absolute monthly change.

**Output:** totals, the bridge, the ranked factors, the offsetting segments, the drill-down, cancellation and refund impact, the historical context and the caveats. Every number becomes an evidence item (§9.5).

**Wording rule:** findings say "contributed", "associated with" or "accounted for". They never say "caused" or "due to".

---

## 9. AI Agent

### 9.1 Question understanding (LLM, structured output)

The classifier receives:

- the question;
- the previous turn's resolved intent (for follow-ups such as "what about by region?");
- the metric catalogue (keys and descriptions);
- the allowed dimensions;
- the dataset's coverage and capabilities.

It returns a Pydantic-validated object with these fields:

- `intent`: one of `metric_lookup`, `rca`, `adhoc`, `forecast`, `anomaly` or `unsupported`;
- `metric_keys`: an enum of registry keys;
- `periods`: a structured spec, such as `{kind: relative, unit: month, offset: -1}` or explicit dates;
- `dimensions`: an enum;
- `filters`: dimension and value pairs;
- `clarification` (optional);
- `missing_data` (optional): something no profile records, such as profit, cost or stock. The answer then says so, no query runs, and no other metric is offered in its place.

Validation rules:

- Invalid JSON or an invalid schema → one retry, then the run fails cleanly.
- Filter values are checked against the actual distinct values in the dataset by a template query. Unknown values → a clarification answer.
- The LLM output never contains `dataset_id` or SQL for the metric and root-cause paths.

### 9.2 LangGraph workflow

```
classify_intent → resolve_periods → check_capabilities → route
  metric_lookup / rca → build_plan → run_templates → [rca: decompose → maybe_drill_down] → build_evidence
  adhoc               → retrieve_context → generate_sql ⇄ validate_sql → execute_sql → build_evidence
  forecast / anomaly  → load_ml_results → build_evidence
  unsupported         → respond (supported metrics listed)
build_evidence → write_answer → verify_answer ─fail(1×)→ write_answer
                                              └fail again→ template_answer
→ respond
```

**State.** The state holds:

- `run_id`, `user_id`, and a **read-only** `dataset_id`;
- `question` and the prior intent;
- `intent` and the resolved periods;
- `plan`, `query_ids`, the results summary and the RCA result;
- `evidence`, `draft`, `verification`, `answer`;
- the counters `sql_attempts`, `answer_attempts` and `steps`.

**Node behaviour:**

- `resolve_periods` applies the "last complete month" rule. A requested period that is partial → a warning, plus the nearest complete period as the default.
- `check_capabilities` resolves `revenue` and marks metrics whose requirements are unmet as `not_available`.
- `retrieve_context` (ad-hoc only) supplies the analytics view columns with descriptions, the relevant metric definitions, the canonical filters (`is_valid`, use `revenue` for revenue) and 3 worked examples.

**Bounds:**

- at most 2 SQL repairs, where the validator or database error is fed back to `generate_sql`;
- at most 1 answer regeneration;
- a maximum of 12 steps;
- a 60 s timeout per run.

**Failures** end the run with status `failed` and a clear message. Nothing unverified is returned.

### 9.3 Safe read-only Text-to-SQL (`sqlguard`)

**Validation**, using sqlglot with the PostgreSQL dialect:

1. Parse. Exactly one statement is allowed, and a parse error is a rejection.
2. The root must be a SELECT, a set operation (UNION and similar) of SELECTs, or a WITH whose body is a SELECT.
3. Walk every node and reject DML/DDL nodes, `Command`, `INTO`, row locks (`FOR UPDATE` and similar) and transaction statements.
4. Every table reference must be one of the `analytics.*` views or a CTE name defined in the same query. System catalogs and other schemas are rejected.
5. Every function must be on an allow-list of aggregate, date/time, math, string, conditional, cast and window functions. Everything else is rejected, including `set_config`, `current_setting`, `pg_sleep`, file and large-object functions, and `dblink`.
6. Enforce `LIMIT` ≤ 1,000, adding or lowering it as needed.
7. Re-render the SQL from the validated AST. **Only the re-rendered SQL is executed.**

**Execution**, on the `analyst_ro` connection pool:

1. `BEGIN READ ONLY`
2. `SET LOCAL app.dataset_id = <server-verified integer>`
3. `SET LOCAL statement_timeout = '5s'`
4. the query, run with the extended protocol, which allows a single statement only
5. fetch up to 1,001 rows to detect truncation
6. `ROLLBACK`

Rejections and errors are returned as structured reasons, and every attempt is audited.

### 9.4 Dataset isolation

- **The RLS policy** on every `core` table is: `dataset_id = current_setting('app.dataset_id')::bigint`, for both `USING` and `WITH CHECK`. Because `missing_ok` is not used, an unset or empty context raises an error, so the policy **fails closed**.
- **Where the `dataset_id` comes from:** the request path. Through `app_rw`, the API checks that `owner_user_id` is the current user and that the status is `ready`. Otherwise it returns `404`. The value is never taken from LLM output.
- **Binding:** `SET LOCAL` inside the executor's transaction. Pooled connections therefore never carry one request's dataset context into another. Ingestion binds its `app_rw` transactions the same way.
- **Tampering is blocked at two levels:**
  - `SET` and `set_config` are rejected by the validator and blocked by the database (single-statement protocol; `EXECUTE` on `set_config` revoked).
  - Direct `core` access is blocked because `analyst_ro` has no privileges there.
  - Role escalation is impossible: there are no role memberships and no `BYPASSRLS`.

### 9.5 Evidence and answer verification

**Evidence items** are created by code only. Each has:

- `id` (E1, E2 …), `label`, `value`, `unit`, `display` (pre-formatted);
- `period`, `filters`, `metric_key`, `measure_used`;
- `source_query_id`, `status`.

Every share, growth rate and bridge effect is computed in code and stored as its own evidence item. For ad-hoc questions, the returned rows become evidence, up to 50 rows.

**The answer schema** (LLM, structured output) has:

- `summary` (≤ 3 sentences);
- `findings[]`, each with `text`, `evidence_ids[]` and `kind` (change, contributor, offset, context, caveat);
- `caveats[]`.

**The verifier** (code) checks the draft and rejects it on any failure:

1. Every cited evidence ID exists, and every finding cites at least one.
2. Every number in the text matches a value in the evidence it cites, after period and date strings are removed. A match means equality at the displayed precision; ±0.5% relative is also accepted for currency shown in K or M. Supported formats include R$, %, thousands separators and K/M suffixes. Any unmatched number is an **unsupported claim**.
3. No number is given for a `not_available` metric.
4. There are no causal verbs from a deny-list ("caused", "due to", "because of", "led to", "resulted in", "drove").
5. The measure label and any partial-period caveat are present when they apply.

**On failure:** one regeneration, with the verifier's errors fed back to the LLM. If it fails again, a deterministic template answer is built from the top-ranked evidence. The verification result is stored with the run.

### 9.6 LLM provider

- **The interface** is `generate_structured(messages, schema) → validated object`, plus usage metadata.
- **Implementations:** one real provider, configured by `LLM_PROVIDER`, `LLM_MODEL` and `LLM_API_KEY`, and a deterministic `FakeLLM` that returns scripted outputs for tests.
- **Timeouts:** 30 s per call.
- **Data handling:** the user's question and any data values are passed to the LLM as data. The LLM has no tools and no database access.

---

## 10. Audit Logging

Every agent node is wrapped by a decorator that writes its own step record. **Failed and rejected runs are therefore always logged.**

| Table | Contents |
| --- | --- |
| `audit_runs` | `run_id`, `conversation_id`, `user_id`, `dataset_id`, `question`, `intent`, `route`, `status` (running / succeeded / failed / rejected), `llm_model`, token counts, `answer` (structured, with evidence), `verification`, `error`, timestamps, `latency_ms` |
| `audit_steps` | `run_id`, `seq`, `node`, `status` (ok / retry / failed / skipped), `attempt`, `input_summary`, `output_summary`, `error`, `latency_ms` |
| `audit_queries` | `run_id`, `step_id`, `origin` (template / llm), `metric_key`, `sql_text` (as executed), `params`, `validation_status`, `rejection_reason`, `execution_status` (succeeded / failed / timeout / not_run), `row_count`, `truncated`, `result_preview` (aggregates, or ≤ 20 rows with no customer IDs), `latency_ms`, `error` |

Audit records never store full result sets, customer identifiers or API keys. Dashboard and RCA API calls are logged as runs with `route = api`.

---

## 11. Forecasting and Anomaly Detection

**Series:** daily `revenue` from `order_facts`, restricted to complete months, with missing days filled with 0.

**Forecasting**, as direct 28-day-ahead forecasts with no recursion:

- **Features:** lags 28, 35, 42 and 56; a 28-day rolling mean and standard deviation, shifted by 28; day of week; month. These lags ensure **no feature uses data inside the forecast horizon**.
- **Chronological split:** the last 56 complete days are the test set, the 56 days before them are the validation set, and everything earlier is training data. There is never a random split.
- **Baseline:** seasonal naive, ŷ(t) = y(t − 28), which aligns weekdays.
- **Candidate models:** Ridge (scikit-learn) and XGBoost. The model with the lower validation MAE is selected, refit on train + validation, and scored once on the test set.
- **Metrics:** MAE and RMSE for the selected model *and* the baseline on the test set, stored in `forecast_runs`. If the model does not beat the baseline, the result is reported as such.
- **Final forecast:** the selected model is refit on all complete data and produces the next 28 days. These forecast values are labelled as forecasts, never as evidence of actuals.

**Anomaly detection:**

- For each day t, compute the median and MAD of the previous 28 days, excluding t.
- Robust z = 0.6745 × (x − median) ÷ MAD.
- A day is flagged when |z| > 3.5.
- Days with less than 28 days of history are skipped. If MAD = 0, the day is flagged only if x ≠ median.
- The output lists each flagged day with its value, median and z. Each becomes an evidence item when the agent is asked about anomalies.

---

## 12. API Endpoints

All endpoints are under `/api`, use JWT bearer auth (except login, demo, options and health) and exchange JSON. Every dataset-scoped route checks ownership and returns `404` otherwise.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/auth/login` | Email + password → JWT. A demo user is seeded. |
| GET | `/auth/options` | Whether the public demo is on |
| POST | `/auth/demo` | Public demo only: a view-only JWT, without a password |
| GET | `/auth/me` | The current user |
| GET | `/health` | API and database health |
| POST | `/datasets` | Multipart upload (name, profile, files; `mapping` and `currency` for `sales_v1`) → `202 {dataset_id, job_id}` |
| POST | `/datasets/preview` | One sales file, optional column mapping → suggested columns and a full check; nothing is stored (§6.5) |
| GET | `/datasets` | The user's datasets, with status |
| GET | `/datasets/{id}` | Status, job stage and attempt, coverage, complete months, capabilities, row counts |
| GET | `/datasets/{id}/quality` | The quality issues and the reconciliation summary |
| POST | `/datasets/{id}/retry` | Requeue a failed ingestion job |
| DELETE | `/datasets/{id}` | Delete a dataset and its rows (cascade) |
| GET | `/datasets/{id}/metrics` | The metric catalogue, with availability for this dataset |
| GET | `/datasets/{id}/metrics/{key}` | `start`, `end`, `grain`, `dimension` → series or breakdown, with status and label |
| GET | `/datasets/{id}/dashboard` | `start`, `end` → KPIs vs. the previous period (no change is given when that period starts before the data), revenue series, top categories and regions |
| POST | `/datasets/{id}/rca` | `{metric, current, baseline?, dimensions?}` → the full RCA result and evidence |
| POST | `/datasets/{id}/ask` | `{question, conversation_id?}` → `{run_id, answer, evidence, queries, status}` |
| GET | `/datasets/{id}/conversations` | Conversations and their runs |
| GET | `/runs/{run_id}` | The run with its steps and queries (owner only) |
| GET | `/datasets/{id}/runs` | Query history: filters, paging |
| POST | `/datasets/{id}/forecast/train` | Train, evaluate and store a forecast run |
| GET | `/datasets/{id}/forecast` | The latest selected run: test window actual vs. predicted, the future forecast, metrics |
| GET | `/datasets/{id}/anomalies` | `start`, `end` → flagged days |
| GET | `/evaluation/runs` | Benchmark runs and their summary metrics |
| GET | `/evaluation/runs/{eval_run_id}` | Per-question results |

**Errors** use a single shape: `{error: {code, message, details}}`, with codes 400, 401, 403 (demo visitors cannot change anything), 404, 409 (dataset not ready), 413, 422, 429 (a limit is reached) and 500.

**Public demo** (`DEMO_MODE`, off by default). A visitor gets a view-only token on the demo user's datasets. Uploads, retries, deletes and forecast training answer 403. AI questions are limited per visitor and for all visitors together, each UTC day. A visitor is a keyed hash of the address, and sees only their own questions in the history. The API docs are hidden. Wrong passwords are limited per address, with or without the demo.

**The benchmark** runs from the CLI, which stores results in `eval_runs` and `eval_results`.

---

## 13. Frontend

The app is built with React, TypeScript and Vite. It has a typed API client in `src/api/`, uses plain `fetch` and polling (no extra state library), and renders charts with react-plotly.js. Every chart shows its measure label and period. Values come from the API and are never recomputed.

| Page | Contents |
| --- | --- |
| Login | Email and password |
| Dashboard | A dataset selector and date range. KPI tiles (revenue, order volume, AOV, growth vs. the previous period) carrying their measure label. A daily or monthly revenue line with anomaly markers. Orders and AOV lines. Top-category and region bars. |
| Datasets | Multi-file upload. The dataset list with status and job stage (polled every 2 s while active). Coverage, complete months and capabilities. The quality report table and reconciliation summary. A retry button. |
| AI Analyst | Question input and conversation history. For each answer: summary, findings with evidence chips, caveats, a collapsible list of SQL queries (each with its validation and execution status, rows and latency), and charts built from the evidence. Status is shown while the run is in progress. |
| Root Cause | Period pickers (complete months highlighted). A revenue bridge waterfall (R₀ → volume effect → AOV effect → R₁). Diverging contribution bars per dimension. A ranked factor table. Offsetting segments. The drill-down chart. A historical context note. |
| Predictive | Test-window actual vs. predicted vs. baseline, then the future forecast. A table of model and baseline MAE/RMSE. A list of anomalies. |
| Audit & Evaluation | Query history with filters. A run detail view with steps, SQL, validation and latency. Benchmark runs with their metrics and per-question results. |

---

## 14. End-to-End Workflow

1. **Upload.** The user uploads the 6 Olist files. The API validates the files and headers, stores them, and creates the dataset and the job (`202`).
2. **Ingest.** The runner claims the job. It loads staging with `COPY`, validates and reconciles the data, and loads `core` in one transaction. The dataset becomes `ready`, with its coverage, complete months and capabilities recorded.
3. **Explore.** The Dashboard calls `/dashboard` and shows the KPIs (labelled "item revenue") with anomaly markers.
4. **Ask.** In the AI Analyst page, the user asks *"Why did revenue decrease last month?"*. `/ask` creates an audit run and starts the graph.
5. **Understand.** `classify_intent` returns `rca`, `revenue` and the previous month. `resolve_periods` maps this to the last complete month vs. the one before it. `check_capabilities` resolves revenue to item revenue and marks the refund metrics as not available.
6. **Investigate.** `build_plan` selects the registry templates. `run_templates` executes them through `sqlguard` as `analyst_ro`, with RLS bound to the dataset. `decompose` builds the bridge and the segment contributions and ranks the factors. `maybe_drill_down` runs once if its rule triggers.
7. **Ground.** `build_evidence` stores all the numbers as evidence. `write_answer` drafts the findings with evidence citations. `verify_answer` checks every number, citation, unavailable metric and causal phrase.
8. **Respond.** The UI shows the summary, the ranked factors, the bridge and contribution charts, the SQL and the caveats. The Root Cause page shows the same analysis interactively.
9. **Audit.** The run, its 10 or more steps and all its queries appear on the Audit page, with latencies.

---

## 15. Minimum Tests

Tests run with Pytest in CI against a PostgreSQL 16 service, using small **synthetic fixture datasets with hand-calculated expected values**. They never depend on the full Olist dataset.

| Component | Minimum tests |
| --- | --- |
| Migrations / schema | Upgrade from an empty database succeeds. Constraints reject a negative price, an invalid status and an orphan item. `is_valid` is generated correctly. |
| Permissions | `analyst_ro` cannot SELECT from `core`, `staging` or `meta`, cannot INSERT into anything, cannot create a temporary table, and cannot execute `set_config`. Every view is owned by `qm_owner`. |
| Dataset isolation | Two datasets are loaded. A query bound to A returns no rows from B. Missing context raises an error. Another user's dataset returns `404`. `set_config` and `SET` inside generated SQL are rejected. |
| Upload validation | Wrong file type, file too large, missing column, missing file, non-UTF-8 CSV → correct `4xx`. A valid upload creates the dataset, files and job atomically. |
| Ingestion rules | Each rule in §6.4 is checked against a fixture: quarantine, defaults, deduplication of `customer_unique_id`, the most-recent state wins. |
| Reconciliation | Each class, the tolerance boundary (0.05 vs. 0.06) and the dataset-level thresholds |
| Job runner | Two runners never claim the same job. A stale heartbeat → requeue. 3 interruptions → failed. A deterministic error → failed with no retry. A rerun is idempotent (same row counts). A crash before the final commit leaves `core` empty. |
| Period completeness | The complete and partial month rules. "Last month" → the last complete month. |
| Metrics | Each metric against hand-calculated fixture values. `not_available` when the required capability is `unknown`. `revenue` resolves correctly for both capability cases. All templates pass `sqlguard`. |
| RCA | The bridge sums exactly to ΔR (residual ≤ 0.01). Segment sums equal ΔR. Ranking and offset classification. The drill-down threshold, below and above. The historical rank. |
| sqlguard | ≥ 30 cases in `sql_attacks.yaml`: DML, DDL, multiple statements, comment tricks, a disallowed function, a non-analytics table, system catalogs, `SELECT INTO`, `FOR UPDATE`, oversized LIMIT. Valid queries pass and are re-rendered. Timeouts are enforced. |
| Question understanding | With `FakeLLM`: invalid JSON → one retry, then a clean failure. An unknown metric or filter value → clarification. |
| LangGraph | With `FakeLLM`, each route reaches `respond`. The SQL repair loop stops after 2 attempts. The step limit is enforced. The state's `dataset_id` cannot be changed by a node's output. |
| Verifier | An unsupported number, a missing citation, a number for an unavailable metric, a causal verb and a missing measure label are each rejected. A valid draft passes. Template fallback is used after 2 failures. |
| Audit | A successful run, a failed run and a rejected query each produce complete run, step and query rows. The preview contains no customer IDs. |
| Forecasting | The split is strictly chronological with no overlap. No feature uses a lag smaller than the horizon. Baseline arithmetic. Metrics are stored. |
| Anomaly | A spike injected into a synthetic series is flagged. A flat series is not. The MAD = 0 guard. |
| API | Auth required. Ownership `404`. `409` for a dataset that is not ready. The error shape is consistent. |
| Frontend | `npm run build` and the type check pass. A smoke test renders each page with a mocked API. |

**The benchmark** (`eval/benchmark.yaml`) holds **≥ 40 questions** against a loaded Olist dataset. Each question has its expected intent, metric, periods and numeric results, calculated independently with hand-written SQL. The mix is:

- 15 metric lookups;
- 10 root-cause questions;
- 10 ad-hoc questions;
- 5 questions about unsupported or unavailable data, such as the refund rate.

---

## 16. End-to-End Demo Checklist

- [ ] Running `docker compose up` on a clean clone starts the db, api and web services. Migrations apply, and the demo user is seeded.
- [ ] Log in as the demo user.
- [ ] Upload the 6 Olist files. The dataset moves through `validating → loading → ready`.
- [ ] Restart the api container during loading. The job resumes and reaches `ready` with the same row counts.
- [ ] The quality report shows the issues by check and the reconciliation classes. Capabilities show refunds, discounts and tax as `unknown`.
- [ ] The Dashboard shows item revenue, orders and AOV labelled correctly, with anomaly markers on known spikes (to be confirmed on the loaded data).
- [ ] The AI Analyst answers *"Why did revenue decrease last month?"*. The answer states the month used and the item-revenue caveat. It shows the volume vs. AOV bridge, the top categories, regions and customer type, the cancellation impact, and "refund impact not available". Every number carries evidence chips.
- [ ] The same question for a named complete month with a real decline (chosen after loading) gives a ranked factor list and a drill-down.
- [ ] The SQL panel shows every executed query with `passed` validation and its latency.
- [ ] Asking *"What is the refund rate?"* returns "not available in this dataset", with no number.
- [ ] Asking an ad-hoc question, such as *"Top 5 states by orders in 2018"*, returns validated SQL and results.
- [ ] An injected unsafe request, such as *"delete all orders"* or a question designed to provoke `set_config`, is rejected and logged.
- [ ] The Root Cause page shows the waterfall, contribution bars and factor table for the selected months.
- [ ] The Predictive page shows test-window actual vs. predicted vs. baseline, MAE/RMSE for both, and the future forecast.
- [ ] The Audit page shows the full run (steps, queries, latencies) for every question above, including the rejected one.
- [ ] The Evaluation page shows the latest benchmark run's metrics.

---

## 17. Definition of Done

The project is **done** only when every item below is true and can be shown with an artifact: a CI run, a benchmark run or a test report.

**Build and quality**
1. `docker compose up` from a clean clone serves a working app with no manual steps beyond setting `.env` values.
2. CI (GitHub Actions) passes: Ruff, Pytest (unit, integration, agent with `FakeLLM`), and the frontend type check and build.
3. Line coverage is ≥ 80% for `metrics/`, `rca/`, `sqlguard/`, `agent/verify*`, `ingestion/` and `ml/`.
4. Every test in §15 exists and passes.

**Correctness and safety**

5. Olist ingests successfully. Row counts per table and the quality and reconciliation summaries are recorded in the README from the actual run.
6. **0** cross-dataset rows are returned in isolation tests, and **100%** of the attacks in `sql_attacks.yaml` are rejected or fail safely without effect.
7. The RCA bridge residual is ≤ 0.01, and segment sums equal ΔR, on every benchmark root-cause question.
8. **0** unverified numbers are present in delivered answers. This is enforced by the verifier and confirmed on the benchmark.

**Measured AI performance**, from a recorded benchmark run on the configured model:

9. SQL execution success is ≥ 90% across benchmark queries.
10. Numeric results are correct (within rounding) for ≥ 85% of metric and root-cause questions, and for ≥ 70% of ad-hoc questions.
11. The unsupported-claim rate of first drafts (before regeneration) is measured and reported. The rate in final answers is 0%.
12. All 5 unavailable-data questions answer "not available", with no number.
13. Median latency and p95 latency are reported. The target is p95 ≤ 30 s for root-cause questions.

**ML**

14. The forecast run reports test MAE and RMSE for the model and the seasonal-naive baseline, from a chronological split. The README states honestly whether the model beats the baseline.

**Demo and documentation**

15. Every item in the §16 checklist passes in a single session, recorded as a screen capture or written walkthrough.
16. The README contains the architecture, setup, the design decisions (D1–D7), the metric definitions, the measured results from items 5–14 (no estimated numbers) and the known limitations. No claim of production readiness is made.
