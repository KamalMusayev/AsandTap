"""Professional A4 PDF renderer (ReportLab). Real, selectable text (embedded DejaVu: full Azerbaijani coverage), vector charts
drawn from the ChartSpec values, internal links from [n]/[Hn] markers to the reference sections, contents page, page numbers."""
from __future__ import annotations

import math
import time
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.charts.legends import Legend
from reportlab.graphics.charts.linecharts import HorizontalLineChart
from reportlab.graphics.shapes import Drawing, Group, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm, mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import registerFontFamily
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Flowable, Frame, KeepTogether, ListFlowable, ListItem, LongTable,
                                PageTemplate, Paragraph, Spacer, Table, TableStyle)
from reportlab.platypus.tableofcontents import TableOfContents

from backend.agent.schemas import AnswerBlock
from backend.reports.schemas import ReportChart, ReportDocument

FONT_DIR = Path(__file__).parent / "fonts"
NAVY, TEAL = colors.HexColor("#142B3F"), colors.HexColor("#0D9488")
MUTED, LINE, SURFACE = colors.HexColor("#64748B"), colors.HexColor("#E2E8F0"), colors.HexColor("#F4F7FA")
PALETTE = [TEAL, colors.HexColor("#244B68"), colors.HexColor("#D97706"), colors.HexColor("#7C8DA0"), colors.HexColor("#8B5CF6")]
PAGE_W, PAGE_H = A4
MARGIN = 2 * cm
FRAME_W = PAGE_W - 2 * MARGIN
_fonts_ready = False


