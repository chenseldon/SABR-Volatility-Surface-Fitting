import { useEffect, useMemo, useRef, useState } from "react";
import type { SmilePoint, SurfacePoint } from "./types";

type PlotlyApi = {
  newPlot: (element: HTMLElement, data: unknown[], layout: object, config: object) => Promise<void>;
  react: (element: HTMLElement, data: unknown[], layout: object, config: object) => Promise<void>;
  purge: (element: HTMLElement) => void;
  Plots?: { resize: (element: HTMLElement) => void };
};

declare global {
  interface Window {
    Plotly?: PlotlyApi;
  }
}

let plotlyPromise: Promise<PlotlyApi> | null = null;

function loadPlotly(): Promise<PlotlyApi> {
  if (window.Plotly) return Promise.resolve(window.Plotly);
  if (plotlyPromise) return plotlyPromise;
  plotlyPromise = new Promise((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>("script[data-curve-lab-plotly]");
    const script = existing ?? document.createElement("script");
    script.src = "/vendor/plotly.min.js";
    script.async = true;
    script.dataset.curveLabPlotly = "true";
    script.addEventListener("load", () => window.Plotly ? resolve(window.Plotly) : reject(new Error("Plotly did not initialize.")), { once: true });
    script.addEventListener("error", () => reject(new Error("Plotly failed to load.")), { once: true });
    if (!existing) document.head.appendChild(script);
  });
  return plotlyPromise;
}

const COLORS = ["#f59e0b", "#4f8cff", "#43c6b9", "#ba7cff", "#f2c94c"];

type SmileProps = { points: SmilePoint[]; selectedExpiry: string };

export function SmileChart({ points, selectedExpiry }: SmileProps) {
  const grouped = useMemo(() => {
    const map = new Map<string, SmilePoint[]>();
    points.forEach((point) => {
      const rows = map.get(point.expiry) ?? [];
      rows.push(point);
      map.set(point.expiry, rows);
    });
    return [...map.entries()];
  }, [points]);
  const moneynessValues = points.map((point) => point.moneyness);
  const volatilityValues = points.flatMap((point) => [point.market_iv, point.model_iv]);
  const xMin = Math.min(...moneynessValues, 0.7);
  const xMax = Math.max(...moneynessValues, 1.3);
  const yMin = Math.max(0, Math.min(...volatilityValues, 0.1) * 0.9);
  const yMax = Math.max(...volatilityValues, 0.25) * 1.1;
  const x = (value: number) => 44 + ((value - xMin) / Math.max(xMax - xMin, 1e-6)) * 606;
  const y = (value: number) => 252 - ((value - yMin) / Math.max(yMax - yMin, 1e-6)) * 218;
  const yTicks = Array.from({ length: 4 }, (_, index) => yMin + (index * (yMax - yMin)) / 3);
  const xTicks = Array.from({ length: 5 }, (_, index) => xMin + (index * (xMax - xMin)) / 4);

  return (
    <svg className="chart-svg" viewBox="0 0 680 280" role="img" aria-label="Volatility smiles">
      <g className="grid">
        {yTicks.map((value) => (
          <g key={value}>
            <line x1="44" x2="650" y1={y(value)} y2={y(value)} />
            <text x="6" y={y(value) + 4}>{Math.round(value * 100)}%</text>
          </g>
        ))}
        {xTicks.map((value) => (
          <g key={value}>
            <line x1={x(value)} x2={x(value)} y1="28" y2="252" />
            <text x={x(value) - 10} y="272">{value.toFixed(2)}</text>
          </g>
        ))}
      </g>
      <line className="atm-line" x1={x(1)} x2={x(1)} y1="28" y2="252" />
      {grouped.map(([expiry, rows], index) => {
        const ordered = [...rows].sort((a, b) => a.moneyness - b.moneyness);
        const path = ordered.map((row, i) => `${i ? "L" : "M"}${x(row.moneyness)},${y(row.model_iv)}`).join(" ");
        const active = expiry === selectedExpiry;
        return (
          <g key={expiry} opacity={active ? 1 : 0.72}>
            <path d={path} fill="none" stroke={COLORS[index % COLORS.length]} strokeWidth={active ? 2.6 : 1.6} />
            {ordered.map((row) => (
              <circle key={`${expiry}-${row.strike}`} cx={x(row.moneyness)} cy={y(row.market_iv)} r={active ? 3.2 : 2.1} fill={COLORS[index % COLORS.length]} />
            ))}
          </g>
        );
      })}
    </svg>
  );
}

