// react-plotly.js bound to the prebuilt minified Plotly bundle, with one house style.
import Plotly from "plotly.js-dist-min";
import createPlotlyComponent from "react-plotly.js/factory";

const PlotlyPlot = createPlotlyComponent(Plotly);

export interface ChartProps {
  title: string;
  subtitle: string; // the measure label and period, shown on every chart
  data: unknown[];
  layout?: Record<string, unknown>;
  height?: number;
}

const AXIS = { gridcolor: "#e9ecf1", linecolor: "#cbd2dc", zerolinecolor: "#cbd2dc", automargin: true };

export function Chart({ title, subtitle, data, layout = {}, height = 280 }: ChartProps) {
  const { xaxis, yaxis, ...rest } = layout as { xaxis?: object; yaxis?: object };
  return (
    <figure className="card chart">
      <figcaption>
        <strong>{title}</strong>
        <span className="muted">{subtitle}</span>
      </figcaption>
      <PlotlyPlot
        data={data}
        layout={{
          autosize: true,
          height,
          margin: { l: 56, r: 20, t: 16, b: 40 },
          paper_bgcolor: "rgba(0,0,0,0)",
          plot_bgcolor: "rgba(0,0,0,0)",
          font: { family: "Segoe UI, system-ui, sans-serif", size: 12, color: "#465065" },
          colorway: ["#2f6db5"],
          hovermode: "x unified",
          legend: { orientation: "h", y: -0.18 },
          ...rest,
          xaxis: { ...AXIS, showgrid: false, ...xaxis },
          yaxis: { ...AXIS, ...yaxis },
        }}
        config={{ displaylogo: false, responsive: true, modeBarButtonsToRemove: ["select2d", "lasso2d"] }}
        style={{ width: "100%" }}
        useResizeHandler
      />
    </figure>
  );
}
