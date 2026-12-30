import { useState } from "react";
import { api } from "../api/client";
import { useApp } from "../components/AppContext";
import { Chart } from "../components/Plot";
import { ErrorBox, Loading, NeedsDataset } from "../components/Status";
import { currencySymbol, money, rangeText } from "../components/format";
import { Card, Empty, PageHeader, Stat, Stats } from "../components/ui";
import { errorText, useAsync } from "../components/useAsync";

export function Predictive() {
  const { datasetId, readOnly } = useApp();
  const forecast = useAsync(() => (datasetId ? api.forecast(datasetId) : null), [datasetId]);
  const anomalies = useAsync(() => (datasetId ? api.anomalies(datasetId) : null), [datasetId]);
  const [training, setTraining] = useState(false);
  const [trainError, setTrainError] = useState<string | null>(null);

  async function train() {
    if (!datasetId) return;
    setTraining(true);
    setTrainError(null);
    try {
      await api.trainForecast(datasetId);
      forecast.reload();
    } catch (err) {
      setTrainError(errorText(err));
    } finally {
      setTraining(false);
    }
  }

  if (!datasetId) return <NeedsDataset />;
  const f = forecast.data;
  const notTrained = forecast.error?.endsWith("(404)");
  const measure = f?.measure_used ?? "revenue";
  const testPeriod = f ? rangeText(f.test_start, f.test_end) : "";
  const lastDay = f?.future[f.future.length - 1]?.date;
  return (
    <section className="stack">
      <PageHeader title="Predictive" description="Daily revenue forecast and unusual revenue days.">
        {!readOnly && (
          <button type="button" className={f ? "secondary" : ""} onClick={() => void train()} disabled={training}>
            {training ? "Training…" : f ? "Retrain forecast" : "Train forecast"}
          </button>
        )}
      </PageHeader>
      <ErrorBox message={trainError} />
      {forecast.loading && <Loading />}
      {notTrained && <Empty title="No forecast yet">No forecast has been trained for this dataset.</Empty>}
      {!notTrained && <ErrorBox message={forecast.error} />}
      {f && (
        <>
          <Stats>
            <Stat label={`Average daily error, ${f.model_name} model (MAE)`} value={money(f.mae)} note={testPeriod} />
            <Stat label="Average daily error, simple baseline (MAE)" value={money(f.baseline_mae)}
                  note="Same weekday, 4 weeks earlier" />
            <Stat label="Result on unseen data" value={f.beats_baseline ? "Better than baseline" : "Not better than baseline"}
                  note={f.beats_baseline ? "The model beats the baseline on MAE." : "The model does not beat the baseline on MAE."} />
            <Stat label="Forecast period" value={`${f.horizon_days} days`}
                  note={f.future[0] && lastDay ? rangeText(f.future[0].date, lastDay) : undefined} />
          </Stats>
          <Chart
            title="Daily revenue: test period, then the forecast"
            subtitle={`${measure} · the shaded days are a forecast, not observed data`}
            height={340}
            data={[
              { type: "scatter", mode: "lines", name: "Baseline (same weekday, 4 weeks earlier)",
                x: f.test.map((p) => p.date), y: f.test.map((p) => p.baseline),
                line: { color: "#aab3c0", width: 1.5, dash: "dot" } },
              { type: "scatter", mode: "lines", name: "Actual", x: f.test.map((p) => p.date),
                y: f.test.map((p) => p.actual), line: { color: "#172033", width: 2 } },
              { type: "scatter", mode: "lines", name: `Predicted (${f.model_name})`,
                x: f.test.map((p) => p.date), y: f.test.map((p) => p.predicted), line: { color: "#2f6db5", width: 2 } },
              { type: "scatter", mode: "lines", name: "Forecast", x: f.future.map((p) => p.date),
                y: f.future.map((p) => p.forecast), line: { color: "#c97c1d", width: 2, dash: "dash" } },
            ]}
            layout={{
              yaxis: { tickprefix: `${currencySymbol()} `, tickformat: "~s", hoverformat: ",.2f" },
              shapes: f.future.length ? [{
                type: "rect", xref: "x", yref: "paper", x0: f.future[0]!.date,
                x1: lastDay, y0: 0, y1: 1,
                fillcolor: "#667085", opacity: 0.08, line: { width: 0 },
              }] : [],
            }}
          />
          <div className="grid-2">
            <Card title="Error on the test period" note={testPeriod}>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Model</th><th className="num">MAE</th><th className="num">RMSE</th></tr></thead>
                  <tbody>
                    <tr><td>{f.model_name} (selected)</td><td className="num">{money(f.mae)}</td>
                        <td className="num">{money(f.rmse)}</td></tr>
                    <tr><td>Seasonal naive baseline</td><td className="num">{money(f.baseline_mae)}</td>
                        <td className="num">{money(f.baseline_rmse)}</td></tr>
                  </tbody>
                </table>
              </div>
              <p className="table-foot">Trained on {rangeText(f.train_start, f.train_end)}.</p>
            </Card>
            <Card title="Models compared" note={`validation, ${rangeText(f.validation_start, f.validation_end)}`}>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Model</th><th className="num">MAE</th><th className="num">RMSE</th></tr></thead>
                  <tbody>
                    {f.candidates.map((c) => (
                      <tr key={c.model}><td>{c.model}</td><td className="num">{money(c.validation_mae)}</td>
                          <td className="num">{money(c.validation_rmse)}</td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="table-foot">The model with the lowest validation error is used.</p>
            </Card>
          </div>
        </>
      )}
      <ErrorBox message={anomalies.error} />
      {anomalies.data && (
        <Card title="Unusual revenue days"
              note={`${anomalies.data.measure_used ?? "revenue"} · ${rangeText(anomalies.data.start, anomalies.data.end)}`}>
          {anomalies.data.anomalies.length === 0 ? <p className="muted">No anomalies flagged.</p> : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Date</th><th className="num">Revenue</th><th className="num">Typical day (median)</th>
                      <th className="num">Robust z-score</th><th>Direction</th></tr>
                </thead>
                <tbody>
                  {anomalies.data.anomalies.map((a) => (
                    <tr key={a.date}>
                      <td>{a.date}</td><td className="num">{money(a.value)}</td>
                      <td className="num">{money(a.median)}</td>
                      <td className="num">{a.z === null ? "n/a (MAD 0)" : a.z.toFixed(2)}</td>
                      <td>{a.direction === "spike" ? "▲ Spike" : "▼ Drop"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="table-foot">
            A day is flagged when its robust z-score against the previous {anomalies.data.window_days} days passes{" "}
            {anomalies.data.threshold}.
          </p>
        </Card>
      )}
    </section>
  );
}
