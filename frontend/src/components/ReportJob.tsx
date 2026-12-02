import { useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Download, FileText, Loader2 } from "lucide-react";
import * as api from "../lib/api";
import type { ReportJob, ReportRow, ReportStatus } from "../lib/types";
import { useApp } from "../lib/store";
import { Badge } from "./common";

export const STATUS_AZ: Record<ReportStatus, string> = {
  queued: "Növbədə", collecting: "Məlumat toplanır (SQL və sənədlər)", narrating: "Şərh yazılır və doğrulanır", rendering: "PDF hazırlanır", completed: "Hazırdır", failed: "Alınmadı" };
export const ACTIVE: ReportStatus[] = ["queued", "collecting", "narrating", "rendering"];

/** Polls the REAL job state (no invented percentages). */
export function useReport(id: string | null, initial?: ReportRow | null) {
  const [row, setRow] = useState<ReportRow | null>(initial ?? null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!id) { setRow(null); return; }
    let stop = false, timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      try {
        const r = await api.getReport(id);
        if (stop) return;
        setRow(r); setErr(null);
        if (ACTIVE.includes(r.status)) timer = setTimeout(tick, 1200);
      } catch (e) { if (!stop) setErr((e as Error).message); }
    };
    void tick();
    return () => { stop = true; clearTimeout(timer); };
  }, [id]);
  return { row, err };
}

export function PdfButton({ row, label = "PDF yüklə" }: { row: ReportRow; label?: string }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  return (
    <span className="inline-flex flex-col">
      <button disabled={!row.pdfAvailable || busy} data-testid="pdf-download" onClick={async () => { setBusy(true); setErr(null); try { await api.downloadReportPdf(row.id, `asandtap-hesabat-${row.id}.pdf`); } catch { setErr("PDF yüklənə bilmədi"); } finally { setBusy(false); } }}
        className="inline-flex items-center gap-2 rounded-lg bg-teal px-4 py-2 text-sm font-medium text-white hover:bg-teal-600 disabled:cursor-not-allowed disabled:opacity-50">
        {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}{label}</button>
      {err && <span role="alert" className="mt-1 text-xs text-red-700">{err}</span>}
    </span>
  );
}

/** In-chat card for a report that was requested in natural language. */
export default function ReportJobCard({ job }: { job: ReportJob }) {
  const { openReport } = useApp();
  const { row, err } = useReport(job.id);
  const status = row?.status ?? job.status;
  return (
    <div className="rounded-lg border border-line p-3" data-testid="report-job" data-status={status}>
      <div className="flex flex-wrap items-center gap-3">
        <span className="grid h-9 w-9 place-items-center rounded-lg bg-teal-50 text-teal-600"><FileText className="h-5 w-5" /></span>
        <div className="min-w-0 flex-1"><p className="truncate text-sm font-semibold">{row?.title || job.title}</p>
          <p className="flex items-center gap-1.5 text-xs text-muted">
            {ACTIVE.includes(status) && <Loader2 className="h-3.5 w-3.5 animate-spin text-teal" />}
            {status === "completed" && <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />}
            {status === "failed" && <AlertCircle className="h-3.5 w-3.5 text-red-600" />}
            <span data-testid="report-status">{STATUS_AZ[status]}</span>{job.duplicate && <Badge tone="slate">eyni sorğu artıq icradadır</Badge>}</p></div>
        {status === "completed" && row && <><button onClick={() => openReport(job.id)} data-testid="report-preview-open" className="rounded-lg border border-line px-3 py-2 text-sm hover:bg-slate-50">Önizlə</button><PdfButton row={row} /></>}
      </div>
      {status === "failed" && <p role="alert" className="mt-2 rounded bg-red-50 px-3 py-2 text-sm text-red-800">{row?.error ?? "Hesabat yaradıla bilmədi."}</p>}
      {err && <p className="mt-2 text-xs text-red-700">{err}</p>}
    </div>
  );
}
