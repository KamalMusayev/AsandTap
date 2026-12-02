import { useState } from "react";
import { BarChart3, Calendar, Database, Filter, Info, Table2 } from "lucide-react";
import type { AnalyticsResult, MetricValue } from "../lib/types";
import { fmtDate, fmtNumber } from "../lib/format";
import { useApp } from "../lib/store";
import { Badge, Card } from "./common";
import AnalyticsChart from "./AnalyticsChart";
import { RespCtx } from "./Cites";
import { useContext } from "react";

export function groupMetrics(ms: MetricValue[]): { group: string | null; items: MetricValue[] }[] {
  const out: { group: string | null; items: MetricValue[] }[] = [];
  for (const m of ms) {
    let g = out.find((x) => x.group === m.group);
    if (!g) { g = { group: m.group, items: [] }; out.push(g); }
    g.items.push(m);
  }
  return out;
}

export function periodText(a: AnalyticsResult) {
  const p = a.period;
  return p.date_from === p.date_to ? fmtDate(p.date_from) : `${fmtDate(p.date_from)} – ${fmtDate(p.date_to)}`;
}

export function AnalyticsCard({ a, refId }: { a: AnalyticsResult; refId?: string }) {
  const ctx = useContext(RespCtx);
  const { openCalc } = useApp();
  const [table, setTable] = useState(false);
  const groups = groupMetrics(a.metrics).slice(0, 6);
  const lines = (a.filters.lines as string[] | undefined) ?? [];
  return (
    <Card className="overflow-hidden" >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-line px-4 py-3" data-testid="analytics-card" data-calc-id={a.calc_id}>
        <div><p className="flex items-center gap-1.5 text-xs font-medium uppercase tracking-wide text-teal-600"><BarChart3 className="h-3.5 w-3.5" /> Statistik analiz</p>
          <h4 className="text-base font-semibold">{a.title}</h4></div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge tone="slate"><Calendar className="h-3 w-3" /> {periodText(a)}</Badge>
          <Badge tone="slate"><Filter className="h-3 w-3" /> {lines.length ? lines.join(", ") : "bütün xətlər"}</Badge>
          <Badge tone="navy"><Database className="h-3 w-3" /> SQL hesablama</Badge>
        </div>
      </div>
      <div className="space-y-4 p-4">
        {a.period.defaulted && <p className="flex items-start gap-2 rounded-lg bg-amber-50 px-3 py-2 text-[13px] text-amber-900"><Info className="mt-0.5 h-4 w-4 shrink-0" />Dövr göstərilmədiyi üçün bütün mövcud məlumat dövrü götürülüb ({periodText(a)}).</p>}
        {a.no_data && <p className="rounded-lg bg-slate-50 px-3 py-2 text-sm text-muted">Seçilmiş dövr və filtrlər üçün məlumat tapılmadı.</p>}
        {!a.no_data && groups.length > 0 && (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3" data-testid="kpis">
            {groups.map((g) => (
              <div key={g.group ?? "all"} className="rounded-lg border border-line bg-slate-50/60 p-3">
                {g.group && <p className="text-sm font-semibold">{g.group}</p>}
                <dl className="mt-1 space-y-0.5 text-[13px]">
                  {g.items.slice(0, 4).map((m) => (
                    <div key={m.key + m.label} className="flex justify-between gap-2"><dt className="text-muted">{m.label}</dt><dd className="font-medium tabular-nums" data-metric={`${g.group ?? ""}:${m.key}`}>{fmtNumber(m.value, m.unit)}</dd></div>
                  ))}
                </dl>
              </div>
            ))}
          </div>
        )}
        {a.chart && !a.no_data && <div><p className="mb-1 text-sm font-medium">{a.chart.title}{a.chart.unit ? <span className="text-muted"> ({a.chart.unit})</span> : null}</p><AnalyticsChart chart={a.chart} /></div>}
        {a.caveats.length > 0 && <ul className="space-y-1 text-[13px] text-muted">{a.caveats.map((c, i) => <li key={i} className="flex gap-2"><Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />{c}</li>)}</ul>}
        <div className="flex flex-wrap items-center gap-2">
          <button onClick={() => setTable((v) => !v)} className="inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-[13px] hover:bg-slate-50"><Table2 className="h-3.5 w-3.5" />{table ? "Cədvəli gizlət" : "Əsas məlumat cədvəli"}</button>
          {ctx && refId && <button onClick={() => openCalc(ctx.messageId, ctx.response, refId)} data-testid="open-methodology" className="inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-[13px] hover:bg-slate-50"><Database className="h-3.5 w-3.5" />Hesablama metodologiyası ({refId})</button>}
        </div>
        {table && (
          <div className="max-h-72 overflow-auto rounded-lg border border-line" data-testid="data-table">
            <table className="w-full text-left text-[13px]"><thead className="sticky top-0 bg-slate-50 text-xs text-muted"><tr>{a.table.columns.map((c) => <th key={c} className="px-3 py-2 font-medium">{c}</th>)}</tr></thead>
              <tbody>{a.table.rows.map((r, i) => <tr key={i} className="border-t border-line">{r.map((v, j) => <td key={j} className="px-3 py-1.5 tabular-nums">{v ?? "—"}</td>)}</tr>)}</tbody></table>
          </div>
        )}
      </div>
    </Card>
  );
}

/** Default chat view: ONE chart drawn from the real SQL result, with a quiet link to the methodology. No KPI grid, no table, no card. */
export function pickChart(list: AnalyticsResult[]): AnalyticsResult | null {
  return list.find((a) => a.chart && !a.no_data && a.chart.series.some((s) => s.data.length > 0)) ?? null;
}
export function ChartBlock({ a, refId }: { a: AnalyticsResult; refId?: string }) {
  const ctx = useContext(RespCtx);
  const { openCalc } = useApp();
  if (!a.chart) return null;
  return (
    <figure data-testid="analytics-card" data-calc-id={a.calc_id} className="rounded-xl border border-line/70 p-3">
      <figcaption className="mb-1 flex items-baseline justify-between gap-3 text-[13px]">
        <span className="font-medium text-ink">{a.chart.title}{a.chart.unit ? <span className="font-normal text-muted"> ({a.chart.unit})</span> : null}</span>
        <span className="shrink-0 text-xs text-muted">{periodText(a)}</span>
      </figcaption>
      <AnalyticsChart chart={a.chart} height={220} />
      {ctx && refId && <button onClick={() => openCalc(ctx.messageId, ctx.response, refId)} data-testid="open-methodology" className="mt-1 text-xs text-muted underline-offset-2 hover:text-teal-600 hover:underline">Hesablama metodologiyası [{refId}]</button>}
    </figure>
  );
}
