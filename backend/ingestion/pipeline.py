"""Full ingestion: PDFs -> pages/elements/chunks/evidence, persisted as UTF-8 JSONL.

Outputs (inside the chosen output directory only):
  parsed_pages.jsonl, parsed_elements.jsonl, retrieval_chunks.jsonl, evidence_index.jsonl,
  ingestion_manifest.json (input fingerprints, params, output hashes), ingestion_report.json
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pymupdf

from backend.ingestion import chunking
from backend.ingestion.ids import (RECORD_ID_RE, find_entities, find_record_ids, norm, sha256_file,
                                   stable_id, unique)
from backend.ingestion.page_parser import ParsedPage, parse_page_layout
from backend.ingestion.table_text import row_sentence, row_to_dict
from backend.parsing.citations import verify_span
from backend.parsing.dataset import (Dataset, DatasetError, load_page_index, load_source_spans,
                                     split_roles)
from backend.schemas import ElementType, Provenance

logger = logging.getLogger(__name__)

PIPELINE_VERSION = "2.0.0"
OUTPUT_FILES = ["parsed_pages.jsonl", "parsed_elements.jsonl", "retrieval_chunks.jsonl",
                "evidence_index.jsonl"]
MANIFEST = "ingestion_manifest.json"
REPORT = "ingestion_report.json"
PARAMS = {"max_tokens": chunking.MAX_TOKENS, "chars_per_token": chunking.CHARS_PER_TOKEN,
          "paragraph_gap_factor": 1.5}


@dataclass
class IngestResult:
    out_dir: Path
    report: dict
    skipped: bool = False


# ----------------------------------------------------------------------------- helpers
def _date_dmy(iso: str | None) -> str:
    return ".".join(reversed(iso.split("-"))) if iso else ""


def _context_prefix(meta: dict, pp: ParsedPage, sec_no, sec_title, sec_note) -> str:
    head = " — ".join(x for x in (pp.page_label, pp.title) if x)
    sec = " ".join(x for x in (sec_no, sec_title) if x)
    if sec_note:
        sec += f" ({sec_note})"
    return f"{head} · {meta.get('department')} · {_date_dmy(meta.get('date'))}\n{sec}".strip()


def _fingerprint(ds: Dataset) -> dict:
    inputs = {p.name: {"sha256": sha256_file(p), "bytes": p.stat().st_size} for p in ds.pdfs}
    for label, p in (("source_spans", ds.source_spans_path), ("page_index", ds.page_index_path)):
        if p:
            inputs[p.name] = {"sha256": sha256_file(p), "bytes": p.stat().st_size}
    return {"pipeline_version": PIPELINE_VERSION, "pymupdf": pymupdf.__version__,
            "params": PARAMS, "inputs": inputs}


def _jsonl(path: Path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=False) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def load_outputs(out_dir: Path) -> dict[str, list[dict]]:
    """Reload persisted artefacts without touching any PDF."""
    out_dir = Path(out_dir)
    missing = [n for n in OUTPUT_FILES if not (out_dir / n).is_file()]
    if missing:
        raise DatasetError(f"Missing ingestion outputs in {out_dir}: {missing}")
    return {n.removesuffix(".jsonl"): read_jsonl(out_dir / n) for n in OUTPUT_FILES}


# ----------------------------------------------------------------------------- main
def ingest(ds: Dataset, out_dir: Path, rebuild: bool = False) -> IngestResult:
    out_dir = Path(out_dir)
    if ds.source_spans_path is None or ds.page_index_path is None:
        raise DatasetError("source_spans.jsonl and document_page_index.csv are required")
    t0 = time.time()
    fp = _fingerprint(ds)

    manifest_path = out_dir / MANIFEST
    if not rebuild and manifest_path.is_file():
        old = json.loads(manifest_path.read_text("utf-8"))
        same_inputs = {k: old.get(k) for k in ("pipeline_version", "pymupdf", "params", "inputs")} == fp
        outputs_ok = all(
            (out_dir / n).is_file() and sha256_file(out_dir / n) == old["outputs"].get(n, {}).get("sha256")
            for n in OUTPUT_FILES)
        if same_inputs and outputs_ok:
            report = json.loads((out_dir / REPORT).read_text("utf-8"))
            return IngestResult(out_dir, report, skipped=True)

    page_index = load_page_index(ds.page_index_path)
    spans = load_source_spans(ds.source_spans_path)

    pages_out, elements_out, chunks_out = [], [], []
    errors: list[dict] = []
    stats = Counter()

    # ---- evidence records (original fields preserved verbatim) ----
    evidence: list[dict] = []
    seen_ev: Counter = Counter()
    for s in spans:
        base = stable_id("ev", s["source_file"], s["page_number"], s["record_id"], s["evidence_text"],
                         json.dumps(s["highlight_rects"]))
        seen_ev[base] += 1
        eid = base if seen_ev[base] == 1 else f"{base}-{seen_ev[base]}"
        evidence.append({
            "evidence_id": eid,
            "source_file": s["source_file"], "page_number": s["page_number"],
            "date": s["date"], "department": s["department"], "record_id": s["record_id"],
            "evidence_text": s["evidence_text"],
            "access_roles": split_roles(s["access_roles"]),
            "highlight_rects": s["highlight_rects"],
            "provenance": Provenance.VERBATIM_TEXT.value,
            "element_ids": [], "chunk_ids": [], "link_status": "unlinked",
            "anchor_status": "original", "resolved_highlight_rects": s["highlight_rects"],
            "pdf_verified": False, "verification_problems": [],
        })
    stats["duplicate_evidence_spans"] = sum(v - 1 for v in seen_ev.values() if v > 1)
    ev_by_page: dict[tuple[str, int], list[dict]] = {}
    for e in evidence:
        ev_by_page.setdefault((e["source_file"], e["page_number"]), []).append(e)
    ev_by_id = {e["evidence_id"]: e for e in evidence}
    raw_by_ev = dict(zip((e["evidence_id"] for e in evidence), spans))

    # ---- per PDF / page ----
    known_files = {p.name for p in ds.pdfs}
    for e in evidence:
        if e["source_file"] not in known_files:
            errors.append({"where": "evidence", "evidence_id": e["evidence_id"],
                           "error": f"unknown source_file {e['source_file']}"})

    for pdf in ds.pdfs:
        try:
            doc = pymupdf.open(pdf)
        except Exception as ex:
            errors.append({"where": pdf.name, "error": f"cannot open: {ex}"})
            continue
        with doc:
            for pno in range(1, doc.page_count + 1):
                key = (pdf.name, pno)
                meta = page_index.get(key)
                if meta is None:
                    errors.append({"where": f"{pdf.name}:{pno}", "error": "page missing in page index"})
                    meta = {}
                try:
                    _process_page(doc, pdf.name, pno, meta, ev_by_page.get(key, []), raw_by_ev,
                                  pages_out, elements_out, chunks_out, stats)
                except Exception as ex:  # reported, never silently skipped
                    logger.exception("page failed")
                    errors.append({"where": f"{pdf.name}:{pno}", "error": f"{type(ex).__name__}: {ex}"})
                    stats["pages_failed"] += 1

            # citation verification against the original PDF (Stage 1 verifier)
            for e in evidence:
                if e["source_file"] == pdf.name:
                    r = verify_span(raw_by_ev[e["evidence_id"]], pdf, doc)
                    e["pdf_verified"] = r.ok
                    e["verification_problems"] = r.problems

    # ---- dedupe identical chunks (same id = same content on the same page) ----
    uniq: dict[str, dict] = {}
    for c in chunks_out:
        if c["chunk_id"] in uniq:
            stats["duplicate_chunks_removed"] += 1
        else:
            uniq[c["chunk_id"]] = c
    chunks_out = list(uniq.values())
    for c in chunks_out:
        for ev_id in c["evidence_refs"]:
            ev_by_id[ev_id]["chunk_ids"].append(c["chunk_id"])

    # ---- write outputs atomically-ish: temp files in out_dir, then os.replace ----
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {"parsed_pages.jsonl": pages_out, "parsed_elements.jsonl": elements_out,
               "retrieval_chunks.jsonl": chunks_out, "evidence_index.jsonl": evidence}
    tmp = Path(tempfile.mkdtemp(prefix=".ingest-", dir=out_dir))
    try:
        for name, rows in payload.items():
            _jsonl(tmp / name, rows)
        outputs = {n: {"sha256": sha256_file(tmp / n), "bytes": (tmp / n).stat().st_size,
                       "records": len(payload[n])} for n in OUTPUT_FILES}
        report = _build_report(ds, pages_out, elements_out, chunks_out, evidence, errors, stats,
                               outputs, time.time() - t0)
        (tmp / REPORT).write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
        manifest = {**fp, "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "dataset_dir": str(ds.root), "outputs": outputs}
        (tmp / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8")
        for name in [*OUTPUT_FILES, REPORT, MANIFEST]:
            os.replace(tmp / name, out_dir / name)
    finally:
        for p in tmp.glob("*"):
            p.unlink()
        tmp.rmdir()
    report["output_files"] = {n: outputs[n]["bytes"] for n in OUTPUT_FILES}
    return IngestResult(out_dir, report)


def _process_page(doc, source_file, pno, meta, page_evidence, raw_by_ev,
                  pages_out, elements_out, chunks_out, stats) -> None:
    page = doc[pno - 1]
    pp = parse_page_layout(page, para_gap=PARAMS["paragraph_gap_factor"])
    common = {
        "source_file": source_file, "page_number": pno,
        "department": meta.get("department") or None, "date": meta.get("date") or None,
        "access_roles": split_roles(meta.get("access_roles")),
    }
    page_elements: list[dict] = []

    # ---- paragraphs (verbatim) + evidence linking by geometry ----
    para_elems = []
    for i, p in enumerate(pp.paragraphs):
        eid = stable_id("el", source_file, pno, "text", p.bbox, norm(p.text))
        para_elems.append({"el": eid, "p": p, "ev": []})
    for e in page_evidence:
        rects = [pymupdf.Rect(r) for r in e["highlight_rects"]]
        hits = []
        for pe in para_elems:
            box = pymupdf.Rect(pe["p"].bbox) + (-1, -1, 1, 1)
            if any(box.contains(pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)) for r in rects):
                hits.append(pe)
        text_ok = bool(hits) and any(norm(e["evidence_text"]) in norm(h["p"].text) for h in hits)
        e["_hits"] = hits if text_ok else []
        e["link_status"] = ("linked" if len(e["_hits"]) == 1 else
                            "linked_multi_paragraph" if e["_hits"] else "unlinked")
        e["anchor_status"] = "original"
        e["resolved_highlight_rects"] = e["highlight_rects"]
    ev_text = {e["evidence_id"]: e for e in page_evidence}

    # --- record ids: established (leading id / unambiguous span) vs inferred (layout continuation) ---
    prev = None
    for pe in para_elems:
        p = pe["p"]
        span_ids = unique(e["record_id"] for e in page_evidence if pe in e["_hits"])
        if p.leading_id:
            own = [p.leading_id]
        elif len(span_ids) == 1:
            own = span_ids
        else:
            own = []  # no span, or ambiguous (several records claim this identical text)
        inferred: list[str] = []
        if not own and prev is not None and prev["p"].section_no == p.section_no and prev["own"]:
            cand = prev["own"][0]
            if not span_ids or cand in span_ids:
                inferred = [cand]
        pe["own"], pe["inferred"] = tuple(own), tuple(inferred)
        pe["ev"] = []
        prev = pe if own else None  # only an established owner can lend its id to the next paragraph

    # --- assign evidence to paragraphs; relocate anchors whose record id contradicts their location ---
    for e in page_evidence:
        hits = e["_hits"]
        consistent = [h for h in hits if e["record_id"] in (*h["own"], *h["inferred"])]
        if consistent or not hits:
            targets = consistent
            if consistent and len(consistent) < len(hits):
                # identical text under several records: the source rects cover every occurrence;
                # narrow the usable rects to this record's own paragraph(s). Originals stay untouched.
                boxes = [pymupdf.Rect(h["p"].bbox) + (-1, -1, 1, 1) for h in consistent]
                e["resolved_highlight_rects"] = [
                    r for r in e["highlight_rects"]
                    if any(b.contains(pymupdf.Point((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)) for b in boxes)]
                e["anchor_status"] = "narrowed"
                stats["evidence_narrowed"] += 1
        else:
            # same text, different record: the source coordinates point at an identical paragraph of
            # another record. Keep original rects; resolve to the matching paragraph separately.
            targets = []
            for h in para_elems:
                if e["record_id"] in (*h["own"], *h["inferred"]) and norm(e["evidence_text"]) in norm(h["p"].text):
                    targets = [h]
                    break
            if targets:
                found = page.search_for(e["evidence_text"], clip=pymupdf.Rect(targets[0]["p"].bbox) + (-1, -1, 1, 1))
                e["resolved_highlight_rects"] = [[round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2)]
                                                 for r in found]
                e["anchor_status"] = "relocated" if found else "conflict_unresolved"
                stats["evidence_relocated"] += int(bool(found))
            else:
                e["anchor_status"] = "conflict_unresolved"
                targets = hits
        for h in targets:
            h["ev"].append(e["evidence_id"])
            e["element_ids"].append(h["el"])
        e.pop("_hits")

    for ordinal, pe in enumerate(para_elems):
        p = pe["p"]
        own = list(pe["own"])
        mentioned = [r for r in find_record_ids(p.text) if r not in own and r not in pe["inferred"]]
        stats["paragraphs_with_inferred_record"] += int(bool(pe["inferred"]))
        stats["paragraphs_without_record"] += int(not own and not pe["inferred"])
        el = {
            **common, "element_id": pe["el"], "element_type": ElementType.TEXT.value,
            "text": p.text, "bounding_box": list(p.bbox), "record_id": own[0] if own else None,
            "record_ids": own, "provenance": Provenance.VERBATIM_TEXT.value,
            "metadata": {"role": "paragraph", "ordinal": ordinal, "section_no": p.section_no,
                         "section_title": p.section_title, "section_note": p.section_note,
                         "leading_record_id": p.leading_id, "inferred_record_ids": list(pe["inferred"]),
                         "mentioned_record_ids": mentioned,
                         "entities": find_entities(p.text), "line_bboxes": [list(b) for b in p.line_bboxes],
                         "evidence_ids": pe["ev"]},
        }
        page_elements.append(el)
        pe["el_dict"] = el
        stats["text_blocks"] += 1

    # ---- tables (structured) ----
    table_elems = []
    for t in pp.tables:
        stats["tables"] += 1
        row_dicts = []
        for ri, (row, rbb, cbb) in enumerate(zip(t.rows, t.row_bboxes, t.cell_bboxes)):
            row_dicts.append({"row_index": ri, "values": row_to_dict(t.headers, row),
                              "bbox": list(rbb), "cell_bboxes": [list(c) if c else None for c in cbb]})
        stats["table_rows"] += len(t.rows)
        eid = stable_id("el", source_file, pno, "table", t.bbox, norm(" ".join(t.headers + sum(t.rows, []))))
        el = {
            **common, "element_id": eid, "element_type": ElementType.TABLE.value,
            "text": "\n".join(" | ".join(r) for r in [t.headers, *t.rows]),
            "bounding_box": list(t.bbox), "record_id": None, "record_ids": [],
            "provenance": Provenance.STRUCTURED_TABLE.value,
            "metadata": {"role": "table", "table_index": t.index, "headers": t.headers,
                         "rows": row_dicts, "section_no": t.section_no,
                         "section_title": t.section_title, "section_note": t.section_note},
        }
        page_elements.append(el)
        table_elems.append((t, el))
    stats["table_lines_not_reindexed"] += pp.table_lines_removed
    stats["duplicate_elements_removed"] += pp.table_lines_removed

    # ---- KPI cards (reconstructed) ----
    kpi_el = None
    if pp.kpis:
        text = "; ".join(f"{lab}: {val}" for lab, val, _ in pp.kpis)
        eid = stable_id("el", source_file, pno, "kpi", text)
        kpi_el = {
            **common, "element_id": eid, "element_type": ElementType.TEXT.value, "text": text,
            "bounding_box": list(min((b for _, _, b in pp.kpis), key=lambda b: b[0])[:2]
                                 + max((b for _, _, b in pp.kpis), key=lambda b: b[2])[2:3]
                                 + max((b for _, _, b in pp.kpis), key=lambda b: b[3])[3:4]),
            "record_id": None, "record_ids": [], "provenance": Provenance.RECONSTRUCTED_TEXT.value,
            "metadata": {"role": "kpi_cards", "cards": [{"label": a, "value": b, "bbox": list(c)}
                                                         for a, b, c in pp.kpis]},
        }
        page_elements.append(kpi_el)

    # ---- chunks: prose ----
    page_chunks = []
    ctx = lambda sn, st, nt: _context_prefix({**common}, pp, sn, st, nt)  # noqa: E731
    by_section: dict[str | None, list[dict]] = {}
    for pe in para_elems:
        by_section.setdefault(pe["p"].section_no, []).append(pe)
    for sec_no, pes in by_section.items():
        units = [chunking.ParaUnit(pe["el"], pe["p"].text, pe["own"] + pe["inferred"]) for pe in pes]
        by_el = {pe["el"]: pe for pe in pes}
        for group in chunking.group_paragraphs(units):
            for piece in chunking.split_oversized(group):
                text = "\n".join(t for _, t in piece)
                el_ids = unique(i for i, _ in piece)
                evs: list[str] = []
                for i in el_ids:
                    for evid in by_el[i]["ev"]:
                        if norm(ev_text[evid]["evidence_text"]) in norm(text) and evid not in evs:
                            evs.append(evid)
                first = by_el[el_ids[0]]["p"]
                own = unique(r for i in el_ids for r in by_el[i]["own"])
                inf = [r for r in unique(r for i in el_ids for r in by_el[i]["inferred"]) if r not in own]
                mention = [r for r in find_record_ids(text) if r not in own and r not in inf]
                page_chunks.append(_chunk(
                    common, pp, "prose", text, ctx(first.section_no, first.section_title, first.section_note),
                    el_ids, [ElementType.TEXT.value], [Provenance.VERBATIM_TEXT.value], own, mention,
                    evs, [], [{"page": pno, "bbox": list(by_el[i]["p"].bbox)} for i in el_ids],
                    first.section_no, first.section_title, first.section_note, inf))

    # ---- chunks: table rows ----
    for t, el in table_elems:
        for rd, row in zip(el["metadata"]["rows"], t.rows):
            sentence, known = row_sentence(t.headers, row)
            first_cell = row[0]
            own = [first_cell] if RECORD_ID_RE.fullmatch(first_cell) else []
            mention = [r for r in find_record_ids(" ".join(row)) if r not in own]
            related = [e["evidence_id"] for e in page_evidence if own and e["record_id"] == own[0]]
            c = _chunk(common, pp, "table_row", sentence,
                       ctx(t.section_no, t.section_title, t.section_note), [el["element_id"]],
                       [ElementType.TABLE.value], [Provenance.RECONSTRUCTED_TEXT.value], own, mention,
                       [], related, [{"page": pno, "bbox": rd["bbox"]}],
                       t.section_no, t.section_title, t.section_note)
            c["table"] = {"table_index": t.index, "row_index": rd["row_index"], "headers": t.headers,
                          "source_cells": row, "values": rd["values"], "cell_bboxes": rd["cell_bboxes"],
                          "template_used": known}
            c["entities"] = find_entities(" ".join(row))
            page_chunks.append(c)

    # ---- chunk: KPI summary ----
    if kpi_el:
        page_chunks.append(_chunk(
            common, pp, "kpi_summary", kpi_el["text"], _context_prefix(common, pp, None, "Göstərici kartları", None),
            [kpi_el["element_id"]], [ElementType.TEXT.value], [Provenance.RECONSTRUCTED_TEXT.value],
            [], [], [], [], [{"page": pno, "bbox": kpi_el["bounding_box"]}], None, "Göstərici kartları", None))

    stats["chunks_generated"] += len(page_chunks)
    chunks_out.extend(page_chunks)
    elements_out.extend(page_elements)
    empty = not pp.paragraphs and not pp.tables
    stats["empty_pages"] += int(empty)
    stats["pages_processed"] += 1
    stats["unclassified_lines"] += len(pp.unclassified)
    pages_out.append({
        **common, "document_id": meta.get("document_id"),
        "original_page_number": int(meta["original_page_number"]) if meta.get("original_page_number") else None,
        "page_label": pp.page_label, "title": pp.title, "printed_date": pp.printed_date,
        "printed_page": pp.printed_page, "width": round(pp.width, 2), "height": round(pp.height, 2),
        "char_count": pp.char_count, "empty": empty,
        "index_record_ids": [r for r in (meta.get("record_ids") or "").split(";") if r],
        "sections": [{"number": s.number, "title": s.title, "note": s.note} for s in pp.sections],
        "counts": {"paragraphs": len(pp.paragraphs), "tables": len(pp.tables),
                   "table_rows": sum(len(t.rows) for t in pp.tables), "kpi_cards": len(pp.kpis),
                   "table_lines_not_reindexed": pp.table_lines_removed},
        "unclassified_lines": pp.unclassified,
        "element_ids": [e["element_id"] for e in page_elements],
        "chunk_ids": [c["chunk_id"] for c in page_chunks],
    })


def _chunk(common, pp, kind, text, prefix, el_ids, el_types, provenance, own, mention, evs, related,
           bboxes, sec_no, sec_title, sec_note, inferred=()) -> dict:
    cid = stable_id("ch", common["source_file"], common["page_number"], kind, norm(text))
    return {
        "chunk_id": cid, "chunk_type": kind,
        "source_file": common["source_file"], "page_number": common["page_number"],
        "department": common["department"], "date": common["date"],
        "section_no": sec_no, "section_title": sec_title, "section_note": sec_note,
        "text": text, "contextual_text": f"{prefix}\n{text}",
        "est_tokens": chunking.est_tokens(text),
        "element_ids": el_ids, "element_types": el_types, "provenance": provenance,
        "record_ids": list(own), "inferred_record_ids": list(inferred),
        "mentioned_record_ids": mention,
        "entities": find_entities(text),
        "access_roles": common["access_roles"],
        "evidence_refs": evs, "related_evidence_refs": related,
        "source_bboxes": bboxes,
    }


def _build_report(ds, pages, elements, chunks, evidence, errors, stats, outputs, elapsed) -> dict:
    n_ev = len(evidence)
    linked = sum(e["link_status"] != "unlinked" for e in evidence)
    return {
        "dataset_dir": str(ds.root),
        "pipeline_version": PIPELINE_VERSION,
        "processed_pdfs": len({p["source_file"] for p in pages}),
        "processed_pages": len(pages),
        "text_blocks": stats["text_blocks"],
        "tables": stats["tables"],
        "structured_table_rows": stats["table_rows"],
        "chunks": len(chunks),
        "chunks_by_type": dict(Counter(c["chunk_type"] for c in chunks)),
        "evidence_spans_total": n_ev,
        "evidence_spans_linked": linked,
        "evidence_spans_missing": n_ev - linked,
        "evidence_linked_multi_paragraph": sum(e["link_status"] == "linked_multi_paragraph" for e in evidence),
        "evidence_spans_pdf_verified": sum(e["pdf_verified"] for e in evidence),
        "evidence_spans_narrowed_to_own_paragraph": stats["evidence_narrowed"],
        "evidence_spans_relocated": stats["evidence_relocated"],
        "evidence_spans_conflict_unresolved": sum(e["anchor_status"] == "conflict_unresolved" for e in evidence),
        "paragraphs_with_inferred_record": stats["paragraphs_with_inferred_record"],
        "paragraphs_without_record": stats["paragraphs_without_record"],
        "duplicate_evidence_spans_in_source": stats["duplicate_evidence_spans"],
        "duplicate_elements_removed": stats["duplicate_elements_removed"],
        "duplicate_chunks_removed": stats["duplicate_chunks_removed"],
        "parsing_errors": len(errors),
        "errors": errors,
        "empty_pages": stats["empty_pages"],
        "unclassified_lines": stats["unclassified_lines"],
        "processing_seconds": round(elapsed, 2),
        "output_bytes": {n: o["bytes"] for n, o in outputs.items()},
    }
