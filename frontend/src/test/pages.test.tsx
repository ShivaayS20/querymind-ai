// Smoke tests: every page renders against a mocked API client without crashing.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as f from "./fixtures";

vi.mock("../components/Plot", () => ({
  Chart: ({ title, subtitle }: { title: string; subtitle: string }) => (
    <figure data-testid="chart">{title} · {subtitle}</figure>
  ),
}));

vi.mock("../api/client", () => {
  const ok = <T,>(value: T) => vi.fn(() => Promise.resolve(value));
  return {
    ApiError: class ApiError extends Error {},
    getToken: () => "token",
    setToken: vi.fn(),
    setUnauthorizedHandler: vi.fn(),
    api: {
      login: ok({ access_token: "token" }),
      authOptions: ok({ demo: false }),
      demo: ok({ access_token: "demo-token" }),
      me: ok({ user_id: 1, email: "demo@querymind.local", read_only: false }),
      datasets: ok(f.datasets),
      dataset: ok(f.detail),
      quality: ok(f.quality),
      upload: ok({ dataset_id: 3, job_id: 3 }),
      previewSales: ok(f.salesPreview),
      retry: ok({ job_id: 4 }),
      dashboard: ok(f.dashboard),
      metric: ok(f.metric),
      anomalies: ok(f.anomalies),
      rca: ok(f.rca),
      ask: ok(f.askResponse),
      conversations: ok(f.conversations),
      runs: ok(f.runs),
      run: ok(f.runDetail),
      forecast: ok(f.forecast),
      trainForecast: ok(f.forecast),
      evalRuns: ok(f.evalRuns),
      evalRun: ok(f.evalRun),
    },
  };
});

const { App } = await import("../App");
const { AppContext } = await import("../components/AppContext");
const { Login } = await import("../pages/Login");
const { Dashboard } = await import("../pages/Dashboard");
const { Datasets } = await import("../pages/Datasets");
const { Analyst } = await import("../pages/Analyst");
const { RootCause } = await import("../pages/RootCause");
const { Predictive } = await import("../pages/Predictive");
const { Audit } = await import("../pages/Audit");
const { AnswerView } = await import("../components/AnswerView");

const { api, setToken } = await import("../api/client");

function withDataset(ui: ReactElement, readOnly = false) {
  return render(
    <AppContext.Provider value={{ datasets: f.datasets, datasetId: 2, readOnly, setDatasetId: () => {},
                                  refreshDatasets: async () => {} }}>
      {ui}
    </AppContext.Provider>,
  );
}

