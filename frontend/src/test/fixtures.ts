// Small API responses for the smoke tests. Shapes follow src/api/types.ts; values are arbitrary.
import type {
  AnomalyResult, AskResponse, Conversation, Dashboard, DatasetDetail, DatasetSummary, EvalRun,
  EvalRunDetail, ForecastRun, MetricResult, Page, QualityReport, RcaResult, RunDetail, RunSummary,
  SalesPreview,
} from "../api/types";

const page = <T,>(items: T[]): Page<T> => ({ items, total: items.length, limit: 20, offset: 0 });
const period = { start: "2018-07-01", end: "2018-07-31" };
const base = { start: "2018-06-01", end: "2018-06-30" };

export const datasets: DatasetSummary[] = [{
  dataset_id: 2, name: "Olist", source_profile: "olist_v1", currency: "BRL", status: "ready",
  created_at: "2026-12-01T10:00:00Z", ready_at: "2026-12-01T10:05:00Z",
  job_status: "succeeded", job_stage: "done",
}];

export const detail: DatasetDetail = {
  dataset_id: 2, name: "Olist", source_profile: "olist_v1", status: "ready", currency: "BRL",
  coverage_start: "2018-01-01", coverage_end: "2018-08-31",
  complete_months: ["2018-06-01", "2018-07-01"], capabilities: { refunds: "none", discounts: "none" },
  created_at: "2026-12-01T10:00:00Z", ready_at: "2026-12-01T10:05:00Z",
  job: { job_id: 1, status: "succeeded", stage: "done", attempt: 1, max_attempts: 3,
         error_message: null, heartbeat_at: null, created_at: "2026-12-01T10:00:00Z",
         started_at: null, finished_at: null },
  files: [{ logical_table: "orders", original_filename: "olist_orders_dataset.csv", size_bytes: 10,
            rows_read: 5, rows_loaded: 5, rows_rejected: 0 }],
};

export const quality: QualityReport = {
  dataset_id: 2, status: "ready",
  checks: [{ check_name: "duplicate_key", issues: [{ severity: "warning", column_name: "order_id",
    affected_rows: 1, amount: null, action_taken: "dropped", details: {}, logical_table: "orders" }] }],
  reconciliation: { classes: [{ class: "exact", severity: "info", orders: 5, abs_diff_amount: 0,
                                sum_diff: 0, valid_orders: true }], warning: false, dataset: null },
};

const series = [{ period: "2018-07-01", value: 10 }, { period: "2018-07-02", value: 12 }];

export const dashboard: Dashboard = {
  period, previous_period: base, measure_used: "item revenue",
  kpis: [{ metric: "revenue", display_name: "Revenue", unit: "currency", measure_used: "item revenue",
           value: 22, previous: 20, change: 0.1, status: "ok", previous_status: "ok" }],
  revenue_series: { grain: "day", measure_used: "item revenue", status: "ok", points: series },
  top_categories: { measure_used: "item revenue", segments: [{ segment: "toys", value: 22 }] },
  regions: { measure_used: "item revenue", segments: [{ segment: "Southeast", value: 22 }] },
  caveats: ["Refunds are not available."], run_id: "r1",
};

export const metric: MetricResult = {
  metric: "aov", display_name: "AOV", unit: "currency", measure_used: "item revenue / orders",
  period, grain: "day", status: "ok", caveats: [], value: null, series, breakdown: null, run_id: "r2",
};

export const anomalies: AnomalyResult = {
  start: period.start, end: period.end, measure_used: "item revenue", window_days: 28, threshold: 3.5,
  anomalies: [{ date: "2018-07-02", value: 12, median: 10, mad: 1, z: 1.35, direction: "spike" }],
  run_id: "r3",
};

export const forecast: ForecastRun = {
  forecast_run_id: 1, model_name: "ridge", train_start: "2017-01-01", train_end: "2018-05-01",
  validation_start: "2018-05-02", validation_end: "2018-06-30", test_start: "2018-07-01",
  test_end: "2018-08-31", horizon_days: 28, mae: 1, rmse: 2, baseline_mae: 3, baseline_rmse: 4,
  beats_baseline: true, measure_used: "item revenue",
  candidates: [{ model: "ridge", validation_mae: 1, validation_rmse: 2 }],
  test: [{ date: "2018-07-01", actual: 10, predicted: 11, baseline: 9 }],
  future: [{ date: "2018-09-01", forecast: 12 }], created_at: "2026-12-01T10:00:00Z",
};

