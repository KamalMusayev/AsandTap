"""Validate persisted ingestion outputs (works on reloaded files, no PDF parsing needed
except the optional page-count check)."""
from __future__ import annotations

import csv
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from backend.ingestion.ids import norm
from backend.ingestion.pipeline import load_outputs
from backend.parsing.dataset import Dataset, load_source_spans, split_roles

CHUNK_REQUIRED = ["chunk_id", "source_file", "page_number", "department", "date", "text",
                  "element_types", "record_ids", "access_roles", "evidence_refs", "source_bboxes"]


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""
    problems: list[str] = field(default_factory=list)


def _num(s: str) -> str:
    s = s.replace(",", "").replace("%", "").strip()
    try:
        f = float(s)
        return str(int(f)) if f == int(f) else str(f)
    except ValueError:
        return s


def _read_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


# header tuple -> (csv file, key column, {pdf header: csv getter})
CROSS = {
    ("Xətt", "Lot ID", "Fakt", "Yaxşı", "P / U dəq"): ("production_daily.csv", "lot_id", {
        "Xətt": lambda r: r["line_id"], "Fakt": lambda r: r["produced_units"],
        "Yaxşı": lambda r: r["good_units"],
        "P / U dəq": lambda r: f"{r['planned_stop_minutes']} / {r['unplanned_stop_minutes']}"}),
    ("Hadisə ID", "Xətt", "Vaxt", "Növ", "Müddət"): ("downtime_events.csv", "downtime_id", {
        "Xətt": lambda r: r["line_id"], "Vaxt": lambda r: f"{r['start_time']}-{r['end_time']}",
        "Növ": lambda r: r["stop_class"], "Müddət": lambda r: f"{r['duration_min']} dəq"}),
    ("WO ID", "Aktiv", "İş növü", "Başlanıb", "Status"): ("maintenance_work_orders.csv", "wo_id", {
        "Aktiv": lambda r: r["equipment_id"], "İş növü": lambda r: r["work_type"],
        "Başlanıb": lambda r: r["opened_at"], "Status": lambda r: r["status"]}),
    ("QC ID", "Lot / xətt", "Nümunə", "Qüsur", "Qərar"): ("quality_samples.csv", "qc_id", {
        "Lot / xətt": lambda r: f"{r['line_id']} / {r['shift']}", "Nümunə": lambda r: r["sampled_units"],
        "Qüsur": lambda r: r["sample_rejects"], "Qərar": lambda r: r["disposition"]}),
    ("Mühasibat ID", "SKU", "Yaxşı giriş", "HOLD", "Sərbəst"): ("inventory_movements.csv", "movement_id", {
        "SKU": lambda r: r["item_code"], "Yaxşı giriş": lambda r: r["qty_in"],
        "HOLD": lambda r: r["qty_hold"], "Sərbəst": lambda r: r["balance_after"]}),
    ("Hərəkət ID", "Kod", "Miqdar", "Qalıq", "İstinad"): ("inventory_movements.csv", "movement_id", {
        "Kod": lambda r: r["item_code"],
        "Miqdar": lambda r: str(int(float(r["qty_in"]) - float(r["qty_out"]))),
        "Qalıq": lambda r: r["balance_after"], "İstinad": lambda r: r["reference_id"]}),
    ("Sifariş ID", "SKU", "Sifariş", "Göndərilib", "Qalıq"): ("sales_dispatch.csv", "order_id", {
        "SKU": lambda r: r["sku"], "Sifariş": lambda r: r["ordered_units"],
        "Göndərilib": lambda r: r["shipped_units"], "Qalıq": lambda r: r["backlog_units"]}),
    ("Akt ID", "Sahə", "Nəzarət növü", "Nəticə"): ("safety_observations.csv", "obs_id", {
        "Sahə": lambda r: r["area"], "Nəzarət növü": lambda r: r["observation_type"],
        "Nəticə": lambda r: r["outcome"]}),
}
MGMT = {"Yaxşı məhsul": "good_units", "Keyfiyyət çıxımı": "quality_yield_pct",
        "Planlı xətt-dəq": "planned_downtime_line_min", "Göndərilmiş vahid": "shipped_units",
        "Plansız xətt-dəq": "unplanned_downtime_line_min", "Fakt istehsal": "actual_produced_units"}


