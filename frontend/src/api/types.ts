// TypeScript mirrors of the API responses (backend/app/api). Dates arrive as ISO strings.
// Money and ratios arrive as JSON numbers computed by the API; the UI never recomputes them.

export type DatasetStatus = "validating" | "queued" | "loading" | "ready" | "failed" | string;
export type Capability = "present" | "none" | "unknown" | string;

export interface ApiErrorBody {
  error: { code: number; message: string; details: unknown };
}

export interface Me {
  user_id: number;
  email: string;
  read_only: boolean; // a visitor of the public demo
}

export interface DatasetSummary {
  dataset_id: number;
  name: string;
  source_profile: string;
  currency: string;
  status: DatasetStatus;
  created_at: string;
  ready_at: string | null;
  job_status: string | null;
  job_stage: string | null;
}

export interface ImportMapping {
  sheet: string | null;
  header_row: number;
  date_order: "dmy" | "mdy";
  decimal_comma: boolean;
  columns: Record<string, string>; // field -> column name in the file
}

/** POST /datasets/preview: suggested columns, and what loading the file would give. */
export interface SalesPreview {
  file: string;
  sheets: string[];
  columns: { name: string; samples: string[] }[];
  mapping: ImportMapping;
  currency: string | null;
  notes: string[];
  mapping_problems: string[];
  check: {
    rows: number;
    usable_rows: number;
    orders: number;
    cancelled_orders: number;
    sales: number;
    cancelled_sales: number;
    first_date: string | null;
    last_date: string | null;
    problems: { problem: string; rows: number; examples: { row: number; value: string }[] }[];
    notes: { note: string; rows: number }[];
    warnings: string[];
    blocking: string | null;
  } | null;
}