def register_fonts() -> None:
    global _fonts_ready
    if _fonts_ready:
        return
    pdfmetrics.registerFont(TTFont("DejaVu", str(FONT_DIR / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("DejaVu-Bold", str(FONT_DIR / "DejaVuSans-Bold.ttf")))
    pdfmetrics.registerFont(TTFont("DejaVu-Oblique", str(FONT_DIR / "DejaVuSans-Oblique.ttf")))
    registerFontFamily("DejaVu", normal="DejaVu", bold="DejaVu-Bold", italic="DejaVu-Oblique", boldItalic="DejaVu-Bold")
    _fonts_ready = True


def styles() -> dict[str, ParagraphStyle]:
    b = ParagraphStyle("Body", fontName="DejaVu", fontSize=9.5, leading=14, textColor=colors.HexColor("#0F2233"), alignment=TA_LEFT, spaceAfter=5)
    return {
        "body": b,
        "small": ParagraphStyle("Small", parent=b, fontSize=8, leading=11, textColor=MUTED, spaceAfter=3),
        "cell": ParagraphStyle("Cell", parent=b, fontSize=8, leading=10.5, spaceAfter=0),
        "cellb": ParagraphStyle("CellB", parent=b, fontName="DejaVu-Bold", fontSize=8, leading=10.5, textColor=colors.white, spaceAfter=0),
        "h1": ParagraphStyle("H1", parent=b, fontName="DejaVu-Bold", fontSize=15, leading=19, textColor=NAVY, spaceBefore=12, spaceAfter=6),
        "h2": ParagraphStyle("H2", parent=b, fontName="DejaVu-Bold", fontSize=11, leading=15, textColor=NAVY, spaceBefore=8, spaceAfter=4),
        "title": ParagraphStyle("Title", parent=b, fontName="DejaVu-Bold", fontSize=22, leading=27, textColor=colors.white, spaceAfter=4),
        "tag": ParagraphStyle("Tag", parent=b, fontSize=9.5, textColor=colors.HexColor("#CDEFEA"), spaceAfter=2),
        "sub": ParagraphStyle("Sub", parent=b, fontSize=10, leading=14, textColor=colors.white, spaceAfter=0),
        "kpi_v": ParagraphStyle("KpiV", parent=b, fontName="DejaVu-Bold", fontSize=15, leading=18, textColor=NAVY, spaceAfter=1),
        "kpi_l": ParagraphStyle("KpiL", parent=b, fontSize=7.5, leading=10, textColor=MUTED, spaceAfter=0),
        "ref": ParagraphStyle("Ref", parent=b, fontSize=8.5, leading=12, spaceAfter=4, leftIndent=0),
        "quote": ParagraphStyle("Quote", parent=b, fontName="DejaVu-Oblique", fontSize=8.5, leading=12, textColor=colors.HexColor("#334155"), leftIndent=10, spaceAfter=6),
        "warn": ParagraphStyle("Warn", parent=b, fontSize=8.5, leading=12, textColor=colors.HexColor("#92400E"), backColor=colors.HexColor("#FEF3C7"), borderPadding=5, spaceAfter=8),
    }


def _bold(text: str) -> str:
    out, parts = [], escape(text).split("**")
    for i, p in enumerate(parts):
        out.append(f"<b>{p}</b>" if i % 2 else p)
    return "".join(out)


def block_markup(b: AnswerBlock) -> str:
    m = _bold(b.text)
    for n in b.citation_ids:
        m += f' <a href="#ref_{n}" color="#0D9488">[{n}]</a>'
    for r in b.calc_refs:
        m += f' <a href="#calc_{r}" color="#244B68">[{r}]</a>'
    if "weak_support" in b.flags:
        m += ' <font color="#B45309">[zəif dəstək]</font>'
    return m


def fmt_num(v) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:,.2f}".rstrip("0").rstrip(".") if abs(v) < 1e6 else f"{v:,.0f}"
    if isinstance(v, int):
        return f"{v:,}"
    return str(v)


def _label(x) -> str:
    s = str(x)
    return f"{s[8:10]}.{s[5:7]}" if len(s) == 10 and s[4] == "-" and s[7] == "-" else s


# ---------------------------------------------------------------------------------------------------- charts
def make_chart(ch: ReportChart, width: float = FRAME_W, height: float = 7.4 * cm) -> Drawing:
    spec = ch.chart
    d = Drawing(width, height)
    cats = []
    for s in spec.series:
        for p in s.data:
            if str(p.x) not in cats:
                cats.append(str(p.x))
    data = [[next((p.y for p in s.data if str(p.x) == c), None) for c in cats] for s in spec.series]
    left, bottom, top = 54, 44, 30
    plot_w, plot_h = width - left - 14, height - bottom - top
    step = max(1, math.ceil(len(cats) / 12))
    names = [_label(c) if i % step == 0 else "" for i, c in enumerate(cats)]
    if spec.type == "bar":
        c = VerticalBarChart()
        c.data = [[0 if v is None else v for v in row] for row in data]
        c.categoryAxis.style = "stacked" if spec.stacked else "parallel"
        c.barLabelFormat = (lambda v: "" if (spec.stacked or not v) else fmt_num(v))
        c.barLabels.fontName, c.barLabels.fontSize = "DejaVu", 6.5
        c.barLabels.nudge = 5 if not spec.stacked else 0
        if spec.stacked:
            c.barLabels.boxAnchor = "c"
            c.barLabels.fillColor = colors.white
        c.groupSpacing = 8
        c.bars.strokeColor = None
        for i in range(len(c.data)):
            c.bars[i].fillColor = PALETTE[i % len(PALETTE)]
        if len(cats) > 10:
            c.categoryAxis.labels.angle, c.categoryAxis.labels.boxAnchor, c.categoryAxis.labels.dx = 45, "ne", -2
    else:
        c = HorizontalLineChart()
        c.data = data
        for i in range(len(data)):
            c.lines[i].strokeColor = PALETTE[i % len(PALETTE)]
            c.lines[i].strokeWidth = 1.4
            c.lines[i].symbol = None
        if len(cats) > 10:
            c.categoryAxis.labels.angle, c.categoryAxis.labels.boxAnchor, c.categoryAxis.labels.dx = 45, "ne", -2
    c.x, c.y, c.width, c.height = left, bottom, plot_w, plot_h
    c.categoryAxis.categoryNames = names
    c.categoryAxis.labels.fontName, c.categoryAxis.labels.fontSize = "DejaVu", 7
    c.categoryAxis.strokeColor = MUTED
    c.valueAxis.labels.fontName, c.valueAxis.labels.fontSize = "DejaVu", 7
    c.valueAxis.valueMin = 0
    c.valueAxis.labelTextFormat = lambda v: fmt_num(v)
    c.valueAxis.strokeColor = MUTED
    c.valueAxis.gridStrokeColor = LINE
    c.valueAxis.visibleGrid = True
    d.add(c)
    d.add(String(left + plot_w / 2, 6, spec.x_label, fontName="DejaVu", fontSize=8, fillColor=MUTED, textAnchor="middle"))
    g = Group(String(0, 0, spec.y_label + (f" ({spec.unit})" if spec.unit and spec.unit not in spec.y_label else ""), fontName="DejaVu", fontSize=8, fillColor=MUTED, textAnchor="middle"))
    g.translate(11, bottom + plot_h / 2)
    g.rotate(90)
    d.add(g)
    lg = Legend()
    lg.x, lg.y, lg.alignment, lg.fontName, lg.fontSize = left, height - 8, "right", "DejaVu", 8
    lg.columnMaximum, lg.deltax, lg.deltay, lg.dxTextSpace = 1, 80, 10, 4
    lg.boxAnchor = "nw"
    lg.colorNamePairs = [(PALETTE[i % len(PALETTE)], s.name) for i, s in enumerate(spec.series)]
    lg.autoXPadding = 8
    if len(spec.series) > 1:
        d.add(lg)
    return d


# ---------------------------------------------------------------------------------------------------- tables
def data_table(columns: list[str], rows: list[list], st: dict, widths: list[float] | None = None) -> LongTable:
    head = [Paragraph(escape(str(c)).replace("_", "_\u200b"), st["cellb"]) for c in columns]   # allow wrapping at underscores only
    body = [[Paragraph(escape("—" if v is None else str(v)), st["cell"]) for v in r] for r in rows]
    n = len(columns)
    if widths is None:   # width follows the longest unbreakable word (header parts split at '_'), then the content length
        need = []
        for i, c in enumerate(columns):
            hdr = max((len(x) for x in str(c).split("_")), default=4)
            longest = max((min(len(str(r[i])), 24) for r in rows if i < len(r) and r[i] is not None), default=4)
            need.append(max(hdr + 1.5, min(longest, 18) + 1.5, 6))
        tot = sum(need)
        widths = [FRAME_W * x / tot for x in need]
    w = widths
    t = LongTable([head, *body], colWidths=w, repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), NAVY), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, SURFACE]),
                           ("GRID", (0, 0), (-1, -1), 0.25, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("LEFTPADDING", (0, 0), (-1, -1), 4)]))
    return t


