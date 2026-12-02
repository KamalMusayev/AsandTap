import { useState } from "react";
import { AlertCircle, CheckCircle2, Info, Sparkles, Table2 } from "lucide-react";
import type { AskResponse, ReportDocument } from "../lib/types";
import { calcToAnalytics } from "../lib/store";
import { DEPARTMENT_AZ, RELIABILITY_AZ, docTitle } from "../lib/citations";
import { useApp } from "../lib/store";
import { fmtNumber } from "../lib/format";
import { Badge, Card } from "./common";
import AnalyticsChart from "./AnalyticsChart";
import { AnswerBlocks, CalcCites, RespCtx } from "./Cites";

/** Adapter: a stored report becomes the same {citations, calculations, analytics} shape the inline-citation components already use. */
export function reportAsResponse(doc: ReportDocument): AskResponse {
  return { request_id: doc.report_id, question: doc.request, intent: "report", answer: null, answer_blocks: [], answer_format: "report_plan", incident_analysis: null, claims: [],
    citations: doc.citations, calculations: doc.calculations.map((c) => ({ ref_id: c.ref_id, calc_id: c.calc_id, kind: "sql_aggregation" as const, title: c.title, metric: c.metric })),
    metrics: [], charts: [], analytics: doc.calculations.map(calcToAnalytics), report_context: null, candidate_sources: [], clarification: null, warnings: [],
    execution_metadata: {}, dataset_notice: doc.dataset_notice, conversation_id: null, assistant_message_id: null, user_message_id: null, report_job: null, conversation_context: null };
}

function Table({ columns, rows }: { columns: string[]; rows: (string | number | null)[][] }) {
  return (
    <div className="max-h-72 overflow-auto rounded-lg border border-line">
      <table className="w-full text-left text-[13px]"><thead className="sticky top-0 bg-slate-50 text-xs text-muted"><tr>{columns.map((c) => <th key={c} className="px-3 py-2 font-medium">{c}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i} className="border-t border-line">{r.map((v, j) => <td key={j} className="px-3 py-1.5 tabular-nums">{v ?? "—"}</td>)}</tr>)}</tbody></table>
    </div>
  );
}