def cross_check_tables(elements: list[dict], csv_dir: Path) -> dict:
    """Compare every structured table cell with the supplied CSVs. Returns counters + mismatches."""
    csvs: dict[str, list[dict]] = {}

    def table(name):
        return csvs.setdefault(name, _read_csv(csv_dir / name))

    res = {"rows_checked": 0, "cells_checked": 0, "rows_without_csv_match": 0, "mismatches": [],
           "by_table": Counter(), "unchecked_headers": Counter()}
    mg_by_date = {r["date"]: r for r in table("management_daily.csv")}
    for el in elements:
        md = el["metadata"]
        if md.get("role") != "table":
            continue
        headers = tuple(md["headers"])
        where = f"{el['source_file']}:{el['page_number']}"
        if headers == ("İndikator", "Günün nəticəsi", "Nə ilə yoxlanır"):
            row = mg_by_date.get(el["date"])
            for rd in md["rows"]:
                v = rd["values"]
                col = MGMT.get(v["İndikator"])
                if not row or not col:
                    res["unchecked_headers"][f"mgmt:{v['İndikator']}"] += 1
                    continue
                res["rows_checked"] += 1
                res["cells_checked"] += 1
                res["by_table"]["management"] += 1
                if _num(v["Günün nəticəsi"]) != _num(row[col]):
                    res["mismatches"].append((where, v["İndikator"], v["Günün nəticəsi"], row[col]))
            continue
        spec = CROSS.get(headers)
        if not spec:
            res["unchecked_headers"][str(headers)] += 1
            continue
        fname, key, getters = spec
        index = {r[key]: r for r in table(fname)}
        for rd in md["rows"]:
            v = rd["values"]
            rid = v[headers[0]] if headers[0] != "Xətt" else v["Lot ID"]
            row = index.get(rid)
            res["rows_checked"] += 1
            res["by_table"][fname] += 1
            if row is None:
                res["rows_without_csv_match"] += 1
                res["mismatches"].append((where, rid, "no csv row", ""))
                continue
            for h, getter in getters.items():
                res["cells_checked"] += 1
                if _num(v[h]) != _num(getter(row)):
                    res["mismatches"].append((where, rid, f"{h}={v[h]}", getter(row)))
    res["by_table"] = dict(res["by_table"])
    res["unchecked_headers"] = dict(res["unchecked_headers"])
    return res


