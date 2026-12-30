# Design decisions

The seven decisions from the spec (`docs/QUERYMIND_PROJECT.md` §1), with where each one lives in the code. After them come the deviations from the spec that were recorded in `PROGRESS.md` while building.

## D1 — Hybrid query generation

**Decision.** Metric and root-cause questions run registry SQL templates (`backend/metrics/registry.yaml`). The LLM only picks the metric, the periods and the dimensions. Free-form LLM SQL is used only for ad-hoc questions.

**Why.** The headline feature, explaining a revenue change, must never depend on SQL that a model wrote on the fly.

**Where.**
- `app/metrics/engine.py` and `app/rca/engine.py` render templates.
- `app/agent/nodes/adhoc.py` is the only place where LLM SQL is generated, and it goes through `sqlguard`, with at most 2 repairs.

## D2 — "Revenue" means net revenue when possible, item revenue otherwise

**Decision.** `revenue` resolves to `net_revenue` when refunds and discounts are known (`present` or `none`), and to `item_revenue` otherwise. The measure used is always returned as `measure_used`.

**Why.** Revenue stays consistent across the dashboard, RCA and the agent, and the system never pretends that unknown refunds are zero.

**Where.** `app/metrics/engine.py` (`DatasetInfo.net_available`), plus the caveat text in the registry. On Olist, refunds and discounts are `unknown`, so revenue is item revenue, and every answer and chart says so.

## D3 — "Last month" is the last complete month in the data

**Decision.** Relative periods resolve against the dataset's complete months, not against the calendar.

**Why.** Olist is historical (2016–2018), and its first and last months are nearly empty.

**Where.** `app/agent/periods.py`. `complete_months` is computed at ingestion and stored on `meta.datasets`.

## D4 — Modular monolith

**Decision.** One FastAPI process, one PostgreSQL database and one React app, run with Docker Compose as `db`, `api` and `web`.

**Why.** A single developer maintains it. There are no queues, caches or extra services to operate.

## D5 — Ingestion jobs live in PostgreSQL

**Decision.** An upload creates a row in `meta.ingestion_jobs`. A runner inside the API process claims jobs with `FOR UPDATE SKIP LOCKED`, sends heartbeats, and requeues stale jobs.

**Why.** Jobs survive an API restart and can be retried, without Celery or Redis.

**Where.** `app/ingestion/runner.py`. A retry resets the attempt counter (`POST /api/datasets/{id}/retry`).

## D6 — The database enforces isolation and permissions

**Decision.**
- `qm_owner` owns the objects.
- `app_rw` writes staging, core and meta.
- `analyst_ro` can only read the `analytics` views.
- `core` tables have forced row-level security keyed on `app.dataset_id`, which the server sets with `SET LOCAL` from the authenticated request, never from the LLM.

**Why.** SQL safety must hold even if the application validator (`sqlguard`) has a bug.

**Where.** `backend/db-init/01-init.sh`, `migrations/versions/0001_*`, `app/db.py` (`dataset_transaction`) and `app/sqlguard/`.

## D7 — Code computes every number before the LLM sees it

**Decision.** Percentages, shares, the bridge and the rankings are computed in Python. They are stored as evidence items (`E1`, `E2` …) with their value, period and source query. The writer may only cite them, and the verifier checks every number in the draft against the cited evidence. If the draft fails twice, the system falls back to a deterministic template answer, which is also verified.

**Why.** Every delivered number can be traced to a logged query and checked by exact match.

**Where.** `app/agent/evidence.py`, `app/agent/verify.py` and `app/agent/nodes/answer.py`.

## D8 — Any sales file is mapped by the user, not by the AI

**Decision.** Column names are matched with a fixed word list and checks on the values. The user confirms the columns and compares the total before importing. The file is then loaded into the same `core` tables as Olist.

**Why.** A wrong column gives wrong revenue everywhere, so a person has to confirm it. No file content is sent to a language model for this. Because the tables are the same, every metric, the root-cause engine, the forecast and the SQL guard work unchanged.

**Where.** `app/ingestion/profile_sales.py` (reading and suggestions), `app/ingestion/load_sales.py` (loading), `components/SalesUpload.tsx`.

## D9 — A public demo is a view-only visit, not a shared account

**Decision.** With `DEMO_MODE` on, one click gives a token marked as a visitor. The server refuses every change for such a token, whatever the page shows. AI questions are counted in the audit table, per visitor and in total.

**Why.** A published password would let anyone delete the data. The total limit protects the free AI quota; the limit per visitor stops one person from using it all. Counting in the database survives a restart, which happens often on free hosting.

**Limits.** Visitors behind one address (an office, a mobile network) share a limit. The wrong-password limit is kept in memory, so a restart clears it.

**Where.** `app/api/limits.py`, `app/api/deps.py` (`FullUser`), migration `0008_demo_visitors`.

---

## Deviations from the spec

The full notes are in `PROGRESS.md`, under each day. These are the ones that change the design described in the spec.

- **Database setup.** Role defaults and the `set_config` revoke are in `backend/db-init/01-init.sh`, not in an Alembic migration, because `qm_owner` deliberately lacks CREATEROLE and superuser. `qm_owner` has `CREATEDB` so the tests can create a throwaway database. Alembic refuses to run as a superuser.
- **Agent graph (Day 8).** SQL generation, validation and execution are one node, `generate_sql`. With three separate nodes, the spec's 12-step limit and its repair limit cannot both hold. A regeneration is skipped when it would not fit in 12 steps; the verified template answer is used instead.
- **RCA route (Day 7).** `build_plan → decompose`, with no separate `run_templates` node, because the RCA engine runs its own registry templates.
- **Drill-down from `state` (Day 6).** A `state` top contributor drills into category, like region does.
- **Oversized `LIMIT`** is lowered to 1,000, not rejected (spec §9.3 step 6). `LIMIT (subquery)` and `FETCH FIRST` are rejected.
- **Payment orphans (Day 4).** Payments whose order is missing are quarantined, because `core.payments` has an FK to orders.
- **Forecasting (Day 9).**
  - XGBoost comes from `xgboost-cpu`, the official CPU-only build of the same library.
  - Day of week and month are one-hot encoded.
  - Predictions are clipped at 0.
  - The series starts at the latest unbroken run of complete months (2016-12 for Olist).
- **Frontend (Day 10).**
  - Pages are switched by the URL hash (`#/dashboard` …), with no router library, in line with the no-extra-libraries rule.
  - The Dashboard draws anomaly markers on the daily grain only; the anomaly detector is daily.
  - The production bundle is one 4.9 MB file, almost all of it `plotly.js-dist-min`.
