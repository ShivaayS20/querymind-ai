// A chart card. Plotly itself is downloaded the first time a chart is shown.
import { lazy, Suspense } from "react";
import type { PlotProps } from "./PlotlyPlot";

export interface ChartProps {
  title: string;
  subtitle: string; // the measure label and period, shown on every chart
  data: unknown[];
  layout?: Record<string, unknown>;
  height?: number;
}

function PlotUnavailable({ height }: PlotProps) {
  return (
    <p className="chart-wait error" role="alert" style={{ height }}>
      The chart could not be loaded. Reload the page to try again.
    </p>
  );
}

// A failed download shows a message in the card; it must not take the page down.
const StyledPlot = lazy(() => import("./PlotlyPlot").catch(() => ({ default: PlotUnavailable })));

export function Chart({ title, subtitle, data, layout = {}, height = 280 }: ChartProps) {
  return (
    <figure className="card chart">
      <figcaption>
        <strong>{title}</strong>
        <span className="muted">{subtitle}</span>
      </figcaption>
      <Suspense fallback={<p className="chart-wait muted" role="status" style={{ height }}>Loading chart…</p>}>
        <StyledPlot data={data} layout={layout} height={height} />
      </Suspense>
    </figure>
  );
}