def chart_rows(ch: ReportChart) -> tuple[list[str], list[list]]:
    spec = ch.chart
    cats = []
    for s in spec.series:
        for p in s.data:
            if str(p.x) not in cats:
                cats.append(str(p.x))
    cols = [spec.x_label] + [s.name for s in spec.series]
    rows = [[c] + [next((p.y for p in s.data if str(p.x) == c), None) for s in spec.series] for c in cats]
    return cols, rows


# ---------------------------------------------------------------------------------------------------- document
class _Anchor(Flowable):
    """Zero-size flowable that creates a named PDF destination (target of the [n] / [Hn] links)."""
    def __init__(self, name: str):
        super().__init__()
        self.name, self.width, self.height = name, 0, 0

    def draw(self):
        self.canv.bookmarkPage(self.name)


class _Doc(BaseDocTemplate):
    def afterFlowable(self, fl):
        if isinstance(fl, Paragraph) and fl.style.name == "H1":
            self.notify("TOCEntry", (0, fl.getPlainText(), self.page))


def _decorate(canv, meta: dict, total: int) -> None:
    pg = canv.getPageNumber()
    canv.saveState()
    canv.setFont("DejaVu", 7.5)
    canv.setFillColor(MUTED)
    if pg > 1:
        canv.setStrokeColor(TEAL)
        canv.setLineWidth(1.2)
        canv.line(MARGIN, PAGE_H - 1.3 * cm, PAGE_W - MARGIN, PAGE_H - 1.3 * cm)
        canv.drawString(MARGIN, PAGE_H - 1.1 * cm, meta.get("title", "")[:95])
    canv.setStrokeColor(LINE)
    canv.setLineWidth(0.5)
    canv.line(MARGIN, 1.5 * cm, PAGE_W - MARGIN, 1.5 * cm)
    canv.drawString(MARGIN, 1.0 * cm, f"{meta.get('brand', '')} · {meta.get('tagline', '')}")
    canv.drawCentredString(PAGE_W / 2, 1.0 * cm, "Sintetik demo məlumatı")
    canv.drawRightString(PAGE_W - MARGIN, 1.0 * cm, f"Səhifə {pg} / {total}")
    canv.restoreState()