export interface IngestionJob {
  job_id: number;
  status: string;
  stage: string | null;
  attempt: number;
  max_attempts: number;
  error_message: string | null;
  heartbeat_at: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface DatasetFile {
  logical_table: string;
  original_filename: string;
  size_bytes: number;
  rows_read: number | null;
  rows_loaded: number | null;
  rows_rejected: number | null;
}

export interface DatasetDetail {
  dataset_id: number;
  name: string;
  source_profile: string;
  status: DatasetStatus;
  currency: string;
  coverage_start: string | null;
  coverage_end: string | null;
  complete_months: string[] | null;
  capabilities: Record<string, Capability> | null;
  error_message?: string | null;
  created_at: string;
  ready_at: string | null;
  job: IngestionJob | null;
  files: DatasetFile[];
}

export interface QualityIssue {
  severity: string;
  column_name: string | null;
  affected_rows: number | null;
  amount: number | null;
  action_taken: string | null;
  details: unknown;
  logical_table: string | null;
}

export interface ReconciliationClass {
  class: string;
  severity: string;
  orders: number;
  abs_diff_amount: number | null;
  sum_diff: number | null;
  valid_orders: boolean | null;
}

export interface QualityReport {
  dataset_id: number;
  status: DatasetStatus;
  checks: { check_name: string; issues: QualityIssue[] }[];
  reconciliation: {
    classes: ReconciliationClass[];
    warning: boolean;
    dataset: Record<string, unknown> | null;
  };
}

export interface Period {
  start: string;
  end: string;
}

export interface Kpi {
  metric: string;
  display_name: string;
  unit: string;
  measure_used: string | null;
  value: number | null;
  previous: number | null;
  change: number | null;
  status: string;
  previous_status: string;
}

export interface SeriesPoint {
  period: string;
  value: number | null;
}

export interface Segment {
  segment: string;
  value: number | null;
}

export interface Dashboard {
  period: Period;
  previous_period: Period;
  measure_used: string | null;
  kpis: Kpi[];
  revenue_series: {
    grain: string;
    measure_used: string | null;
    status: string;
    points: SeriesPoint[];
  };
  top_categories: { measure_used: string | null; segments: Segment[] };
  regions: { measure_used: string | null; segments: Segment[] };
  caveats: string[];
  run_id: string;
}

export interface MetricResult {
  metric: string;
  display_name: string;
  unit: string;
  measure_used: string | null;
  period: Period;
  grain: string | null;
  status: string;
  caveats: string[];
  value: number | null;
  series: SeriesPoint[] | null;
  breakdown: Segment[] | null;
  run_id: string;
}

export interface Anomaly {
  date: string;
  value: number;
  median: number;
  mad: number;
  z: number | null;
  direction: "spike" | "drop";
}

export interface AnomalyResult {
  start: string;
  end: string;
  measure_used: string | null;
  window_days: number;
  threshold: number;
  anomalies: Anomaly[];
  run_id: string;
}

export interface ForecastPoint {
  date: string;
  actual: number;
  predicted: number;
  baseline: number;
}

export interface ForecastRun {
  forecast_run_id: number;
  model_name: string;
  train_start: string;
  train_end: string;
  validation_start: string;
  validation_end: string;
  test_start: string;
  test_end: string;
  horizon_days: number;
  mae: number;
  rmse: number;
  baseline_mae: number;
  baseline_rmse: number;
  beats_baseline: boolean;
  measure_used: string | null;
  candidates: { model: string; validation_mae: number; validation_rmse: number }[];
  test: ForecastPoint[];
  future: { date: string; forecast: number }[];
  created_at: string;
}

export interface Evidence {
  id: string;
  label: string;
  value: number | null;
  unit: string;
  display: string;
  period: Record<string, unknown>;
  filters: Record<string, unknown>;
  metric_key: string | null;
  measure_used: string | null;
  source_query_id: number | null;
  status: string;
}

export interface Finding {
  text: string;
  evidence_ids: string[];
  kind: string;
}

export interface Answer {
  summary: string;
  findings: Finding[];
  caveats: string[];
  clarification?: string;
}

export interface Verification {
  passed: boolean;
  fallback: string | null;
  claims_total: number;
  claims_unsupported: number;
  errors: string[];
  attempts?: unknown[];
}

export interface QueryRow {
  query_id: number;
  node?: string | null;
  step_id?: number | null;
  origin: string;
  metric_key: string | null;
  sql_text: string;
  validation_status: string;
  rejection_reason: string | null;
  execution_status: string;
  row_count: number | null;
  truncated: boolean | null;
  latency_ms: number | null;
  error?: string | null;
}

export interface AskResponse {
  run_id: string;
  conversation_id: string;
  status: string;
  route?: string;
  answer: Answer;
  verification?: Verification | null;
  evidence: Evidence[];
  queries: QueryRow[];
}

export interface RunSummary {
  run_id: string;
  conversation_id: string | null;
  dataset_id: number;
  question: string | null;
  intent: string | null;
  route: string | null;
  status: string;
  llm_model: string | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  error: string | null;
  started_at: string;
  finished_at: string | null;
  latency_ms: number | null;
}

export interface StepRow {
  step_id: number;
  seq: number;
  node: string;
  status: string;
  attempt: number;
  input_summary: unknown;
  output_summary: unknown;
  error: string | null;
  started_at: string;
  latency_ms: number | null;
}

export interface RunDetail extends RunSummary {
  answer: { answer?: Answer; evidence?: Evidence[]; summary?: string } | null;
  verification: Verification | null;
  steps: StepRow[];
  queries: QueryRow[];
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface Conversation {
  conversation_id: string;
  started_at: string;
  last_at: string;
  runs: { run_id: string; question: string | null; route: string | null; status: string;
          started_at: string; latency_ms: number | null }[];
}

export interface RcaSegment {
  segment: string;
  revenue0: number;
  revenue1: number;
  delta: number;
  share: number | null;
  orders0?: number;
  orders1?: number;
}

export interface RcaFactor {
  dimension: string;
  segment: string;
  delta: number;
  share: number | null;
}

export interface RcaResult {
  metric: string;
  measure_used: string | null;
  status: string;
  current: Period;
  baseline: Period;
  totals: {
    revenue0: number;
    revenue1: number;
    orders0: number;
    orders1: number;
    aov0: number | null;
    aov1: number | null;
    delta_revenue: number;
    growth: number | null;
    volume_effect: number;
    aov_effect: number;
    residual: number;
  };
  contributions: { dimension: string; segments: RcaSegment[]; other: RcaSegment | null }[];
  contributors: RcaFactor[];
  offsets: RcaFactor[];
  drilldown: {
    triggered: boolean;
    reason: string;
    parent?: { dimension: string; segment: string };
    dimension?: string;
    segments?: RcaSegment[];
  };
  cancellations: { rate0: number | null; rate1: number | null; cancelled0: number | null;
                   cancelled1: number | null; status?: string; missing?: string[] };
  refunds: { status: string; missing?: string[] };
  history: { status: string; label?: string; reason?: string };
  caveats: string[];
  evidence: Evidence[];
  run_id: string;
}

export interface EvalSummary {
  questions: number;
  passed: number;
  sql_execution_success: { succeeded: number; total: number; rejected: number;
                           rate: number | null };
  numeric_correctness: Record<string, { correct: number; total: number; rate: number | null }>;
  intent_accuracy: { correct: number; total: number; rate: number | null };
  metric_key_accuracy: { correct: number; total: number; rate: number | null };
  first_draft_unsupported_claim_rate: { unsupported: number; total: number;
                                        rate: number | null };
  final_unsupported_numbers: number;
  unavailable_handling: { handled: number; total: number };
  latency_ms: { all: { p50: number | null; p95: number | null };
                rca: { p50: number | null; p95: number | null } };
  unsafe_sql_rejection: { rejected: number; total: number; rate: number | null };
}

export interface EvalRun {
  eval_run_id: number;
  git_commit: string | null;
  llm_model: string | null;
  summary: EvalSummary | null;
  started_at: string;
  finished_at: string | null;
}

export interface EvalResult {
  question_id: string;
  question: string;
  category: string;
  passed: boolean;
  pass_flags: Record<string, unknown>;
  latency_ms: number | null;
  details: Record<string, unknown>;
}

export interface EvalRunDetail extends EvalRun {
  results: EvalResult[];
}
