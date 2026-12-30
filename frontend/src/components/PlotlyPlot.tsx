// The Plotly part of a chart. Loaded on demand (see Plot.tsx): it is most of the download.
import Plotly from "plotly.js-dist-min";
import createPlotlyComponent from "react-plotly.js/factory";

const PlotlyPlot = createPlotlyComponent(Plotly);

export interface PlotProps {
  data: unknown[];
  layout: Record<string, unknown>;
  height: number;
}

const AXIS = { gridcolor: "#e9ecf1", linecolor: "#cbd2dc", zerolinecolor: "#cbd2dc", automargin: true };

export default function StyledPlot({ data, layout, height }: PlotProps) {
  const { xaxis, yaxis, ...rest } = layout as { xaxis?: object; yaxis?: object };
  return (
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
  );
}
