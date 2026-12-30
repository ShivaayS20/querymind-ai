// Typed fetch wrapper: JWT from localStorage, the API's single error shape, logout on 401.
import type {
  AnomalyResult,
  ApiErrorBody,
  AskResponse,
  Conversation,
  Dashboard,
  DatasetDetail,
  DatasetSummary,
  EvalRun,
  EvalRunDetail,
  ForecastRun,
  Me,
  MetricResult,
  Page,
  Period,
  QualityReport,
  RcaResult,
  RunDetail,
  RunSummary,
  SalesPreview,
} from "./types";

const TOKEN_KEY = "querymind.token";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly details: unknown = null,
  ) {
    super(message);
  }
}

let onUnauthorized: () => void = () => {};

export function setUnauthorizedHandler(handler: () => void): void {
  onUnauthorized = handler;
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

type Query = Record<string, string | number | undefined | null>;

async function request<T>(
  method: string,
  path: string,
  options: { query?: Query; json?: unknown; form?: FormData } = {},
): Promise<T> {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(options.query ?? {})) {
    if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
  }
  const url = `/api${path}${params.size ? `?${params}` : ""}`;
  const headers: Record<string, string> = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  let body: BodyInit | undefined;
  if (options.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.json);
  } else if (options.form) {
    body = options.form;
  }
  const response = await fetch(url, { method, headers, body });
  if (response.status === 204) return undefined as T;
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const err = (data as ApiErrorBody | null)?.error;
    if (response.status === 401 && path !== "/auth/login") {
      setToken(null);
      onUnauthorized();
    }
    throw new ApiError(response.status, err?.message ?? response.statusText, err?.details);
  }
  return data as T;
}

const ds = (id: number) => `/datasets/${id}`;

export const api = {
  login: (email: string, password: string) =>
    request<{ access_token: string }>("POST", "/auth/login", { json: { email, password } }),
  authOptions: () => request<{ demo: boolean }>("GET", "/auth/options"),
  demo: () => request<{ access_token: string }>("POST", "/auth/demo"),
  me: () => request<Me>("GET", "/auth/me"),

  datasets: () => request<DatasetSummary[]>("GET", "/datasets"),
  dataset: (id: number) => request<DatasetDetail>("GET", ds(id)),
  quality: (id: number) => request<QualityReport>("GET", `${ds(id)}/quality`),
  upload: (form: FormData) =>
    request<{ dataset_id: number; job_id: number }>("POST", "/datasets", { form }),
  previewSales: (form: FormData) => request<SalesPreview>("POST", "/datasets/preview", { form }),
  retry: (id: number) => request<{ job_id: number }>("POST", `${ds(id)}/retry`),

  dashboard: (id: number, start: string, end: string, grain: string) =>
    request<Dashboard>("GET", `${ds(id)}/dashboard`, { query: { start, end, grain } }),
  metric: (id: number, key: string, query: Query) =>
    request<MetricResult>("GET", `${ds(id)}/metrics/${key}`, { query }),
  anomalies: (id: number, start?: string, end?: string) =>
    request<AnomalyResult>("GET", `${ds(id)}/anomalies`, { query: { start, end } }),
  rca: (id: number, current: Period, baseline: Period | null) =>
    request<RcaResult>("POST", `${ds(id)}/rca`, {
      json: { metric: "revenue", current, ...(baseline ? { baseline } : {}) },
    }),

  ask: (id: number, question: string, conversationId: string | null) =>
    request<AskResponse>("POST", `${ds(id)}/ask`, {
      json: { question, ...(conversationId ? { conversation_id: conversationId } : {}) },
    }),
  conversations: (id: number, limit: number, offset: number) =>
    request<Page<Conversation>>("GET", `${ds(id)}/conversations`, { query: { limit, offset } }),
  runs: (id: number, query: Query) => request<Page<RunSummary>>("GET", `${ds(id)}/runs`, { query }),
  run: (runId: string) => request<RunDetail>("GET", `/runs/${runId}`),

  forecast: (id: number) => request<ForecastRun>("GET", `${ds(id)}/forecast`),
  trainForecast: (id: number) => request<ForecastRun>("POST", `${ds(id)}/forecast/train`),

  evalRuns: () => request<Page<EvalRun>>("GET", "/evaluation/runs"),
  evalRun: (id: number) => request<EvalRunDetail>("GET", `/evaluation/runs/${id}`),
};

export type Api = typeof api;