def render_pdf(doc: ReportDocument, out: Path, brand: dict, prepared_for: str = "") -> dict:
    """Two passes: the first counts pages, the second renders with the real total. (A deferred-page canvas would break the
    internal links, because every destination would be registered on the first page.)"""
    import os
    import tempfile
    t0 = time.perf_counter()
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".pdf", dir=out.parent)
    os.close(fd)
    try:
        pages = _render(doc, Path(tmp), brand, prepared_for, 0)
        _render(doc, out, brand, prepared_for, pages)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return {"bytes": out.stat().st_size, "render_ms": round((time.perf_counter() - t0) * 1000, 1), "pages": pages}


def _render(doc: ReportDocument, out: Path, brand: dict, prepared_for: str, total: int) -> int:
    register_fonts()
    st = styles()
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    story: list = []
    tag = f"{brand.get('tagline', '')}"

    # ---- cover band + meta
    cover = Table([[Paragraph(escape(brand.get("name", "")), st["title"])], [Paragraph(escape(tag), st["tag"])], [Spacer(1, 6)],
                   [Paragraph(escape(doc.title), ParagraphStyle("T2", parent=st["title"], fontSize=17, leading=21))],
                   [Paragraph(escape(doc.subtitle), st["sub"])]], colWidths=[FRAME_W])
    cover.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), NAVY), ("LEFTPADDING", (0, 0), (-1, -1), 14), ("RIGHTPADDING", (0, 0), (-1, -1), 14),
                               ("TOPPADDING", (0, 0), (0, 0), 14), ("BOTTOMPADDING", (0, -1), (-1, -1), 14), ("LINEBELOW", (0, -1), (-1, -1), 3, TEAL)]))
    story += [cover, Spacer(1, 10)]
    created = datetime.fromtimestamp(doc.created_at).strftime("%d.%m.%Y %H:%M")
    p = doc.scope["period"]
    meta_rows = [["Hesabat dövrü", f"{p['date_from']} – {p['date_to']}" + (" (defolt dövr)" if p.get("defaulted") else "")],
                 ["Əhatə", ", ".join(doc.scope["lines"]) if isinstance(doc.scope["lines"], list) else str(doc.scope["lines"])],
                 ["Yaradılma tarixi", created], ["Hazırlayan", prepared_for or "—"], ["Sorğu", doc.request[:300]]]
    mt = Table([[Paragraph(f"<b>{escape(a)}</b>", st["cell"]), Paragraph(escape(b), st["cell"])] for a, b in meta_rows], colWidths=[3.6 * cm, FRAME_W - 3.6 * cm])
    mt.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, LINE), ("BACKGROUND", (0, 0), (0, -1), SURFACE), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [mt, Spacer(1, 6), Paragraph("Bu hesabat <b>sintetik demo məlumatlarına</b> əsaslanır; real müəssisə sənədi deyil. "
                                          "Faktiki iddialar [n] sənəd sübutuna, rəqəmlər [Hn] hesablamaya istinad edir. Tövsiyələr müəyyən edilmiş fakt deyil.", st["warn"])]
    if not doc.generation.get("narrative_available"):
        story.append(Paragraph("<b>Diqqət:</b> bu hesabat üçün süni intellekt şərhi əlçatan olmadı. Aşağıda yalnız hesablanmış göstəricilər, qrafiklər və cədvəllər verilir.", st["warn"]))

    # ---- contents
    n_top = 2 + len(doc.sections) + 3
    toc = None
    if n_top >= 6:
        toc = TableOfContents()
        toc.levelStyles = [ParagraphStyle("TOC0", parent=st["body"], fontSize=9.5, leading=15, leftIndent=6)]
        toc.dotsMinLevel = 0
        story += [Paragraph("Mündəricat", ParagraphStyle("TocTitle", parent=st["h1"])), toc, CondPageBreak(8 * cm)]

    def h1(text: str):
        story.extend([CondPageBreak(4 * cm), Paragraph(escape(text), st["h1"])])

    def blocks_flow(blocks: list[AnswerBlock]):
        i = 0
        while i < len(blocks):
            g = blocks[i].group
            grp = []
            while i < len(blocks) and blocks[i].group == g:
                grp.append(blocks[i]); i += 1
            if grp[0].kind == "bullet" or all(b.kind == "bullet" for b in grp):
                story.append(ListFlowable([ListItem(Paragraph(block_markup(b), st["body"]), leftIndent=12) for b in grp], bulletType="bullet", bulletFontSize=7, bulletFontName="DejaVu", leftIndent=12))
            elif grp[0].kind == "note":
                story.append(Paragraph(" ".join(block_markup(b) for b in grp), st["small"]))
            elif grp[0].kind == "heading":
                story.append(Paragraph(" ".join(block_markup(b) for b in grp), st["h2"]))
            else:
                story.append(Paragraph(" ".join(block_markup(b) for b in grp), st["body"]))

    chart_by_ref = {c.calc_ref: c for c in doc.charts}
    table_by_ref = {t.calc_ref: t for t in doc.tables}
    calc_by_ref = {c.ref_id: c for c in doc.calculations}

    # ---- executive summary + KPIs
    h1("İcraçı xülasə")
    blocks_flow(doc.executive_summary) if doc.executive_summary else story.append(Paragraph("Xülasə mətni yaradılmayıb.", st["small"]))
    if doc.kpis:
        story.append(Paragraph("Əsas göstəricilər", st["h2"]))
        cells = []
        for k in doc.kpis:
            val = fmt_num(k.value) + (f" {k.unit}" if k.unit else "")
            lab = (f"{k.group} · " if k.group else "") + k.label
            cells.append([Paragraph(escape(val), st["kpi_v"]), Paragraph(escape(lab) + f' <a href="#calc_{k.calc_ref}" color="#244B68">[{k.calc_ref}]</a>', st["kpi_l"])])
        cols = 3
        grid = [[cells[i + j] if i + j < len(cells) else "" for j in range(cols)] for i in range(0, len(cells), cols)]
        kt = Table(grid, colWidths=[FRAME_W / cols] * cols)
        kt.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.25, LINE), ("INNERGRID", (0, 0), (-1, -1), 0.25, LINE), ("BACKGROUND", (0, 0), (-1, -1), SURFACE),
                                ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story += [kt, Spacer(1, 6)]

    # ---- sections
    for s in doc.sections:
        h1(s.title)
        if s.kind == "recommendations":
            story.append(Paragraph("Aşağıdakılar tövsiyədir və müəyyən edilmiş fakt deyil.", st["small"]))
        if s.blocks:
            blocks_flow(s.blocks)
        elif s.kind == "incidents":
            story.append(Paragraph("Seçilmiş hadisələr üçün şərh mətni yaradılmayıb.", st["small"]))
        for r in s.chart_refs:
            ch = chart_by_ref[r]
            story.append(KeepTogether([Paragraph(f"<b>{escape(ch.chart.title)}</b> <a href=\"#calc_{r}\" color=\"#244B68\">[{r}]</a>", st["body"]), make_chart(ch),
                                       Paragraph(escape(ch.caption), st["small"])]))
        for r in s.table_refs:
            t = table_by_ref[r]
            story += [Paragraph(f"{escape(t.title)} — cədvəl <a href=\"#calc_{r}\" color=\"#244B68\">[{r}]</a>", st["h2"]), data_table(t.columns, t.rows, st)]
            if t.note:
                story.append(Paragraph(escape(t.note), st["small"]))
            story.append(Spacer(1, 6))

    h1("Məhdudiyyətlər və fərziyyələr")
    story.append(ListFlowable([ListItem(Paragraph(escape(x), st["body"]), leftIndent=12) for x in doc.limitations], bulletType="bullet", bulletFontSize=7, bulletFontName="DejaVu", leftIndent=12))

    # ---- appendix: chart data (so every plotted value is also readable text)
    line_charts = [c for c in doc.charts if c.chart.type == "line"]
    if line_charts:
        h1("Əlavə A. Qrafik məlumatları")
        for ch in line_charts:
            cols, rows = chart_rows(ch)
            story += [Paragraph(f"{escape(ch.chart.title)} <a href=\"#calc_{ch.calc_ref}\" color=\"#244B68\">[{ch.calc_ref}]</a>", st["h2"]),
                      data_table(cols, rows, st), Spacer(1, 6)]

    # ---- calculations
    h1("Hesablamalar və metodologiya")
    for c in doc.calculations:
        lines = c.filters.get("lines") or []
        sql = "; ".join(f"{k}: {v}" for k, v in c.sql_templates.items())[:500]
        story += [_Anchor(f"calc_{c.ref_id}"),
                  Paragraph(f"<b>[{c.ref_id}] {escape(c.title)}</b>", st["ref"]),
                  Paragraph(escape(c.definition), st["ref"]),
                  Paragraph(f"Dövr: {c.period['date_from']} – {c.period['date_to']}" + (" (defolt)" if c.period.get("defaulted") else "")
                            + f" · Xətt filtri: {', '.join(lines) if lines else 'yoxdur'} · Mənbə: {escape(c.source['database'])} ({escape(', '.join(c.source['tables']))}) · Sətir sayı: {c.row_count}", st["small"]),
                  Paragraph("SQL şablonu (yalnız oxu, parametrli): " + escape(sql), st["small"])]
        for cv in [*c.assumptions, *c.caveats][:3]:
            story.append(Paragraph("• " + escape(cv), st["small"]))
        story.append(Spacer(1, 4))

    # ---- document references (verbatim excerpts only)
    h1("Sənəd istinadları")
    if not doc.citations:
        story.append(Paragraph("Bu hesabatda sənəd sübutuna istinad edilməyib.", st["small"]))
    for c in doc.citations:
        rel = {"confirmed_technical_record": "təsdiqlənmiş texniki qeyd", "operator_observation_preliminary": "operatorun ilkin müşahidəsi"}.get(c.reliability or "", "")
        story += [_Anchor(f"ref_{c.citation_id}"),
                  Paragraph(f"<b>[{c.citation_id}]</b> {escape(c.source_file)} · səh. {c.page_number} · qeyd: {escape(c.record_id or '—')} · {escape(c.department)} · {c.date}"
                            + (f" · {rel}" if rel else ""), st["ref"]),
                  Paragraph("“" + escape(c.evidence_text) + "”", st["quote"])]
    story.append(Paragraph("Sitatlar sənəd mətnindən verbatim götürülüb; cədvəl sətirlərindən qurulmuş mətnlər sitat kimi göstərilmir. Mənbə PDF-lərə yalnız səlahiyyətli, daxil olmuş istifadəçi tətbiq daxilində baxa bilər.", st["small"]))

    pdoc = _Doc(str(out), pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN + 0.2 * cm, bottomMargin=MARGIN,
                title=doc.title, author=brand.get("name", ""), subject=doc.subtitle, creator=f"{brand.get('name', '')} report engine")
    meta = {"title": doc.title, "brand": brand.get("name", ""), "tagline": tag}
    pdoc.addPageTemplates([PageTemplate(id="p", frames=[Frame(MARGIN, 1.9 * cm, FRAME_W, PAGE_H - 1.9 * cm - MARGIN - 0.2 * cm, id="f", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)],
                                        onPage=lambda c, d: _decorate(c, meta, total))])
    pdoc.multiBuild(story)
    return pdoc.page
