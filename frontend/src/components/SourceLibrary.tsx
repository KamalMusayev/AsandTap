import { useEffect, useMemo, useState } from "react";
import { FileText, Search } from "lucide-react";
import * as api from "../lib/api";
import type { SourceDoc } from "../lib/types";
import { DEPARTMENT_AZ } from "../lib/citations";
import { fmtDate } from "../lib/format";
import { useApp } from "../lib/store";
import { Badge } from "./common";

/** Only documents the signed-in role may read (the backend filters; nothing is exposed as static files). */
export default function SourceLibrary() {
  const { openSource, panel } = useApp();
  const [docs, setDocs] = useState<SourceDoc[] | null>(null);
  const [err, setErr] = useState(false);
  const [q, setQ] = useState("");
  useEffect(() => { api.listSources().then(setDocs).catch(() => setErr(true)); }, []);
  const shown = useMemo(() => (docs ?? []).filter((d) => !q || [d.title, d.file, DEPARTMENT_AZ[d.department] ?? d.department].join(" ").toLowerCase().includes(q.toLowerCase())), [docs, q]);
  return (
    <section className="flex min-w-0 flex-1 flex-col" aria-label="Məlumat mənbələri">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-line bg-surface px-5 py-3">
        <h1 className="text-lg font-semibold">Məlumat mənbələri</h1>
        <div className="flex w-72 max-w-full items-center gap-2 rounded-lg border border-line bg-white px-3 py-2"><Search className="h-4 w-4 text-muted" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Sənəd axtar…" aria-label="Sənəd axtar" data-testid="source-search" className="w-full text-sm focus:outline-none" /></div>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto p-5">
        {err && <p role="alert" className="rounded-lg bg-red-50 p-3 text-sm text-red-800">Mənbələr yüklənmədi.</p>}
        {docs && shown.length === 0 && <p className="text-sm text-muted" data-testid="no-sources">Uyğun sənəd tapılmadı.</p>}
        <p className="mb-3 text-sm text-muted">Yalnız sizin rolunuza açıq orijinal sənədlər göstərilir. Sənədi açdıqda heç bir hissə vurğulanmır; vurğu yalnız seçilmiş sitat üçün çəkilir.</p>
        <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3" data-testid="source-list">
          {shown.map((d) => (
            <li key={d.file}><button onClick={() => openSource(d)} data-file={d.file} className={`flex h-full w-full flex-col gap-2 rounded-xl border bg-surface p-4 text-left shadow-card hover:border-teal ${panel?.kind === "source" && panel.doc.file === d.file ? "border-teal" : "border-line"}`}>
              <span className="flex items-start gap-3"><span className="grid h-10 w-10 shrink-0 place-items-center rounded-lg bg-teal-50 text-teal-600"><FileText className="h-5 w-5" /></span>
                <span className="min-w-0"><span className="block font-semibold">{d.title}</span><span className="block truncate text-[12px] text-muted">{d.file}</span></span></span>
              <span className="flex flex-wrap gap-1.5"><Badge tone="slate">{DEPARTMENT_AZ[d.department] ?? d.department}</Badge><Badge tone="slate">{d.pages} səhifə</Badge><Badge tone="teal">{d.type}</Badge></span>
              <span className="text-[12px] text-muted">Tarix əhatəsi: {fmtDate(d.date_from)} – {fmtDate(d.date_to)}</span></button></li>
          ))}
        </ul>
      </div>
    </section>
  );
}