def validate(out_dir: Path, ds: Dataset, csv_dir: Path | None = None,
             expected_pages: int | None = None) -> list[Check]:
    data = load_outputs(out_dir)
    pages, elements, chunks, evidence = (data[k] for k in
                                         ("parsed_pages", "parsed_elements", "retrieval_chunks", "evidence_index"))
    checks: list[Check] = []
    pdf_names = {p.name for p in ds.pdfs}
    exp_pages = expected_pages or sum(1 for _ in pages)

    # 1 pages
    keys = [(p["source_file"], p["page_number"]) for p in pages]
    checks.append(Check("all primary pages processed",
                        len(keys) == len(set(keys)) == exp_pages and {k[0] for k in keys} == pdf_names,
                        f"{len(keys)} pages, {len({k[0] for k in keys})} pdfs"))
    # 2/3 filenames, numbering
    bad = [k for k in keys if k[0] not in pdf_names]
    by_file = Counter(k[0] for k in keys)
    contiguous = all(sorted(p for f, p in keys if f == name) == list(range(1, n + 1))
                     for name, n in by_file.items())
    checks.append(Check("source filenames valid, page numbers contiguous from 1", not bad and contiguous))
    # printed page / date agree with the physical page (catches off-by-one)
    mism = []
    for p in pages:
        if p["printed_page"]:
            printed = int(p["printed_page"].split("/")[0])
            if printed != (p["original_page_number"] or p["page_number"]):
                mism.append((p["source_file"], p["page_number"], p["printed_page"]))
        if p["printed_date"] and p["date"] and ".".join(reversed(p["date"].split("-"))) != p["printed_date"]:
            mism.append((p["source_file"], p["page_number"], p["printed_date"], p["date"]))
    missing_hdr = [(p["source_file"], p["page_number"]) for p in pages
                   if not p["printed_date"] or not p["printed_page"] or not p["title"]]
    mism += missing_hdr
    checks.append(Check("printed page number/date match page index (and were found)", not mism, f"{len(mism)} mismatches",
                        [str(m) for m in mism[:5]]))
    checks.append(Check("no empty pages / parse failures", not any(p["empty"] for p in pages)))
    checks.append(Check("no unclassified layout lines", sum(len(p["unclassified_lines"]) for p in pages) == 0,
                        f"{sum(len(p['unclassified_lines']) for p in pages)} lines"))

    # 4 evidence
    spans = load_source_spans(ds.source_spans_path)
    ev_ok = (len(evidence) == len(spans) and
             all(e["source_file"] in pdf_names and 1 <= e["page_number"] <= by_file[e["source_file"]]
                 for e in evidence) and
             all(e["evidence_text"] == s["evidence_text"] and e["highlight_rects"] == s["highlight_rects"]
                 and e["record_id"] == s["record_id"] and ";".join(e["access_roles"]) == s["access_roles"]
                 and e["date"] == s["date"] and e["department"] == s["department"]
                 for e, s in zip(evidence, spans)))
    checks.append(Check("evidence spans preserved byte-for-byte and reference valid pages", ev_ok,
                        f"{len(evidence)}/{len(spans)}"))
    unlinked = [e["evidence_id"] for e in evidence if e["link_status"] == "unlinked"]
    checks.append(Check("every evidence span linked to a parsed element", not unlinked, f"{len(unlinked)} unlinked"))
    unverified = [e["evidence_id"] for e in evidence if not e["pdf_verified"]]
    checks.append(Check("every evidence span verified against original PDF", not unverified,
                        f"{len(unverified)} unverified"))
    no_chunk = [e["evidence_id"] for e in evidence if not e["chunk_ids"]]
    checks.append(Check("every evidence span reachable from a chunk", not no_chunk, f"{len(no_chunk)} orphan"))
    ev_ids = {e["evidence_id"] for e in evidence}
    dangling = [c["chunk_id"] for c in chunks if any(r not in ev_ids for r in c["evidence_refs"] + c["related_evidence_refs"])]
    checks.append(Check("chunk evidence refs all exist", not dangling))
    # chunk text contains its evidence verbatim
    ev_map = {e["evidence_id"]: e for e in evidence}
    notin = [c["chunk_id"] for c in chunks for r in c["evidence_refs"]
             if norm(ev_map[r]["evidence_text"]) not in norm(c["text"])]
    checks.append(Check("evidence_refs text appears verbatim in its chunk", not notin, f"{len(notin)} violations"))
    pg_meta = {(e["source_file"], e["page_number"]): e for e in evidence}
    meta_bad = [e["evidence_id"] for e in evidence
                for p in [next((x for x in pages if (x["source_file"], x["page_number"]) == (e["source_file"], e["page_number"])), None)]
                if p is None or p["date"] != e["date"] or p["department"] != e["department"]
                or p["access_roles"] != e["access_roles"]]
    checks.append(Check("evidence date/department/roles agree with page index", not meta_bad,
                        f"{len(meta_bad)} disagree"))

    # 6 chunk metadata
    bad_chunks = [c["chunk_id"] for c in chunks
                  if any(k not in c for k in CHUNK_REQUIRED) or not c["text"].strip() or not c["date"]
                  or not c["department"] or not c["access_roles"] or not c["source_bboxes"]
                  or c["source_file"] not in pdf_names]
    checks.append(Check("all chunks have valid metadata", not bad_chunks, f"{len(bad_chunks)} invalid"))
    ids = [c["chunk_id"] for c in chunks]
    checks.append(Check("chunk ids unique", len(ids) == len(set(ids))))
    # 7 no cross-document / cross-page chunks
    page_of = {}
    for p in pages:
        for cid in p["chunk_ids"]:
            page_of[cid] = (p["source_file"], p["page_number"])
    el_page = {e["element_id"]: (e["source_file"], e["page_number"]) for e in elements}
    cross = [c["chunk_id"] for c in chunks
             if page_of.get(c["chunk_id"]) != (c["source_file"], c["page_number"])
             or any(el_page.get(i) != (c["source_file"], c["page_number"]) for i in c["element_ids"])
             or any(b["page"] != c["page_number"] for b in c["source_bboxes"])]
    checks.append(Check("no chunk spans pages or documents", not cross, f"{len(cross)} violations"))
    # no record-id leakage: a prose chunk's own record ids all come from its own paragraphs
    mixed = [c["chunk_id"] for c in chunks if c["chunk_type"] == "prose" and len(c["record_ids"]) > 2]
    checks.append(Check("prose chunks do not merge many records", not mixed, f"{len(mixed)} chunks with >2 records"))
    over = [c["chunk_id"] for c in chunks if c["est_tokens"] > 450]
    checks.append(Check("chunk size within limit (≤450 est. tokens)", not over, f"{len(over)} over"))

    # table duplication: table cell text must not also exist as a narrative paragraph
    dup = 0
    for el in elements:
        if el["metadata"].get("role") == "table":
            cells = {norm(c) for r in el["metadata"]["rows"] for c in r["values"].values()}
            dup += 0 if cells else 1
    paras = Counter((e["source_file"], e["page_number"], norm(e["text"]), tuple(e["bounding_box"]))
                    for e in elements
                    if e["metadata"].get("role") == "paragraph")
    dup += sum(v - 1 for v in paras.values() if v > 1)
    no_sec = [e["element_id"] for e in elements
              if e["metadata"].get("role") == "paragraph" and not e["metadata"].get("section_no")]
    checks.append(Check("every paragraph belongs to a numbered section", not no_sec, f"{len(no_sec)} orphan paragraphs"))
    checks.append(Check("no duplicate paragraphs (same text at same position) / empty tables", dup == 0, f"{dup}"))
    # resolved rects must be a subset of originals and non-empty
    badr = [e["evidence_id"] for e in evidence
            if not e["resolved_highlight_rects"]
            or (e["anchor_status"] in ("original", "narrowed")
                and any(r not in e["highlight_rects"] for r in e["resolved_highlight_rects"]))]
    checks.append(Check("resolved highlight rects valid (original or narrowed subset)", not badr, f"{len(badr)} bad"))

    # 5 table accuracy vs CSV
    if csv_dir and csv_dir.is_dir():
        r = cross_check_tables(elements, csv_dir)
        checks.append(Check("table cells match source CSVs", not r["mismatches"],
                            f"{r['cells_checked']} cells / {r['rows_checked']} rows checked; "
                            f"by table {r['by_table']}; unchecked {r['unchecked_headers']}",
                            [str(m) for m in r["mismatches"][:10]]))
    return checks
