import { Fragment, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Check, Copy, RotateCcw } from "lucide-react";
import type { Message } from "../lib/types";
import { friendlyWarnings } from "../lib/format";
import { useApp } from "../lib/store";
import { AnswerBlocks, CalcCites, RespCtx } from "./Cites";
import IncidentCard from "./Incident";
import { ChartBlock, pickChart } from "./Analytics";
import SourcesList from "./Sources";
import ReportJobCard from "./ReportJob";
import { Logo, WarningList } from "./common";

const SAFE_MD = { disallowedElements: ["img", "script", "iframe", "style"], unwrapDisallowed: true, skipHtml: true } as const;

/** Plain `answer` fallback (e.g. report plan / deterministic narration): safe markdown + clickable [H1] markers. */
function AnswerText({ text }: { text: string }) {
  const parts = text.split(/(\[H\d+\])/g);
  return (
    <div className="prose-az space-y-2 text-[16px] leading-relaxed">
      {parts.map((p, i) => {
        const m = /^\[(H\d+)\]$/.exec(p);
        return m ? <CalcCites key={i} refs={[m[1]]} /> : <ReactMarkdown key={i} remarkPlugins={[remarkGfm]} {...SAFE_MD} components={{ p: ({ children }) => <>{children}</>, a: ({ children }) => <>{children}</> }}>{p}</ReactMarkdown>;
      })}
    </div>
  );
}

export function UserMessage({ m }: { m: Message }) {
  return (
    <div className="flex justify-end" data-testid="user-message"><div className="max-w-[85%] whitespace-pre-wrap rounded-2xl bg-slate-100 px-4 py-2.5 text-[15px] text-ink">{m.text}</div></div>
  );
}

/** AI turn: small logo + short answer with inline [n] citations, at most one chart, compact PDF source list. Nothing else by default. */
export function AssistantMessage({ m, isLast }: { m: Message; isLast: boolean }) {
  const a = useApp();
  const [copied, setCopied] = useState(false);
  const r = m.response;
  const copy = async () => { try { await navigator.clipboard.writeText(r?.answer ?? m.error?.message ?? ""); setCopied(true); setTimeout(() => setCopied(false), 1500); } catch { /* clipboard blocked */ } };
  const ctxInfo = m.response?.conversation_context;
  const ent = (ctxInfo?.entities ?? {}) as { date?: string; line?: string };
  const chip = ctxInfo?.followup && (
    <span data-testid="context-chip" title="Əvvəlki söhbətdən yalnız həll olunmuş varlıqlar (tarix, xətt, qeyd) götürülüb; köhnə cavablar sübut sayılmır"
      className="mb-1 inline-block rounded-full bg-teal-50 px-2 py-0.5 text-[11px] font-medium text-teal-600">Kontekst: {ctxInfo.used === "incident" ? `əvvəlki hadisə${ent.date ? ` (${ent.date}${ent.line ? " · " + ent.line : ""})` : ""}` : "əvvəlki dövr"}</span>
  );
  const shell = (children: React.ReactNode, attrs: Record<string, string | undefined> = {}) => (
    <div data-testid="assistant-message" {...attrs} className="flex gap-3"><Logo size={26} className="mt-0.5" /><div className="min-w-0 flex-1 space-y-3">{children}</div></div>
  );
  if (m.error) {
    return shell(
      <div role="alert" className="text-sm text-red-800"><p>{m.error.message}</p>
        {m.question && isLast && <button onClick={() => a.retry(m.question!)} disabled={!!a.pending} className="mt-2 inline-flex items-center gap-1.5 rounded-lg border border-red-300 px-3 py-1.5 hover:bg-red-50 disabled:opacity-50"><RotateCcw className="h-3.5 w-3.5" /> Yenidən cəhd et</button>}</div>,
      { "data-error": m.error.code });
  }
  if (!r) return null;
  const calcRefByCalc = new Map(r.calculations.map((c) => [c.calc_id, c.ref_id]));
  const warnings = friendlyWarnings(r.warnings);
  const hasBlocks = r.answer_blocks.length > 0;
  const clar = r.clarification;
  const chart = pickChart(r.analytics);
  const detailed = (r.execution_metadata as { answer_detail?: string } | undefined)?.answer_detail === "detailed";
  return (
    <RespCtx.Provider value={{ response: r, messageId: m.id }}>
      {shell(<>
        {chip}
        {hasBlocks ? <AnswerBlocks blocks={r.answer_blocks} /> : r.answer ? <AnswerText text={r.answer} /> : <p className="text-sm text-muted">Cavab mətni yaradılmadı.</p>}
        {chart && <ChartBlock a={chart} refId={calcRefByCalc.get(chart.calc_id)} />}
        {detailed && r.incident_analysis && <IncidentCard ia={r.incident_analysis} />}
        {r.report_job && <ReportJobCard job={r.report_job} />}
        {clar && (
          <div className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900" data-testid="clarification">
            <p className="font-medium">{clar.question ?? clar.message}</p>
            {clar.suggested_events && <div className="mt-2 flex flex-wrap gap-1.5">{clar.suggested_events.map((e) => (
              <button key={e.downtime_id} onClick={() => a.send(`${e.date.split("-").reverse().join(".")} tarixində ${e.line_id} niyə dayandı?`)} disabled={!!a.pending}
                className="rounded-full border border-amber-300 bg-white px-3 py-1 text-xs hover:bg-amber-100 disabled:opacity-50">{e.date} · {e.line_id} · {e.duration_min} dəq</button>))}</div>}
          </div>
        )}
        <SourcesList citations={r.citations} messageId={m.id} response={r} />
        {r.candidate_sources.length > 0 && !hasBlocks && (
          <div><p className="mb-1 text-sm font-medium">Tapılmış mənbələr</p>
            <ul className="space-y-1">{r.candidate_sources.map((c) => <li key={c.evidence_id}><button onClick={() => a.openCitationObject(m.id, c)} className="text-left text-[13px] text-teal-600 underline">{c.source_file} · səh. {c.page_number} · {c.record_id}</button></li>)}</ul></div>
        )}
        <WarningList items={warnings} />
        <div className="flex items-center gap-1 text-muted">
          <button onClick={copy} aria-label="Cavabı kopyala" className="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-xs hover:bg-slate-100">{copied ? <Check className="h-3.5 w-3.5 text-teal" /> : <Copy className="h-3.5 w-3.5" />}{copied ? "Kopyalandı" : "Kopyala"}</button>
          {m.question && isLast && <button onClick={() => a.retry(m.question!)} disabled={!!a.pending} aria-label="Yenidən soruş" className="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-xs hover:bg-slate-100 disabled:opacity-50"><RotateCcw className="h-3.5 w-3.5" /> Yenidən</button>}
        </div>
      </>, { "data-intent": r.intent, "data-format": r.answer_format })}
    </RespCtx.Provider>
  );
}

export const Spacer = Fragment;
