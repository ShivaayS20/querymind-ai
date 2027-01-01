# QueryMind AI

[![CI](https://github.com/ShivaayS20/querymind-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/ShivaayS20/querymind-ai/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![React](https://img.shields.io/badge/React-TypeScript-3178C6?logo=react&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)

**Upload your sales data, ask "Why did revenue fall last month?", and get an answer where every number comes from a real SQL query.**

A dashboard shows *that* revenue fell. Finding out *why* usually means slicing the data by hand, by region, category and customer. QueryMind AI does that for you: it splits the change into parts you can check, ranks them, and shows the SQL behind each figure.

![AI Analyst answering "Why did revenue decrease last month?" with ranked findings, evidence links and a revenue bridge](docs/demo/analyst-answer-live.jpg)

## What it does

- **Explains changes.** Splits a revenue change into order volume and average order value, then ranks regions, categories and customer types by how much each contributed.
- **Answers questions in plain English.** Every answer carries its figures, the period used, and the SQL that was run.
- **Takes your own file.** Upload an Excel or CSV sales file with any column names. It suggests the column matching, checks data quality, and builds the dashboard.
- **Flags unusual days and forecasts revenue.** Ridge and XGBoost compete on past data, and the winner is compared with a simple seasonal baseline.
- **Says "not available" instead of guessing.** If the data has no refunds, it will not invent a refund rate.

![Dashboard with KPI cards, daily revenue with unusual days marked around Black Friday 2017, and revenue by region](docs/demo/dashboard-anomalies.jpg)

More screenshots are in the [demo walkthrough](docs/demo.md).

## Results

Measured on the [Olist Brazilian e-commerce dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce): 448,440 rows in six files.

| What was measured | Result |
| --- | --- |
| Benchmark questions answered correctly | **39 of 40** in the latest complete run (best run: 40 of 40) |
| Unsafe SQL attempts blocked | **65 of 65** |
| Unsupported numbers in final answers | **0** in every benchmark run |
| Forecast error (MAE) against the seasonal baseline | **26% lower** on a 56-day test period |
| Automated tests | **630** backend and **29** frontend, run on every push |
| Backend line coverage | **95%** |

The prompts were improved using these same 40 questions, so the benchmark score is not an independent test. Every number, with its source and the weaker runs, is under [Measured results](#measured-results).

## How it works

```mermaid
flowchart LR
    Q["Your question"] --> U["LLM picks the metric,<br/>period and breakdown"]
    U --> C["Code checks the data<br/>can answer it"]
    C --> S["Read-only SQL<br/>runs in PostgreSQL"]
    S --> M["Code calculates<br/>changes and shares"]
    M --> W["LLM writes<br/>the explanation"]
    W --> V{"Code checks<br/>every number"}
    V -->|match| A["Answer with<br/>evidence and SQL"]
    V -->|mismatch| W
```

**The core rule: the LLM never produces a number.** It understands the question and writes the explanation. Every figure comes from a logged query or an evaluated model run, and code checks the draft against those results. If a draft keeps failing the check, a fixed template writes the answer instead.

Three layers keep the data safe:

1. **SQL validator.** Only approved, read-only `SELECT` queries pass.
2. **Database permissions.** Analysis runs as a role that cannot write, even if the validator misses something.
3. **Row-level security.** Each dataset is isolated, and the server sets which one is used, never the LLM.

## Tech stack

| Area | Tools |
| --- | --- |
| Backend | Python 3.12, FastAPI, SQLAlchemy Core, Alembic |
| Database | PostgreSQL 16 with roles and row-level security |
| Question answering | LangGraph, Gemini, sqlglot |
| Data and forecasting | Pandas, NumPy, scikit-learn, XGBoost |
| Frontend | React, TypeScript, Vite, Plotly |
| Quality and delivery | Pytest, Ruff, Vitest, Docker Compose, GitHub Actions |

## Run it yourself

You need Docker Desktop (on Windows, with the WSL 2 backend) and Git. The commands are for PowerShell.

1. **Clone the repository and create `.env`.**

   ```powershell
   git clone https://github.com/ShivaayS20/querymind-ai.git
   cd querymind-ai
   copy .env.example .env
   ```

   Replace every `change-me` value in `.env`. That covers the database role passwords, `JWT_SECRET`, and the demo user's `DEMO_PASSWORD`.

   The LLM settings are needed only for the AI Analyst:
   - `LLM_PROVIDER=gemini`
   - `LLM_MODEL` (`gemini-3.1-flash-lite` was used for the recorded results)
   - `LLM_API_KEY`: a free key from Google AI Studio.

   Without them, the `/ask` endpoint returns 503, and every other page still works.

2. **Start the stack.**

   ```powershell
   docker compose up -d --build
   ```

   On first start, the `db` container creates the roles `qm_owner`, `app_rw` and `analyst_ro`. The `api` container runs `alembic upgrade head` and seeds the demo user.

3. **Open http://localhost:5173** and sign in with `DEMO_EMAIL` / `DEMO_PASSWORD` from `.env`.

4. **Upload a sales file.** On the **Datasets** page choose any Excel or CSV file with one row per sale. QueryMind suggests which column is which and shows the total sales it read; compare that with your own figure, then import. To try it without your own data, use the made-up shop in [`docs/samples/kirana_shop_sales.xlsx`](docs/samples/kirana_shop_sales.xlsx).

5. **Optional: the Olist data.** The benchmark and measured results use it. Download the [Olist Brazilian E-Commerce dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) from Kaggle. Put these six CSVs in `data/olist/`, which is git-ignored:
   - `olist_customers_dataset.csv`
   - `olist_orders_dataset.csv`
   - `olist_order_items_dataset.csv`
   - `olist_order_payments_dataset.csv`
   - `olist_products_dataset.csv`
   - `product_category_name_translation.csv`

   Upload them on the **Datasets** page, under "Upload the Olist demo files instead". The dataset moves through `validating → loading → ready`.

For a local Python environment instead of the container, create `backend\.venv`, run `pip install -e ".[dev]"`, and set the connection URLs in `.env` to `localhost`.

## Pages

| Page | What it shows |
| --- | --- |
| Dashboard | KPI tiles (labelled with the measure used) and comparisons with the previous period. Revenue by day, week or month, with anomaly markers. Orders, AOV, top categories and regions. |
| Datasets | Sales-file upload with column matching and a check before import, or the Olist files. Status and job stage, polled every 2 s. Coverage, complete months, capabilities, files, the quality report and reconciliation. Retry. |
| AI Analyst | Questions and conversations. The answer comes first, then the key figures and charts, then the evidence (value, period, source query). SQL and execution details are folded away below. |
| Root Cause | Month pickers with complete months marked. Total change, volume effect and AOV effect, the revenue bridge, contribution tables per dimension, the drill-down and the historical context. |
| Predictive | The test window (actual vs. predicted vs. baseline), then the future forecast. A table of model and baseline MAE/RMSE, the candidates, and the anomaly list. |
| Audit & Evaluation | Run history with filters, and run detail (steps, SQL, validation, latency). Benchmark runs and per-question results. |

## Under the hood

<details>
<summary><b>Architecture</b></summary>

```
React SPA ──REST/JSON──► FastAPI (one process)
                          ├─ api/          routes, auth, request/response schemas
                          ├─ ingestion/    upload, Olist and sales-file profiles, validation, job runner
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

- Only `sqlguard/` executes analytical SQL. Metric templates, root-cause queries and ad-hoc queries all go through it, as the read-only role `analyst_ro`.
- Row-level security on `core` isolates datasets. The dataset id is set by the server from the authenticated request, never by the LLM.
- The frontend never computes metrics. It renders the API's values and evidence.

Docker Compose runs three services:

| Service | What it runs | Port |
| --- | --- | --- |
| `db` | PostgreSQL 16 | 5432 |
| `api` | FastAPI | 8000 |
| `web` | the React build behind nginx, which proxies `/api` to the API | 5173 |

</details>

<details>
<summary><b>Design decisions (D1–D7)</b></summary>

Short records, with where each one lives in the code, are in [docs/decisions.md](docs/decisions.md).

| # | Decision | Reason |
| --- | --- | --- |
| D1 | **Hybrid query generation.** Metric and root-cause questions use registry SQL templates; the LLM only picks the metric, periods and dimensions. Free-form LLM SQL is only for ad-hoc questions. | The headline feature must not depend on unreliable free-form SQL. |
| D2 | **"Revenue" means net revenue when the data supports it, item revenue otherwise.** The measure used is always labelled. | Revenue is consistent everywhere, and missing refunds are never treated as zero. |
| D3 | **"Last month" means the last complete month in the dataset.** | Olist is historical, and its edge months are nearly empty. |
| D4 | **Modular monolith:** one FastAPI process, one PostgreSQL database, one React app. | One developer maintains it. |
| D5 | **Ingestion runs as jobs stored in PostgreSQL.** | Jobs survive restarts and can be retried, with no extra infrastructure. |
| D6 | **The database enforces isolation and permissions** (roles, owner-rights views, forced RLS). | SQL safety holds even if the application validator fails. |
| D7 | **Code computes every percentage and share before the LLM sees anything.** | The verifier can check each number by exact match. |

</details>

<details>
<summary><b>Metric definitions</b></summary>

All metrics are calculated over valid orders, dated by `ordered_at`, in the dataset currency.

| Metric | Definition | Requires |
| --- | --- | --- |
| `item_revenue` | Σ(unit_price × quantity). Excludes shipping and tax. | — |
| `net_revenue` | item_revenue − discounts − refunds | refunds and discounts known |
| `revenue` | `net_revenue` if available, otherwise `item_revenue`, always labelled | — |
| `shipping_revenue` | Σ shipping_amount, reported separately | — |
| `order_volume` | COUNT(DISTINCT order_id) | — |
| `aov` | revenue ÷ order_volume ("Item AOV" when item revenue is used) | — |
| `revenue_growth` | (current − prior) ÷ prior, same measure in both periods | — |
| `revenue_by_category` / `_region` / `_state` | Revenue by dimension; the segments sum to the total | — |
| `new_vs_returning_revenue` | Revenue split by the customer's first order | — |
| `refund_rate_value` | refunds ÷ item_revenue | refunds present |
| `refund_rate_orders` | Orders with a refund ÷ order_volume | refunds present |
| `cancellation_rate` | Cancelled or unavailable orders ÷ all orders placed | — |
| `cancelled_order_value` | Item value of cancelled or unavailable orders | — |
| `repeat_customer_share` | Customers with ≥ 2 valid orders ÷ customers with ≥ 1 | — |
| `cohort_retention` | Share of a first-order cohort ordering again in months 1–6 | — |

On Olist, refunds, discounts and tax are not recorded, so their capabilities are `unknown`. `revenue` is therefore **item revenue**, and every answer carries the caveat. Refund metrics answer "not available".

</details>

<details>
<summary><b>Running the tests</b></summary>

```powershell
docker compose exec api ruff check .
docker compose exec api pytest -q
docker compose exec api pytest -q --cov=app
```

```powershell
cd frontend
npm ci
npm run typecheck
npm run build
npm test
```

- The backend tests create a throwaway database for each run, migrate it, use small synthetic datasets with hand-calculated values, and drop the database afterwards. They never need the Olist data or an LLM key; the agent tests use a scripted fake LLM.
- The frontend tests render every page against a mocked API client and check the display text helpers.
- CI (`.github/workflows/ci.yml`) runs Ruff and Pytest against a PostgreSQL 16 service, then the frontend type check, build and smoke tests.

</details>

<details>
<summary><b>Running the benchmark</b></summary>

`backend/eval/benchmark.yaml` has 40 questions: 15 metric lookups, 10 root-cause, 10 ad-hoc and 5 about unavailable data. The expected values were computed independently, with 25 hand-written SQL files over the `core` tables (`backend/eval/expected_queries/`). To run the benchmark against a loaded Olist dataset with the configured LLM:

```powershell
docker compose exec api python -m eval.run_benchmark --dataset 2 --pause 6 --git-commit (git rev-parse --short HEAD)
```

`--pause 6` waits between questions to stay under the free tier's per-minute limit; the wait is not counted in the latency. The results appear on the Audit & Evaluation page.

</details>

## Measured results

These numbers come only from recorded runs on the full Olist dataset (dataset 2), as logged in [PROGRESS.md](PROGRESS.md). The benchmark rows are reported as they came out.

<details>
<summary><b>Show all results and their sources</b></summary>

| Measure | Result | Source |
| --- | --- | --- |
| Olist rows loaded | customers 99,441 · orders 99,441 · order items 112,650 · payments 103,886 · products 32,951 · category translation 71; 0 rejected. 96,096 `core` customers after deduplication by `customer_unique_id` | dataset 2, job attempt 3, 2026-12-14 |
| Reconciliation | matched 98,400 · overpaid_installments 235 · mismatch 25 · invalid_payment 5 · no_payments 1 · no_items 775; dataset warning false | `GET /api/datasets/2/quality` |
| Unsafe SQL rejected | 65 of 65 attack cases (100%) | `tests/unit/test_sqlguard_attacks.py`; `eval.run_benchmark.attack_rejection()` |
| Cross-dataset isolation | 0 rows from another dataset in the isolation and RLS tests | `tests/integration/test_isolation.py`, `test_rls.py` |
| Forecast (test window 2018-07-07 → 2018-08-31) | Ridge selected (validation MAE 7,330.88 vs. XGBoost 8,407.32). Test MAE 10,576.53 / RMSE 12,738.36 vs. seasonal-naive baseline MAE 14,290.96 / RMSE 18,214.31. **The model beats the baseline on both.** | forecast_run_id 1, audit run `6d6c4747-89b9-47ce-9d27-6bb9949aafbb` |
| RCA, Aug 2018 vs Jul 2018 | R$ 878,044.27 → R$ 848,860.10 (−R$ 29,184.17). Volume effect +R$ 25,668.66, AOV effect −R$ 54,852.83. Largest contributor: region NE, −R$ 56,356.07 | `POST /api/datasets/2/rca`, also matched by the benchmark's hand-written SQL |
| Backend tests | 630 passed, 0 failed | `pytest -q`, 2026-12-31 |
| Line coverage | metrics 93% · rca 94% · sqlguard 99% · ingestion 93% · ml 99% · agent/verify 98% (all of `app/`: 95%) | `pytest -q --cov=app`, 2026-12-24 |
| Frontend | type check clean, build passes, 29 of 29 tests pass | `npm run typecheck`, `npm run build`, `npm test`, 2027-01-01 |
| Benchmark (40 questions) | run 8: **40 / 40** · latest complete run (run 10): **39 / 40** · earlier runs: 24, 35, 40, 29 (the last 11 hit the free tier's daily limit), 40, 39; run 7 was stopped before any question finished. After the 2026-12-25 changes: run 9 35, run 10 39 (root-cause questions stopped by the database time limit; one wrong refusal in run 9), then run 11 with only the 10 root-cause questions after the fix: 10 / 10. The prompts were improved on these same questions, so this is not an independent test | eval runs 1–11, `gemini-3.1-flash-lite`, 2026-12-22 to 2026-12-25 |
| SQL execution success | 94 / 94 (100%); 100% in runs 1–8 and 11; runs 9 and 10 had 4 and 1 timeouts | eval run 8 |
| Numeric correctness | metric 15 / 15 · root cause 10 / 10 · ad-hoc 10 / 10 | eval run 8 |
| Unsupported claims | 0 of 190 first-draft claims (run 5: 9 of 196); **0** in final answers in every run | eval runs 5, 8 |
| Unavailable-data questions | 5 / 5 | eval run 8 |
| Latency p50 / p95 | root cause 11.0 s / **13.5 s** (target p95 ≤ 30 s: met; run 5 missed it with 32.4 s) · all questions 6.3 s / 11.8 s | eval runs 5, 8 |

The same 40 questions were used to find and fix problems between the runs, so the score is **not an independent test**. One of them, "Top 5 states by orders in 2018", is also a worked example in the SQL prompt (`backend/app/agent/catalog.yaml`), which makes it an easy case.

</details>

## Known limitations

This is a portfolio project and **not production software**. The main limits are the free LLM tier (500 requests a day), files of one table with one row per sale, and forecasting of daily revenue only.

<details>
<summary><b>Show all limitations</b></summary>

- **Benchmark periods.** "In 2018" resolves to complete months (January–August, decision D3); some expected queries use the whole calendar year, which differs by one order.
- **Free-tier LLM limits.** Gemini's free tier allowed 500 requests per day for this model, plus a per-minute limit. Above that, questions fail with a clear message or fall back to a template answer. Slow calls are retried within a 30 s limit.
- **Speed depends on the model service.** The SQL for a root-cause answer takes about 4–7 s; the rest is waiting for the model. When the free tier is slow, answers can take over 30 s or fail with a clear message.
- **The verifier checks numbers, citations and causal words, not rankings.** A sentence can call something "the largest contributor" with a correct number and still be loosely worded.
- **Sales files must be one table with one row per sale or item.** Pivoted sheets (months as columns), several files at once and old `.xls` files are not supported. Column matching knows English names; other names are chosen by hand.
- **Returns in a sales file** (negative rows) are reported but not subtracted. Use a refund column for that.
- **Sales files were tested with small made-up files,** the largest with 8,680 rows. The benchmark covers Olist only.
- **Olist has no refunds, discounts or tax,** so net revenue and refund metrics are never available on it.
- **Query speed.** The analytics views aggregate the whole dataset on each query. On full Olist, a root-cause analysis takes about 4.5–6 s (measured 4.66–5.98 s) and the dashboard about 5.5–7.5 s (measured 5.64 s and 7.45 s). See PROGRESS, "Open items".
- **Forecasting is a daily-revenue model only.** Ridge and XGBoost with lag features at least 28 days back, a 28-day horizon, retrained on demand. There are no prediction intervals.
- **The free Gemini tier** may use prompts to improve Google's models. Questions and schema context are sent to it; query results are summarised as evidence values.
- **Security is designed in but not hardened for the internet.** It includes database roles, RLS, a SQL validator, JWT auth, audit logs, a limit on wrong passwords, and a view-only demo mode with daily AI question limits (`DEMO_MODE`). Other requests are not rate-limited, and there is no password reset, HTTPS termination or multi-user administration.

</details>

## Documentation

- [Specification](docs/QUERYMIND_PROJECT.md): the full planned design.
- [Design decisions](docs/decisions.md): why it is built this way, and where each decision lives in the code.
- [Demo walkthrough](docs/demo.md): a 16-step check of the whole app.
- [Build notes](PROGRESS.md): what was built, tested and changed along the way.