export function SurfaceChart({ points, resetKey }: { points: SurfacePoint[]; resetKey: string }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const cameraRef = useRef<object | null>(null);
  const [fallback, setFallback] = useState(false);
  const [pinned, setPinned] = useState<SurfacePoint | null>(null);
  const groups = useMemo(() => {
    const map = new Map<string, SurfacePoint[]>();
    points.forEach((point) => {
      const rows = map.get(point.expiry) ?? [];
      rows.push(point);
      map.set(point.expiry, rows);
    });
    return [...map.values()]
      .map((rows) => rows.sort((a, b) => a.moneyness - b.moneyness))
      .sort((a, b) => a[0].maturity - b[0].maturity);
  }, [points]);

  useEffect(() => {
    cameraRef.current = null;
    setPinned(null);
  }, [resetKey]);

  useEffect(() => {
    const element = containerRef.current;
    if (!element || groups.length === 0 || fallback) return;
    let disposed = false;
    const pointByCoordinate = new Map(
      points.map((point) => [`${point.moneyness}|${point.maturity}|${point.iv}`, point]),
    );
    void loadPlotly().then(async (Plotly) => {
      if (disposed) return;
      const styles = getComputedStyle(element);
      const text = styles.getPropertyValue("--text").trim() || "#d7e3e9";
      const grid = styles.getPropertyValue("--line").trim() || "#1b303b";
      const panel = styles.getPropertyValue("--panel").trim() || "#08151c";
      const x = groups[0].map((point) => point.moneyness);
      const y = groups.map((row) => row[0].maturity);
      const z = groups.map((row) => row.map((point) => point.iv));
      const customdata = groups.map((row) =>
        row.map((point) => [point.expiry, point.strike, Math.round(point.maturity * 365)]),
      );
      const traces: unknown[] = [{
        type: "surface",
        x, y, z, customdata,
        colorscale: [[0, "#164e9a"], [.48, "#1ca68e"], [.72, "#e0a81d"], [1, "#dc4b32"]],
        colorbar: { title: "IV", tickformat: ".1%", thickness: 10, len: .7 },
        contours: {
          x: { show: true, project: { x: true }, color: grid },
          y: { show: true, project: { y: true }, color: grid },
          z: { show: true, project: { z: true }, color: grid },
        },
        hovertemplate: "K/F %{x:.4f}<br>Strike %{customdata[1]:.3f}<br>Expiry %{customdata[0]} (%{customdata[2]}D)<br>IV %{z:.2%}<extra></extra>",
      }];
      if (pinned) {
        const mRange = [x[0], x[x.length - 1]];
        const tRange = [y[0], y[y.length - 1]];
        const zFloor = Math.min(...z.flat());
        const line = (xs: number[], ys: number[], zs: number[]) => ({
          type: "scatter3d", mode: "lines", x: xs, y: ys, z: zs,
          line: { color: "#f5fbff", width: 5 }, hoverinfo: "skip", showlegend: false,
        });
        traces.push(
          line(mRange, [pinned.maturity, pinned.maturity], [pinned.iv, pinned.iv]),
          line([pinned.moneyness, pinned.moneyness], tRange, [pinned.iv, pinned.iv]),
          line([pinned.moneyness, pinned.moneyness], [pinned.maturity, pinned.maturity], [zFloor, pinned.iv]),
          {
            type: "scatter3d", mode: "markers", x: [pinned.moneyness],
            y: [pinned.maturity], z: [pinned.iv], showlegend: false,
            marker: { color: "#ffffff", size: 5, line: { color: "#f59e0b", width: 2 } },
            hoverinfo: "skip",
          },
        );
      }
      const layout = {
        autosize: true,
        paper_bgcolor: "rgba(0,0,0,0)",
        plot_bgcolor: panel,
        margin: { l: 0, r: 0, t: 0, b: 0 },
        uirevision: resetKey,
        scene: {
          bgcolor: "rgba(0,0,0,0)",
          camera: cameraRef.current ?? { eye: { x: 1.55, y: 1.55, z: .85 } },
          xaxis: { title: "Moneyness (K/F)", color: text, gridcolor: grid, showspikes: true },
          yaxis: { title: "Maturity (years)", color: text, gridcolor: grid, showspikes: true },
          zaxis: { title: "IV", tickformat: ".1%", color: text, gridcolor: grid, showspikes: true },
          hovermode: "closest",
          dragmode: "orbit",
        },
        font: { color: text, size: 10 },
      };
      await Plotly.react(element, traces, layout, {
        responsive: true,
        scrollZoom: true,
        displaylogo: false,
        modeBarButtonsToRemove: ["lasso2d", "select2d"],
        toImageButtonOptions: { format: "png", filename: `curve-lab-surface-${resetKey}` },
      });
      const plotElement = element as unknown as HTMLElement & {
        on: (name: string, handler: (event: unknown) => void) => void;
        removeAllListeners?: (name: string) => void;
      };
      plotElement.removeAllListeners?.("plotly_click");
      plotElement.removeAllListeners?.("plotly_relayout");
      plotElement.on("plotly_click", (event) => {
        const selected = (event as { points?: Array<{ x: number; y: number; z: number }> }).points?.[0];
        if (!selected) return;
        const point = pointByCoordinate.get(`${selected.x}|${selected.y}|${selected.z}`);
        setPinned((current) => current && point &&
          current.moneyness === point.moneyness && current.maturity === point.maturity
          ? null : point ?? null);
      });
      plotElement.on("plotly_relayout", (event) => {
        const camera = (event as Record<string, unknown>)["scene.camera"];
        if (camera && typeof camera === "object") cameraRef.current = camera as object;
      });
    }).catch(() => setFallback(true));
    return () => {
      disposed = true;
      window.Plotly?.purge(element);
    };
  }, [fallback, groups, pinned, points, resetKey]);

  useEffect(() => {
    const element = containerRef.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      window.Plotly?.Plots?.resize(element);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const clear = (event: KeyboardEvent) => {
      if (event.key === "Escape") setPinned(null);
    };
    window.addEventListener("keydown", clear);
    return () => window.removeEventListener("keydown", clear);
  }, []);

  if (fallback) {
    return (
      <div className="surface-fallback">
        <strong>Interactive WebGL is unavailable.</strong>
        <table><thead><tr><th>Expiry</th><th>K/F</th><th>Strike</th><th>IV</th></tr></thead>
          <tbody>{points.slice(0, 40).map((point) => <tr key={`${point.expiry}-${point.moneyness}`}>
            <td>{point.expiry}</td><td>{point.moneyness.toFixed(3)}</td>
            <td>{point.strike.toFixed(3)}</td><td>{(point.iv * 100).toFixed(2)}%</td>
          </tr>)}</tbody>
        </table>
      </div>
    );
  }

  return <div className="surface-interactive" ref={containerRef} role="img" aria-label="Interactive SABR implied volatility surface" />;
}

export function ResidualChart({ points }: { points: Array<SmilePoint & { residual: number }> }) {
  const xValues = points.map((point) => point.moneyness);
  const residuals = points.map((point) => point.residual);
  const xMin = Math.min(...xValues, 0.7);
  const xMax = Math.max(...xValues, 1.3);
  const maxAbs = Math.max(...residuals.map(Math.abs), 0.005) * 1.15;
  const x = (value: number) => 28 + ((value - xMin) / Math.max(xMax - xMin, 1e-6)) * 260;
  const y = (value: number) => 70 - (value / maxAbs) * 58;
  return (
    <svg className="residual-svg" viewBox="0 0 310 140" role="img" aria-label="Calibration residuals">
      <line className="zero-line" x1="28" x2="288" y1="70" y2="70" />
      {points.map((point, index) => (
        <circle key={index} cx={x(point.moneyness)} cy={y(point.residual)} r="2" fill={COLORS[index % COLORS.length]} opacity=".85" />
      ))}
      <text x="4" y="16">+{(maxAbs * 100).toFixed(2)}</text><text x="10" y="74">0</text><text x="4" y="136">-{(maxAbs * 100).toFixed(2)}</text>
    </svg>
  );
}
