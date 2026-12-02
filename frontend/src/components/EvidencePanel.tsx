import { useCallback, useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { useApp } from "../lib/store";
import { docTitle } from "../lib/citations";
import PdfViewer from "./PdfViewer";
import Methodology from "./Methodology";

function useIsNarrow() {
  const [n, setN] = useState(() => window.innerWidth < 1024);
  useEffect(() => { const f = () => setN(window.innerWidth < 1024); window.addEventListener("resize", f); return () => window.removeEventListener("resize", f); }, []);
  return n;
}

const DEFAULT_FRACTION = 0.56;   // PDF evidence takes ~56% of the main workspace (the chat keeps the rest)

/** Right panel: closed until a citation / calculation is selected. Wide, resizable; drawer on narrow screens. */
export default function EvidencePanel() {
  const { panel, closePanel, user, sidebarCollapsed, setSidebarCollapsed } = useApp();
  const narrow = useIsNarrow();
  const ref = useRef<HTMLElement>(null);
  const [frac, setFrac] = useState(DEFAULT_FRACTION);
  const [expanded, setExpanded] = useState(false);

  const onDrag = useCallback((e: React.MouseEvent) => {
    e.preventDefault();
    const box = ref.current?.parentElement?.getBoundingClientRect();
    if (!box) return;
    const move = (ev: MouseEvent) => setFrac(Math.min(0.85, Math.max(0.35, (box.right - ev.clientX) / box.width)));
    const up = () => { window.removeEventListener("mousemove", move); window.removeEventListener("mouseup", up); };
    window.addEventListener("mousemove", move); window.addEventListener("mouseup", up);
  }, []);
  // Reading a PDF needs width: the navigation rail folds while evidence is open and returns to its previous state afterwards.
  const folded = useRef<boolean | null>(null);
  const open = !!panel;
  useEffect(() => {
    if (open && folded.current === null) { folded.current = sidebarCollapsed; if (!sidebarCollapsed) setSidebarCollapsed(true); }
    if (!open && folded.current !== null) { setSidebarCollapsed(folded.current); folded.current = null; }
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") closePanel(); };
    window.addEventListener("keydown", k); return () => window.removeEventListener("keydown", k);
  }, [closePanel]);
  if (!panel || !user) return null;

  const full = narrow || expanded;
  const style = full ? undefined : { width: `${Math.round(frac * 1000) / 10}%` };
  const cls = full ? "fixed inset-0 z-40 bg-surface" : "relative shrink-0 border-l border-line bg-surface";
  const closeBtn = <button onClick={closePanel} aria-label="Paneli bağla" className="rounded-md p-1.5 text-muted hover:bg-slate-100 hover:text-ink"><X className="h-5 w-5" /></button>;
  return (
    <aside ref={ref} className={`flex flex-col ${cls}`} style={style} aria-label="Mənbə paneli" data-testid="evidence-panel" data-panel-kind={panel.kind}>
      {!full && <div onMouseDown={onDrag} role="separator" aria-label="Paneli genişləndir" className="absolute -left-1 top-0 z-10 h-full w-2 cursor-col-resize hover:bg-teal/30" />}
      {panel.kind === "calc" ? <Methodology calc={panel.calc} refId={panel.refId} messageId={panel.messageId} /> : panel.kind === "source" ? (
        <>
          <header className="flex items-center justify-between gap-2 px-4 py-2.5">
            <p className="min-w-0 truncate font-medium" data-testid="panel-title">{panel.doc.title}</p>
            <span className="sr-only" data-testid="panel-file">{panel.doc.file}</span>
            {closeBtn}
          </header>
          <PdfViewer key={user.username} file={panel.doc.file} page={1} rects={[]} nonce={panel.nonce} quiet expanded={expanded} onToggleExpand={() => setExpanded((v) => !v)} />
        </>
      ) : (() => {
        const c = panel.citation;
        return (
          <>
            <header className="flex items-center justify-between gap-2 px-4 py-2.5">
              <div className="flex min-w-0 items-center gap-2">
                <span className="grid h-[22px] min-w-[22px] place-items-center rounded border border-teal/50 bg-teal-50 px-1 text-xs font-semibold text-teal-600" data-testid="panel-citation">{c.citation_id}</span>
                <p className="min-w-0 truncate font-medium" data-testid="panel-title">{docTitle(c.source_file)}</p>
                <span className="shrink-0 text-sm text-muted">· səh. <span data-testid="panel-page">{c.page_number}</span></span>
                {c.record_id && <span className="hidden shrink-0 text-xs text-muted sm:inline" data-testid="panel-record">{c.record_id}</span>}
                <span className="sr-only" data-testid="panel-file">{c.source_file}</span>
              </div>
              {closeBtn}
            </header>
            <PdfViewer key={user.username} file={c.source_file} page={c.page_number} rects={c.resolved_highlight_rects} nonce={panel.nonce}
              expanded={expanded} onToggleExpand={() => setExpanded((v) => !v)} />
            {/* the verbatim sentence is highlighted on the page itself; the text is kept only for assistive technology */}
            <p className="sr-only" data-testid="excerpt">{c.evidence_text}</p>
          </>
        );
      })()}
    </aside>
  );
}
