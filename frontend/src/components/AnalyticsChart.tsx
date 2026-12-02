import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { ChartSpec } from "../lib/types";
import { fmtNumber } from "../lib/format";

const COLORS = ["#0D9488", "#244B68", "#D97706", "#7C8DA0", "#8B5CF6", "#DB2777"];

/** Pure transformation of the backend series into Recharts rows. NO values are computed or invented here. */
export function toRows(chart: ChartSpec): Record<string, string | number | null>[] {
  const xs: string[] = [];
  for (const s of chart.series) for (const p of s.data) { const k = String(p.x); if (!xs.includes(k)) xs.push(k); }
  return xs.map((x) => {
    const row: Record<string, string | number | null> = { x };
    for (const s of chart.series) row[s.name] = s.data.find((p) => String(p.x) === x)?.y ?? null;
    return row;
  });
}

const isIso = (v: string) => /^\d{4}-\d{2}-\d{2}$/.test(v);
const tick = (v: string) => (isIso(v) ? v.slice(8, 10) + "." + v.slice(5, 7) : v);

export default function AnalyticsChart({ chart, height = 280 }: { chart: ChartSpec; height?: number }) {
  const rows = toRows(chart);
  const maxV = Math.max(0, ...chart.series.flatMap((x) => x.data.map((p) => p.y ?? 0)));
  const yWidth = maxV >= 1_000_000 ? 92 : maxV >= 10_000 ? 76 : 56;   // keep the axis title clear of wide tick labels
  const fmt = (v: unknown) => (typeof v === "number" ? fmtNumber(v, chart.unit) : String(v ?? "—"));
  const common = { data: rows, margin: { top: 4, right: 12, left: 4, bottom: 22 } };
  const axes = (
    <>
      <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
      <XAxis dataKey="x" tickFormatter={tick} tick={{ fontSize: 12, fill: "#64748B" }} interval="preserveStartEnd" minTickGap={16}
        label={{ value: chart.x_label, position: "insideBottom", offset: -10, fontSize: 12, fill: "#64748B" }} />
      <YAxis tick={{ fontSize: 12, fill: "#64748B" }} width={yWidth}
        label={{ value: chart.y_label, angle: -90, position: "insideLeft", fontSize: 12, fill: "#64748B", style: { textAnchor: "middle" } }} />
      <Tooltip formatter={(v) => fmt(v)} labelFormatter={(l) => (isIso(String(l)) ? String(l).split("-").reverse().join(".") : String(l))} />
      <Legend verticalAlign="top" height={30} wrapperStyle={{ fontSize: 12 }} />
    </>
  );
  return (
    <div style={{ height }} data-testid="chart" data-chart-id={chart.chart_id} data-chart-type={chart.type} role="img" aria-label={`${chart.title}: ${chart.y_label}`}>
      <ResponsiveContainer width="100%" height="100%" minWidth={200}>
        {chart.type === "bar" ? (
          <BarChart {...common}>{axes}
            {chart.series.map((s, i) => <Bar key={s.name} dataKey={s.name} fill={COLORS[i % COLORS.length]} stackId={chart.stacked ? "a" : undefined} radius={chart.stacked ? 0 : [3, 3, 0, 0]} maxBarSize={72} isAnimationActive={false}
              label={chart.stacked ? undefined : { position: "top", fontSize: 11, fill: "#475569" }} />)}
          </BarChart>
        ) : (
          <LineChart {...common}>{axes}
            {chart.series.map((s, i) => <Line key={s.name} type="monotone" dataKey={s.name} stroke={COLORS[i % COLORS.length]} strokeWidth={2} dot={chart.series[0].data.length <= 31 ? { r: 2 } : false} isAnimationActive={false} connectNulls />)}
          </LineChart>
        )}
      </ResponsiveContainer>
    </div>
  );
}
