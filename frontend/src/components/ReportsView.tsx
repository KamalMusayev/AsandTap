import { useCallback, useEffect, useState } from "react";
import { ArrowLeft, FileText, Loader2, Trash2 } from "lucide-react";
import * as api from "../lib/api";
import type { ReportRow } from "../lib/types";
import { useApp } from "../lib/store";
import { Badge } from "./common";
import ReportDocView from "./ReportDoc";
import { ACTIVE, PdfButton, STATUS_AZ, useReport } from "./ReportJob";

/** Report library: the authenticated user's own reports (server-side). */
export default function ReportsView() {
  const { focusReport, openReport, select, setView, send, pending } = useApp();
  const [rows, setRows] = useState<ReportRow[] | null>(null);
  const [sel, setSel] = useState<string | null>(focusReport);
  const refresh = useCallback(async () => { try { setRows(await api.listReports()); } catch { setRows([]); } }, []);
  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => { if (focusReport) setSel(focusReport); }, [focusReport]);
  const anyActive = rows?.some((r) => ACTIVE.includes(r.status));
  useEffect(() => { if (!anyActive) return; const iv = setInterval(refresh, 2000); return () => clearInterval(iv); }, [anyActive, refresh]);
  const curId = sel ?? rows?.[0]?.id ?? null;
  const { row } = useReport(curId);
  useEffect(() => { if (row && !ACTIVE.includes(row.status)) void refresh(); }, [row?.status]); // eslint-disable-line react-hooks/exhaustive-deps
  const del = async (id: string) => { if (confirm("Bu hesabat silinsin?")) { try { await api.deleteReport(id); setSel(null); openReport(null); await refresh(); } catch { alert("Hesabatı silmək mümkün olmadı (hələ hazırlanır ola bilər)."); } } };
  return (
    <section className="flex min-w-0 flex-1 flex-col" aria-label="Hesabatlar">
      <header className="border-b border-line bg-surface px-5 py-3"><h1 className="text-lg font-semibold">Hesabatlar</h1></header>
      {rows && rows.length === 0 ? (
        <div className="grid flex-1 place-items-center p-8 text-center" data-testid="no-reports"><div className="max-w-sm"><FileText className="mx-auto h-10 w-10 text-slate-300" />
          <p className="mt-3 font-medium">Hələ hesabat yoxdur</p><p className="mt-1 text-sm text-muted">Söhbətdə hesabat istəyin; statistika və sübutlar real məlumatlardan toplanır.</p>
          <button disabled={!!pending} onClick={() => { setView("chat"); send("2026-cı ilin noyabr ayı üzrə istehsalat hesabatını qrafiklərlə hazırla."); }} className="mt-4 rounded-lg bg-teal px-4 py-2 text-sm font-medium text-white hover:bg-teal-600 disabled:opacity-50">Noyabr hesabatı hazırla</button></div></div>
      ) : (
        <div className="flex min-h-0 flex-1">
          <ul className="w-72 shrink-0 space-y-1 overflow-y-auto border-r border-line bg-surface p-2" aria-label="Hesabat tarixçəsi" data-testid="report-list">
            {(rows ?? []).map((r) => (
              <li key={r.id}><button onClick={() => setSel(r.id)} className={`w-full rounded-lg px-3 py-2 text-left ${r.id === curId ? "bg-teal-50" : "hover:bg-slate-50"}`}>
                <p className="truncate text-sm font-medium">{r.title || r.request}</p>
                <p className="flex items-center gap-1 text-[11px] text-muted">{ACTIVE.includes(r.status) && <Loader2 className="h-3 w-3 animate-spin" />}{STATUS_AZ[r.status]} · {new Date(r.createdAt).toLocaleDateString("az-AZ")}</p></button></li>
            ))}
          </ul>
          <div className="min-w-0 flex-1 overflow-y-auto p-5">
            {!row ? <p className="text-sm text-muted">Yüklənir…</p> : (
              <div className="mx-auto max-w-4xl space-y-4">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={row.status === "completed" ? "green" : row.status === "failed" ? "amber" : "teal"}><span data-testid="report-row-status">{STATUS_AZ[row.status]}</span></Badge>
                  <span className="min-w-0 flex-1 truncate text-sm text-muted">{row.request}</span>
                  {row.conversationId && <button onClick={() => { setView("chat"); void select(row.conversationId!); }} className="inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-2 text-sm hover:bg-slate-50"><ArrowLeft className="h-4 w-4" /> Söhbətə qayıt</button>}
                  <PdfButton row={row} />
                  {!ACTIVE.includes(row.status) && <button aria-label="Hesabatı sil" onClick={() => void del(row.id)} className="rounded-lg border border-line p-2 text-muted hover:bg-red-50 hover:text-red-700"><Trash2 className="h-4 w-4" /></button>}
                </div>
                {ACTIVE.includes(row.status) && <div role="status" className="flex items-center gap-3 rounded-xl border border-line bg-surface p-5 shadow-card"><Loader2 className="h-5 w-5 animate-spin text-teal" /><div><p className="font-medium">{STATUS_AZ[row.status]}…</p><p className="text-xs text-muted">Hesabat arxa planda hazırlanır; səhifəni bağlasanız da davam edir.</p></div></div>}
                {row.status === "failed" && <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">{row.error ?? "Hesabat yaradıla bilmədi."}</p>}
                {row.status === "completed" && row.content && <ReportDocView doc={row.content} />}
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
