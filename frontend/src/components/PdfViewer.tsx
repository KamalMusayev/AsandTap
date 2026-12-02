import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { ChevronLeft, ChevronRight, Maximize2, Minimize2, MoveHorizontal, ZoomIn, ZoomOut } from "lucide-react";
import { fetchPdf } from "../lib/api";
import { fitWidthScale, rectToBox, validateRects } from "../lib/pdfGeometry";
import type { Rect } from "../lib/types";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

interface Props {
  file: string; page: number; rects: Rect[]; nonce: number;
  expanded: boolean; onToggleExpand: () => void; quiet?: boolean;
}
type PageInfo = { scale: number; w: number; h: number; pageW: number; pageH: number };

/** Renders the ORIGINAL pdf (fetched with the demo role header) and overlays only the selected evidence rectangles. */
export default function PdfViewer({ file, page, rects, nonce, expanded, onToggleExpand, quiet }: Props) {
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const textDiv = useRef<HTMLDivElement>(null);
  const [doc, setDoc] = useState<pdfjs.PDFDocumentProxy | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [pageNum, setPageNum] = useState(page);
  const [mode, setMode] = useState<"fit" | number>("fit");
  const [cw, setCw] = useState(0);
  const [info, setInfo] = useState<PageInfo | null>(null);
  const [firstSize, setFirstSize] = useState<{ w: number; h: number } | null>(null);
  const loadSeq = useRef(0);
  const renderSeq = useRef(0);

  // --- load document (race-safe: only the latest request may set state; stale docs are destroyed)
  useEffect(() => {
    const seq = ++loadSeq.current;
    let mine: pdfjs.PDFDocumentProxy | null = null;
    setLoading(true); setLoadErr(null); setDoc(null); setInfo(null);
    fetchPdf(file).then(async (buf) => {
      const task = pdfjs.getDocument({ data: new Uint8Array(buf.slice(0)) }); // copy: pdf.js transfers the buffer to its worker
      const d = await task.promise;
      if (seq !== loadSeq.current) { d.destroy(); return; }
      mine = d;
      const p1 = await d.getPage(1);
      const v = p1.getViewport({ scale: 1 });
      setFirstSize({ w: v.width, h: v.height });
      setDoc(d); setLoading(false);
    }).catch(() => { if (seq === loadSeq.current) { setLoadErr("PDF yüklənə bilmədi."); setLoading(false); } });
    return () => { loadSeq.current++; mine?.destroy(); };
  }, [file]);

  // a new citation always navigates to ITS page
  useEffect(() => { setPageNum(page); }, [page, nonce, file]);

  useLayoutEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setCw(el.clientWidth));
    ro.observe(el); setCw(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  const scale = mode === "fit" ? (firstSize && cw ? fitWidthScale(cw, firstSize.w, 12) : 1) : mode;

  // --- render page (+ invisible text layer, used for selection and for verifying highlight alignment)
  useEffect(() => {
    if (!doc || !canvas.current || !textDiv.current) return;
    const seq = ++renderSeq.current;
    let task: pdfjs.RenderTask | null = null;
    let tl: pdfjs.TextLayer | null = null;
    (async () => {
      const pg = await doc.getPage(Math.min(Math.max(pageNum, 1), doc.numPages));
      if (seq !== renderSeq.current) return;
      const viewport = pg.getViewport({ scale });
      const c = canvas.current!;
      const dpr = window.devicePixelRatio || 1;
      c.width = Math.floor(viewport.width * dpr); c.height = Math.floor(viewport.height * dpr);
      c.style.width = viewport.width + "px"; c.style.height = viewport.height + "px";
      const ctx = c.getContext("2d")!;
      task = pg.render({ canvasContext: ctx, viewport, transform: dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : undefined });
      await task.promise;
      if (seq !== renderSeq.current) return;
      const td = textDiv.current!;
      td.replaceChildren();
      td.style.setProperty("--scale-factor", String(viewport.scale));
      tl = new pdfjs.TextLayer({ textContentSource: pg.streamTextContent(), container: td, viewport });
      await tl.render();
      if (seq !== renderSeq.current) return;
      setInfo({ scale, w: viewport.width, h: viewport.height, pageW: viewport.width / scale, pageH: viewport.height / scale });
    })().catch((e) => { if (e?.name !== "RenderingCancelledException") console.warn("pdf render", e?.message); });
    return () => { renderSeq.current++; task?.cancel(); tl?.cancel(); };
  }, [doc, pageNum, scale]);

  const onEvidencePage = pageNum === page;
  const { valid, invalid } = info && onEvidencePage ? validateRects(rects, info.pageW, info.pageH) : { valid: [] as Rect[], invalid: 0 };
  const boxes = info ? valid.map((r) => rectToBox(r, info.scale)) : [];

  // scroll the selected evidence into view once the page is rendered
  const firstTop = boxes.length ? Math.min(...boxes.map((b) => b.top)) : null;
  useEffect(() => {
    if (firstTop === null || !wrap.current || !info) return;
    const el = wrap.current;
    el.scrollTo({ top: Math.max(0, firstTop - el.clientHeight / 3), behavior: "smooth" });
  }, [firstTop, info?.scale, pageNum, nonce]); // eslint-disable-line react-hooks/exhaustive-deps

  const zoom = useCallback((d: number) => setMode(Math.min(3, Math.max(0.4, +((mode === "fit" ? scale : mode) + d).toFixed(2)))), [mode, scale]);
  const n = doc?.numPages ?? 0;

  return (
    <div className="flex min-h-0 flex-1 flex-col" data-testid="pdf-viewer" data-file={file} data-page={pageNum}>
      <div className="flex flex-wrap items-center gap-1 border-y border-line bg-white px-2 py-1 text-ink">
        <button aria-label="Əvvəlki səhifə" disabled={pageNum <= 1} onClick={() => setPageNum((p) => p - 1)} className="rounded p-1 hover:bg-slate-100 disabled:opacity-40"><ChevronLeft className="h-4 w-4" /></button>
        <span className="flex items-center gap-1 text-sm tabular-nums"><input aria-label="Səhifə nömrəsi" value={pageNum} inputMode="numeric"
          onChange={(e) => { const v = parseInt(e.target.value, 10); if (v >= 1 && v <= (n || 9999)) setPageNum(v); }} className="w-10 rounded bg-slate-100 px-1 text-center" data-testid="page-input" /> / {n || "…"}</span>
        <button aria-label="Növbəti səhifə" disabled={!n || pageNum >= n} onClick={() => setPageNum((p) => p + 1)} className="rounded p-1 hover:bg-slate-100 disabled:opacity-40"><ChevronRight className="h-4 w-4" /></button>
        <span className="mx-1 h-4 w-px bg-slate-200" />
        <button aria-label="Kiçilt" onClick={() => zoom(-0.15)} className="rounded p-1 hover:bg-slate-100"><ZoomOut className="h-4 w-4" /></button>
        <span className="w-12 text-center text-sm tabular-nums" data-testid="zoom">{Math.round(scale * 100)}%</span>
        <button aria-label="Böyüt" onClick={() => zoom(0.15)} className="rounded p-1 hover:bg-slate-100"><ZoomIn className="h-4 w-4" /></button>
        <button aria-label="Enə sığdır" onClick={() => setMode("fit")} className={`rounded p-1 hover:bg-slate-100 ${mode === "fit" ? "bg-slate-200" : ""}`}><MoveHorizontal className="h-4 w-4" /></button>
        <button aria-label={expanded ? "Kiçilt" : "Tam ekran"} onClick={onToggleExpand} className="ml-auto rounded p-1 hover:bg-slate-100">{expanded ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}</button>
      </div>
      <div ref={wrap} className="relative min-h-0 flex-1 overflow-auto bg-slate-100 p-1.5" data-testid="pdf-scroll">
        {loading && <p className="p-6 text-center text-sm text-muted">PDF yüklənir…</p>}
        {loadErr && <p role="alert" className="m-4 rounded-lg bg-red-50 p-3 text-sm text-red-800">{loadErr}</p>}
        <div className={`relative mx-auto bg-white shadow-card ${doc ? "" : "hidden"}`} style={info ? { width: info.w, height: info.h } : undefined}>
          <canvas ref={canvas} data-testid="pdf-canvas" />
          <div ref={textDiv} className="pdf-text-layer" data-testid="pdf-text-layer" />
          {boxes.map((b, i) => (
            <div key={i} data-testid="highlight" data-rect-index={i} aria-hidden
              style={{ position: "absolute", left: b.left - 1, top: b.top - 1, width: b.width + 2, height: b.height + 2, background: "rgba(253,230,138,.55)", mixBlendMode: "multiply", borderRadius: 2, pointerEvents: "none" }} />
          ))}
        </div>
      </div>
      {!quiet && onEvidencePage && info && (rects.length === 0 || valid.length === 0 || invalid > 0) && (
        <p className="border-t border-amber-200 bg-amber-50 px-3 py-1.5 text-xs text-amber-900" role="status" data-testid="highlight-note">
          {rects.length === 0 ? "Bu mənbə üçün vurğu koordinatı yoxdur; səhifə və mənbə mətni göstərilir." : "Koordinatlar etibarsızdır; vurğu çəkilmədi, mənbə mətni aşağıda göstərilir."}</p>
      )}
    </div>
  );
}