const evidence = [
  { id: "E1", label: "Revenue, baseline", value: 20, unit: "currency", display: "R$ 20.00",
    period: { baseline: base }, filters: {}, metric_key: "revenue", measure_used: "item revenue",
    source_query_id: 7, status: "ok" },
  { id: "E2", label: "Revenue, current", value: 22, unit: "currency", display: "R$ 22.00",
    period: { current: period }, filters: {}, metric_key: "revenue", measure_used: "item revenue",
    source_query_id: 7, status: "ok" },
  { id: "E3", label: "Volume effect", value: 0, unit: "currency", display: "R$ 0.00",
    period: { current: period, baseline: base }, filters: {}, metric_key: "revenue",
    measure_used: "item revenue", source_query_id: 7, status: "ok" },
  { id: "E4", label: "AOV effect", value: 2, unit: "currency", display: "R$ 2.00",
    period: { current: period, baseline: base }, filters: {}, metric_key: "revenue",
    measure_used: "item revenue", source_query_id: 7, status: "ok" },
];

export const askResponse: AskResponse = {
  run_id: "run-1", conversation_id: "conv-1", status: "succeeded", route: "rca",
  answer: { summary: "Revenue rose.", caveats: ["Refunds are not available."],
            findings: [{ text: "Revenue went from R$ 20.00 to R$ 22.00.", evidence_ids: ["E1", "E2"],
                         kind: "change" }] },
  verification: { passed: true, fallback: null, claims_total: 2, claims_unsupported: 0, errors: [] },
  evidence,
  queries: [{ query_id: 7, node: "run_templates", origin: "template", metric_key: "revenue",
              sql_text: "SELECT 1", validation_status: "valid", rejection_reason: null,
              execution_status: "ok", row_count: 1, truncated: false, latency_ms: 5 }],
};

export const conversations: Page<Conversation> = page([{
  conversation_id: "conv-1", started_at: "2026-12-01T10:00:00Z", last_at: "2026-12-01T10:00:00Z",
  runs: [{ run_id: "run-1", question: "Why did revenue change?", route: "rca", status: "succeeded",
           started_at: "2026-12-01T10:00:00Z", latency_ms: 900 }],
}]);

const runSummary: RunSummary = {
  run_id: "run-1", conversation_id: "conv-1", dataset_id: 2, question: "Why did revenue change?",
  intent: "rca", route: "rca", status: "succeeded", llm_model: null, prompt_tokens: null,
  completion_tokens: null, error: null, started_at: "2026-12-01T10:00:00Z",
  finished_at: "2026-12-01T10:00:01Z", latency_ms: 900,
};

export const runs: Page<RunSummary> = page([runSummary]);

export const runDetail: RunDetail = {
  ...runSummary, answer: { answer: askResponse.answer, evidence }, verification: askResponse.verification!,
  steps: [{ step_id: 1, seq: 1, node: "classify_intent", status: "succeeded", attempt: 1,
            input_summary: {}, output_summary: {}, error: null, started_at: "2026-12-01T10:00:00Z",
            latency_ms: 3 }],
  queries: askResponse.queries,
};

export const rca: RcaResult = {
  metric: "revenue", measure_used: "item revenue", status: "ok", current: period, baseline: base,
  totals: { revenue0: 20, revenue1: 22, orders0: 2, orders1: 2, aov0: 10, aov1: 11, delta_revenue: 2,
            growth: 0.1, volume_effect: 0, aov_effect: 2, residual: 0 },
  contributions: [{ dimension: "category", other: null,
                    segments: [{ segment: "toys", revenue0: 20, revenue1: 22, delta: 2, share: 1 }] }],
  contributors: [{ dimension: "category", segment: "toys", delta: 2, share: 1 }],
  offsets: [],
  drilldown: { triggered: false, reason: "the top contributor's share is below the threshold" },
  cancellations: { rate0: 0, rate1: 0, cancelled0: 0, cancelled1: 0 },
  refunds: { status: "not_available", missing: ["refunds data is none in this dataset"] },
  history: { status: "ok", label: "largest increase among the last 2 monthly changes" },
  caveats: [], evidence, run_id: "run-2",
};

export const evalRuns: Page<EvalRun> = page([]);
export const evalRun = null as unknown as EvalRunDetail;

export const salesPreview: SalesPreview = {
  file: "shop.csv", sheets: [], currency: "INR", notes: [], mapping_problems: [],
  columns: [{ name: "Bill Date", samples: ["25/01/2024"] }, { name: "Item", samples: ["Tea"] },
            { name: "Amount", samples: ["120"] }],
  mapping: { sheet: null, header_row: 1, date_order: "dmy", decimal_comma: false,
             columns: { order_date: "Bill Date", line_total: "Amount", category: "Item" } },
  check: { rows: 11, usable_rows: 10, orders: 8, cancelled_orders: 0, sales: 1234.5, cancelled_sales: 0,
           first_date: "2024-01-01", last_date: "2024-01-31",
           problems: [{ problem: "summary_row", rows: 1, examples: [{ row: 12, value: "" }] }],
           notes: [], warnings: [], blocking: null },
};
