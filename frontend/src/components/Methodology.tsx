import { useState } from "react";
import { Database, Info, X } from "lucide-react";
import type { AnalyticsResult } from "../lib/types";
import * as api from "../lib/api";
import { useApp } from "../lib/store";
import { Badge } from "./common";
import { periodText } from "./Analytics";

/** Shows how a calculated (SQL) result was produced. It never opens a PDF to "prove" an aggregate. */
export default function Methodology({ calc, refId, messageId }: { calc: AnalyticsResult; refId: string; messageId: string }) {
  const { closePanel, openCitationObject } = useApp();
  const [err, setErr] = useState<string | null>(null);
  const lines = (calc.filters.lines as string[] | undefined) ?? [];
  const open = async (id: string) => {
    setErr(null);
    try { openCitationObject(messageId, await api.getEvidence(id)); } catch { setErr("Bu qeyd üçün mənbə açıla bilmədi."); }
  };
  return (
    <div className="flex h-full flex-col" data-testid="methodology-panel">
      <header className="flex items-center justify-between border-b border-line px-4 py-3">
        <h3 className="flex items-center gap-2 font-semibold"><Database className="h-4 w-4 text-teal" /> Hesablama {refId.slice(1)} — metodologiya</h3>
        <button onClick={closePanel} aria-label="Paneli bağla" className="rounded p-1 hover:bg-slate-100"><X className="h-5 w-5" /></button>
      </header>
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4 text-sm">
        <div><p className="text-base font-semibold">{calc.title}</p><p className="mt-1 text-muted">{calc.definition}</p></div>
        <dl className="grid grid-cols-[110px_1fr] gap-y-2">
          <dt className="text-muted">Dövr</dt><dd>{periodText(calc)} {calc.period.defaulted && <Badge tone="amber">defolt dövr</Badge>}</dd>
          <dt className="text-muted">Filtrlər</dt><dd>{lines.length ? `xətt: ${lines.join(", ")}` : "xətt filtri yoxdur (bütün xətlər)"}</dd>
          <dt className="text-muted">Verilənlər bazası</dt><dd>{calc.source.database} <Badge tone="slate">yalnız oxu</Badge></dd>
          <dt className="text-muted">Cədvəllər</dt><dd>{calc.source.tables.join(", ")}</dd>
          <dt className="text-muted">Sətir sayı</dt><dd>{calc.row_count}</dd>
        </dl>
        <div><p className="mb-1 font-medium">SQL şablonu və parametrlər</p>
          {Object.entries(calc.sql.templates).map(([k, v]) => <div key={k} className="mb-2"><p className="text-xs text-muted">{k}</p><pre className="overflow-x-auto whitespace-pre-wrap rounded-lg bg-slate-900 p-3 text-[12px] leading-relaxed text-slate-100">{v}</pre></div>)}
          <pre className="rounded-lg bg-slate-50 p-2 text-[12px]">{JSON.stringify(calc.sql.parameters)}</pre>
          <p className="mt-1 text-xs text-muted">Şablonlar icazə siyahısındadır; dəyərlər parametr kimi bağlanır.</p></div>
        {(calc.assumptions.length > 0 || calc.caveats.length > 0) && (
          <div><p className="mb-1 font-medium">Fərziyyələr və xəbərdarlıqlar</p>
            <ul className="space-y-1 text-muted">{[...calc.assumptions, ...calc.caveats].map((c, i) => <li key={i} className="flex gap-2"><Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />{c}</li>)}</ul></div>
        )}
        {calc.record_refs.length > 0 && (
          <div><p className="font-medium">Hesablamaya daxil olan qeydlər{calc.record_refs_truncated ? " (qismən siyahı)" : ""}</p>
            <p className="mt-1 flex flex-wrap gap-1">{calc.record_refs.slice(0, 40).map((r) => <span key={r} className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px]">{r}</span>)}</p></div>
        )}
        {calc.evidence_links.length > 0 && (
          <div><p className="font-medium">Əlaqəli mənbə qeydləri</p>
            <p className="text-xs text-muted">Bunlar hesablanmış cəmin sübutu deyil; yalnız həmin qeydlərin sənəd mənbələridir.</p>
            <p className="mt-1 flex flex-wrap gap-1">{calc.evidence_links.slice(0, 12).map((id, i) => <button key={id} onClick={() => open(id)} className="rounded border border-line px-2 py-0.5 text-xs hover:bg-slate-50">Mənbə qeydi {i + 1}</button>)}</p>
            {err && <p className="mt-1 text-xs text-red-700">{err}</p>}</div>
        )}
      </div>
    </div>
  );
}
