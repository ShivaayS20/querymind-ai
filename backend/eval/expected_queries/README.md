# Expected-value queries

Hand-written SQL for the benchmark's expected values. Each file reads the `core` tables
directly (never the analytics views or the metric registry), so the agent's own templates
are checked against an independent calculation. Files take named parameters (`:start`,
`:end`, ...) given per question in `eval/benchmark.yaml`. `python -m eval.compute_expected`
runs them as `app_rw` inside a read-only transaction with `app.dataset_id` bound (RLS
limits every table to the dataset).

Definitions used: a valid order is one whose status is not `canceled` or `unavailable`;
an order's date is `ordered_at::date`; item revenue is SUM(unit_price × quantity). On
Olist, refunds and discounts are unknown, so the dataset's "revenue" is item revenue.