/** The web preview renders EXACTLY the stored ReportDocument that the PDF renderer consumed (one content, two renderings). */
export default function ReportDocView({ doc }: { doc: ReportDocument }) {
  const { openCitationObject } = useApp();
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const resp = reportAsResponse(doc);
  const chart = (ref: string) => doc.charts.find((c) => c.calc_ref === ref);
  const table = (ref: string) => doc.tables.find((t) => t.calc_ref === ref);
  const p = doc.scope.period;
  const ai = doc.generation.narrative_available;
  return (
    <RespCtx.Provider value={{ response: resp, messageId: `report:${doc.report_id}` }}>
      <Card className="overflow-hidden">
        <div className="border-b border-line px-6 py-5" data-testid="report-doc">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div><p className="text-xs font-medium uppercase tracking-wide text-teal-600">Hesabat</p><h2 className="text-xl font-semibold" data-testid="report-title">{doc.title}</h2><p className="mt-1 text-sm text-muted">{doc.subtitle}</p></div>
            <div className="flex flex-wrap gap-1.5">
              <Badge tone={ai ? "green" : "amber"}><Sparkles className="h-3 w-3" /> {ai ? `AI şərhi (${doc.generation.llm?.model ?? "model"})` : "AI şərhi mövcud deyil"}</Badge>
              {p.defaulted && <Badge tone="amber">defolt dövr</Badge>}
              <Badge tone="slate">Sintetik demo məlumat</Badge>
            </div>
          </div>
          {!ai && <p className="mt-3 flex gap-2 rounded-lg bg-amber-50 px-3 py-2 text-[13px] text-amber-900"><AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />Süni intellekt şərhi əlçatan olmadı: hesabat yalnız hesablanmış göstəricilərdən, qrafiklərdən və cədvəllərdən ibarətdir.</p>}
          <p className="mt-3 flex gap-2 rounded-lg bg-slate-50 px-3 py-2 text-[13px] text-muted"><Info className="mt-0.5 h-4 w-4 shrink-0" />{doc.scope.coverage}</p>
        </div>
        <div className="space-y-7 p-6">
          <section><h3 className="mb-2 text-base font-semibold">İcraçı xülasə</h3>
            {doc.executive_summary.length ? <AnswerBlocks blocks={doc.executive_summary} /> : <p className="text-sm text-muted">Xülasə mətni yaradılmayıb.</p>}</section>
          {doc.kpis.length > 0 && (
            <section><h3 className="mb-2 text-base font-semibold">Əsas göstəricilər</h3>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3" data-testid="report-kpis">
                {doc.kpis.map((k, i) => (
                  <div key={i} className="rounded-lg border border-line bg-slate-50/60 p-3">
                    <p className="text-xl font-semibold tabular-nums" data-kpi={`${k.group ?? ""}:${k.label}`}>{fmtNumber(k.value, k.unit)}</p>
                    <p className="text-[12px] text-muted">{k.group ? `${k.group} · ` : ""}{k.label} <CalcCites refs={[k.calc_ref]} /></p>
                  </div>))}
              </div></section>
          )}
          {doc.sections.map((s) => (
            <section key={s.section_id} data-section={s.section_id}>
              <h3 className="mb-2 flex items-center gap-2 text-base font-semibold">{s.title}{s.kind === "recommendations" && <Badge tone="amber">fakt deyil</Badge>}</h3>
              {s.blocks.length > 0 && <AnswerBlocks blocks={s.blocks} />}
              {s.chart_refs.map((r) => { const c = chart(r); return c && (
                <div key={r} className="mt-4 rounded-lg border border-line p-3"><p className="mb-1 text-sm font-medium">{c.chart.title} <CalcCites refs={[r]} /></p><AnalyticsChart chart={c.chart} height={240} />
                  <p className="mt-1 text-[11px] text-muted">{c.caption}</p></div>); })}
              {s.table_refs.map((r) => { const t = table(r); return t && (
                <div key={r} className="mt-3">
                  <button onClick={() => setOpen((o) => ({ ...o, [r]: !o[r] }))} className="inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-[13px] hover:bg-slate-50"><Table2 className="h-3.5 w-3.5" />{open[r] ? "Cədvəli gizlət" : `Cədvəl: ${t.title}`}</button>
                  {open[r] && <div className="mt-2"><Table columns={t.columns} rows={t.rows} />{t.note && <p className="mt-1 text-[11px] text-muted">{t.note}</p>}</div>}
                </div>); })}
            </section>
          ))}
          <section><h3 className="mb-2 text-base font-semibold">Məhdudiyyətlər və fərziyyələr</h3>
            <ul className="list-disc space-y-1 pl-5 text-sm text-muted" data-testid="report-limitations">{doc.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul></section>
          <section><h3 className="mb-2 text-base font-semibold">İstinadlar</h3>
            {doc.citations.length === 0 ? <p className="text-sm text-muted">Sənəd sübutuna istinad edilməyib.</p> : (
              <div className="overflow-x-auto rounded-lg border border-line" data-testid="report-citations"><table className="w-full min-w-[560px] text-left text-[13px]">
                <thead className="bg-slate-50 text-xs text-muted"><tr><th className="px-3 py-2">#</th><th>Mənbə</th><th>Şöbə</th><th>Səh.</th><th>Qeyd</th></tr></thead>
                <tbody>{doc.citations.map((c) => (
                  <tr key={c.evidence_id} onClick={() => openCitationObject(`report:${doc.report_id}`, c)} className="cursor-pointer border-t border-line hover:bg-teal-50/50">
                    <td className="px-3 py-2"><span className="rounded border border-teal/50 bg-teal-50 px-1 text-[11px] font-semibold text-teal-600">{c.citation_id}</span></td>
                    <td className="py-2 pr-2"><p className="font-medium">{docTitle(c.source_file)}</p><p className="text-[11px] text-muted">{c.source_file}</p>
                      {c.reliability && <Badge tone={c.reliability === "confirmed_technical_record" ? "green" : "slate"}>{RELIABILITY_AZ[c.reliability] ?? c.reliability}</Badge>}</td>
                    <td className="pr-2">{DEPARTMENT_AZ[c.department] ?? c.department}</td><td className="pr-2 tabular-nums">{c.page_number}</td><td className="pr-3 font-mono text-xs">{c.record_id ?? "—"}</td></tr>))}</tbody></table></div>)}
            <h4 className="mb-1 mt-4 text-sm font-semibold">Hesablamalar</h4>
            <ul className="space-y-1 text-sm">{doc.calculations.map((c) => (
              <li key={c.ref_id} className="flex items-center gap-2"><CalcCites refs={[c.ref_id]} /><span>{c.title}</span><span className="text-xs text-muted">· {c.source.tables.join(", ")} · {c.period.date_from} – {c.period.date_to}</span></li>))}</ul>
          </section>
          <p className="flex items-center gap-1.5 text-xs text-muted"><CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />Bütün istinadlar server tərəfində doğrulanıb və yalnız sizin rolunuza açıq mənbələrə aiddir.</p>
        </div>
      </Card>
    </RespCtx.Provider>
  );
}