describe("pages render with a mocked API", () => {
  beforeEach(() => localStorage.clear());

  it("Login", () => {
    render(<Login onLogin={() => {}} />);
    expect(screen.getByRole("button", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Try the demo" })).toBeNull();
  });

  it("Login offers the demo when the server allows it, without a password", async () => {
    vi.mocked(api.authOptions).mockResolvedValueOnce({ demo: true });
    const onLogin = vi.fn();
    render(<Login onLogin={onLogin} />);
    fireEvent.click(await screen.findByRole("button", { name: "Try the demo" }));
    await waitFor(() => expect(onLogin).toHaveBeenCalled());
    expect(setToken).toHaveBeenCalledWith("demo-token");
  });

  it("a demo visitor sees no upload or training controls", async () => {
    withDataset(<Datasets />, true);
    expect(screen.getByText(/The demo is view-only/)).toBeTruthy();
    expect(document.querySelector("input[type=file]")).toBeNull();
    withDataset(<Predictive />, true);
    expect(await screen.findByText(/Average daily error, simple baseline/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /train forecast/i })).toBeNull();
  });

  it("App shell shows the nav and the ready dataset", async () => {
    render(<App />);
    expect(await screen.findByText("Root Cause")).toBeTruthy();
    expect(await screen.findByRole("option", { name: "#2 Olist" })).toBeTruthy();
  });

  it("Dashboard shows KPI tiles and charts with their measure label", async () => {
    withDataset(<Dashboard />);
    expect((await screen.findAllByText("R$ 22.00"))[0]!.className).toBe("stat-value");
    expect((await screen.findAllByTestId("chart")).length).toBeGreaterThan(0);
    expect(screen.getByText(/Revenue by day · item revenue/)).toBeTruthy();
  });

  it("Datasets shows the list", async () => {
    withDataset(<Datasets />);
    expect(screen.getByText("Upload the Olist CSV files")).toBeTruthy();
    expect(await screen.findByText("Olist")).toBeTruthy();
  });

  it("Sales upload matches columns, shows the check and sends the confirmed mapping", async () => {
    const { api } = await import("../api/client");
    withDataset(<Datasets />);
    fireEvent.change(screen.getByLabelText("Sales file"), {
      target: { files: [new File(["x"], "shop.csv")] },
    });
    expect(((await screen.findByLabelText("Sale date")) as HTMLSelectElement).value).toBe("Bill Date");
    expect(screen.getByText("₹ 1,234.50")).toBeTruthy();
    expect(screen.getByText("Total rows")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Category"), { target: { value: "" } });
    await waitFor(() => expect((screen.getByText("Import") as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByText("Import"));
    await waitFor(() => expect(api.upload).toHaveBeenCalled());
    const form = vi.mocked(api.upload).mock.calls[0]![0];
    expect(form.get("profile")).toBe("sales_v1");
    expect(form.get("currency")).toBe("INR");
    expect(form.get("name")).toBe("shop");
  });

  it("Sales upload cannot import a file that fails the check", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.previewSales).mockResolvedValueOnce({
      ...f.salesPreview, check: { ...f.salesPreview.check!, blocking: "No row has a readable date." },
    });
    withDataset(<Datasets />);
    fireEvent.change(screen.getByLabelText("Sales file"), { target: { files: [new File(["x"], "a.csv")] } });
    expect(await screen.findByText("No row has a readable date.")).toBeTruthy();
    expect((screen.getByText("Import") as HTMLButtonElement).disabled).toBe(true);
  });

  it("AI Analyst shows the conversation list", async () => {
    withDataset(<Analyst />);
    expect(await screen.findByText("Why did revenue change?")).toBeTruthy();
  });

  it("an answer shows findings, evidence chips, caveats and the SQL panel", () => {
    render(<AnswerView result={f.askResponse} question="Why?" />);
    expect(screen.getByText("Revenue rose.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "E1: R$ 20.00" })).toBeTruthy();
    expect(screen.getByText("Refunds are not available.")).toBeTruthy();
    expect(screen.getByText("SQL and execution details (1 query)")).toBeTruthy();
    expect(screen.getByText(/Revenue bridge/)).toBeTruthy();
  });

  it("Root Cause offers the complete months", async () => {
    withDataset(<RootCause />);
    expect((await screen.findAllByRole("option", { name: "2018-07 ✓ complete" })).length).toBe(2);
    expect(screen.getAllByRole("option", { name: "2018-08 (partial)" }).length).toBe(2);
  });

  it("Predictive shows the error table and anomalies", async () => {
    withDataset(<Predictive />);
    expect(await screen.findByText("ridge (selected)")).toBeTruthy();
    expect(await screen.findByText("2018-07-02")).toBeTruthy();
  });

  it("Audit shows run history", async () => {
    withDataset(<Audit />);
    fireEvent.click(await screen.findByText("Why did revenue change?"));
    expect(await screen.findByRole("dialog", { name: "Run detail" })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Benchmark" }));
    expect(await screen.findByText(/No benchmark run yet/)).toBeTruthy();
  });

  it("missing data is marked as not available, never shown as zero", () => {
    const missing = { ...f.askResponse, route: "metric_lookup", queries: [],
      answer: { summary: "The refund rate is not available for 2018-08-01 to 2018-08-31.",
                findings: [{ text: "The refund rate is not available.", evidence_ids: ["E1"], kind: "context" }],
                caveats: ["Refund rate is not available: refunds data is unknown in this dataset (needs present)"] },
      evidence: [{ ...f.askResponse.evidence[0]!, label: "Refund rate", value: null, display: "not available",
                   status: "not_available" }] };
    render(<AnswerView result={missing} question="What is the refund rate?" />);
    expect(screen.getByText("The refund rate is not available for August 2018.")).toBeTruthy();
    expect(screen.getByText("Refund rate is not available because this dataset does not record refunds")).toBeTruthy();
    expect(screen.getByText("Not available").className).toBe("na");
  });

  it("a breakdown answer becomes one table with a row per segment", () => {
    const item = (id: string, state: string, measure: string, value: number, display: string) => ({
      ...f.askResponse.evidence[0]!, id, label: `state=${state}: ${measure}`, value, display, filters: { state } });
    render(<AnswerView result={{ ...f.askResponse, route: "adhoc", evidence: [
      item("E1", "SP", "orders", 20, "20"), item("E2", "SP", "order_share", 0.8, "80.0%"),
      item("E3", "RJ", "orders", 5, "5"), item("E4", "RJ", "order_share", 0.2, "20.0%")] }} />);
    const table = screen.getAllByRole("table")[0]!;
    expect(table.querySelectorAll("tbody tr").length).toBe(2);
    expect(table.querySelector("tbody tr")!.textContent).toBe("SP2080.0%");
  });

  it("the history hides benchmark questions until asked", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.evalRuns).mockResolvedValueOnce({ items: [{ eval_run_id: 1 }], total: 1 } as never);
    vi.mocked(api.evalRun).mockResolvedValueOnce({ results: [{ details: { run_id: "run-1" } }] } as never);
    withDataset(<Analyst />);
    const toggle = await screen.findByLabelText("Show benchmark questions");
    expect(screen.queryByText("Why did revenue change?")).toBeNull();
    fireEvent.click(toggle);
    expect(screen.getByText("Why did revenue change?")).toBeTruthy();
  });
});
