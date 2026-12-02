import json
import shutil

import pymupdf
import pytest

from backend.ingestion import chunking
from backend.ingestion.ids import norm, stable_id
from backend.ingestion.pipeline import MANIFEST, OUTPUT_FILES, ingest, load_outputs
from backend.ingestion.table_text import row_sentence
from backend.ingestion.validate import cross_check_tables, validate
from backend.parsing.dataset import DatasetError, discover_dataset
from config.settings import PROJECT_ROOT


def by(chunks, **kw):
    return [c for c in chunks if all(c.get(k) == v for k, v in kw.items())]


def chunk_with(chunks, record, contains=None, **kw):
    out = [c for c in by(chunks, **kw) if record in c["record_ids"] + c["inferred_record_ids"]
           and (contains is None or contains in c["text"])]
    assert out, (record, contains)
    return out


# ---------------------------------------------------------------- complete ingestion
def test_full_ingestion_counts(full_out):
    r = full_out["report"]
    assert r["processed_pdfs"] == 8 and r["processed_pages"] == 400
    assert r["evidence_spans_total"] == 2348 and r["evidence_spans_missing"] == 0
    assert r["parsing_errors"] == 0 and r["empty_pages"] == 0
    assert r["tables"] == 403 and r["structured_table_rows"] == 1149
    assert len(full_out["parsed_pages"]) == 400


def test_all_validation_checks_pass(ds, full_out):
    checks = validate(full_out["dir"], ds, ds.root)
    assert len(checks) >= 20
    assert [c.name + ": " + str(c.problems) for c in checks if not c.ok] == []


def test_no_demo_or_subset_pdfs_ingested(full_out):
    files = {p["source_file"] for p in full_out["parsed_pages"]}
    assert len(files) == 8 and not any("DEMO" in f for f in files)


# ---------------------------------------------------------------- tables
def test_structured_table_on_maintenance_page_49(full_out):
    el = [e for e in full_out["parsed_elements"]
          if e["source_file"].startswith("02_") and e["page_number"] == 49 and e["metadata"]["role"] == "table"]
    assert len(el) == 1
    md = el[0]["metadata"]
    assert md["headers"] == ["WO ID", "Aktiv", "İş növü", "Başlanıb", "Status"]
    row = next(r for r in md["rows"] if r["values"]["WO ID"] == "WO-20261129-01")
    assert row["values"] == {"WO ID": "WO-20261129-01", "Aktiv": "BL02-PCK-07", "İş növü": "corrective",
                             "Başlanıb": "14:18", "Status": "closed"}
    assert len(row["cell_bboxes"]) == 5 and all(row["cell_bboxes"])
    # the cell geometry lies inside the table box on the same row
    x0, y0, x1, y1 = el[0]["bounding_box"]
    assert all(x0 - 1 <= c[0] and c[2] <= x1 + 1 and y0 - 1 <= c[1] and c[3] <= y1 + 1 for c in row["cell_bboxes"])
    assert el[0]["provenance"] == "structured_table"


def test_table_cells_match_source_csvs(ds, full_out):
    r = cross_check_tables(full_out["parsed_elements"], ds.root)
    assert r["mismatches"] == [], r["mismatches"][:5]
    assert r["cells_checked"] > 3500 and r["unchecked_headers"] == {}
    assert set(r["by_table"]) >= {"production_daily.csv", "downtime_events.csv", "maintenance_work_orders.csv",
                                  "quality_samples.csv", "inventory_movements.csv", "sales_dispatch.csv",
                                  "safety_observations.csv", "management"}


def test_cross_check_detects_a_wrong_value(ds, full_out):
    els = json.loads(json.dumps(full_out["parsed_elements"]))
    t = next(e for e in els if e["metadata"].get("role") == "table" and e["metadata"]["headers"][0] == "QC ID")
    t["metadata"]["rows"][0]["values"]["Qüsur"] = "999"
    assert cross_check_tables(els, ds.root)["mismatches"]


def test_row_sentence_is_reconstructed_not_verbatim():
    s, known = row_sentence(["WO ID", "Aktiv", "İş növü", "Başlanıb", "Status"],
                            ["WO-20261129-01", "BL02-PCK-07", "corrective", "14:18", "closed"])
    assert known and "WO-20261129-01 iş əmri BL02-PCK-07 aktivinə aiddir" in s and "closed" in s
    s2, known2 = row_sentence(["A", "B"], ["1", "2"])
    assert not known2 and s2 == "A: 1; B: 2."
    with pytest.raises(ValueError):
        row_sentence(["A", "B"], ["1"])


def test_table_row_chunks_are_labelled_reconstructed(full_out):
    rows = by(full_out["retrieval_chunks"], chunk_type="table_row")
    assert len(rows) == 1149
    assert all(c["provenance"] == ["reconstructed_text"] and c["table"]["source_cells"] for c in rows)
    prose = by(full_out["retrieval_chunks"], chunk_type="prose")
    assert all(c["provenance"] == ["verbatim_text"] for c in prose)


# ---------------------------------------------------------------- duplicates
def test_table_text_not_reindexed_as_paragraph(full_out):
    pages = {(p["source_file"], p["page_number"]): p for p in full_out["parsed_pages"]}
    assert sum(p["counts"]["table_lines_not_reindexed"] for p in pages.values()) > 4000
    tables = {(e["source_file"], e["page_number"]): [] for e in full_out["parsed_elements"]}
    for e in full_out["parsed_elements"]:
        if e["metadata"]["role"] == "table":
            tables[(e["source_file"], e["page_number"])].append(e["bounding_box"])
    for e in full_out["parsed_elements"]:
        if e["metadata"]["role"] == "paragraph":
            x0, y0, x1, y1 = e["bounding_box"]
            for t in tables[(e["source_file"], e["page_number"])]:
                assert y1 <= t[1] + 1 or y0 >= t[3] - 1, (e["source_file"], e["page_number"], e["text"][:50])


def test_prose_below_tables_is_preserved(full_out):
    txt = " ".join(c["text"] for c in by(full_out["retrieval_chunks"], chunk_type="prose",
                                        source_file="02_Maintenance_Repair_And_PM_Orders.pdf", page_number=49))
    assert "toz yığılması" in txt and "Fan dəyişdirildi" in txt and "TECH-05" in txt


def test_prose_chunks_are_verbatim_from_pdf(ds, full_out):
    sample = by(full_out["retrieval_chunks"], chunk_type="prose")[::25]
    assert len(sample) > 70
    cache = {}
    for c in sample:
        doc = cache.setdefault(c["source_file"], pymupdf.open(ds.pdf(c["source_file"])))
        page = norm(doc[c["page_number"] - 1].get_text())
        for line in c["text"].split("\n"):
            assert norm(line) in page, (c["source_file"], c["page_number"], line[:80])


# ---------------------------------------------------------------- chunk metadata
def test_chunk_metadata_complete(full_out):
    for c in full_out["retrieval_chunks"]:
        assert c["chunk_id"].startswith("ch_") and c["text"].strip()
        assert c["source_file"].endswith(".pdf") and 1 <= c["page_number"] <= 50
        assert c["date"] and c["department"] and c["access_roles"] and c["source_bboxes"]
        assert c["element_types"] and "evidence_refs" in c and "record_ids" in c
        assert c["est_tokens"] <= chunking.MAX_TOKENS


def test_access_roles_preserved(full_out):
    roles = {"01": {"admin", "manager", "production", "quality", "maintenance"},
             "02": {"admin", "manager", "maintenance"}, "03": {"admin", "manager", "quality"},
             "06": {"admin", "manager", "sales"}, "08": {"admin", "manager"}}
    for c in full_out["retrieval_chunks"]:
        pre = c["source_file"][:2]
        if pre in roles:
            assert set(c["access_roles"]) == roles[pre], (pre, c["access_roles"])
    ev = full_out["evidence_index"]
    assert all(e["access_roles"] for e in ev)


# ---------------------------------------------------------------- evidence
def test_evidence_preserved_exactly(ds, full_out):
    from backend.parsing.dataset import load_source_spans
    spans = load_source_spans(ds.source_spans_path)
    for e, s in zip(full_out["evidence_index"], spans):
        assert e["evidence_text"] == s["evidence_text"]
        assert e["highlight_rects"] == s["highlight_rects"]
        assert e["record_id"] == s["record_id"] and e["pdf_verified"]
    ids = [e["evidence_id"] for e in full_out["evidence_index"]]
    assert len(ids) == len(set(ids)) == 2348


def test_every_evidence_is_reachable_from_a_chunk_that_contains_it(full_out):
    ev = {e["evidence_id"]: e for e in full_out["evidence_index"]}
    ch = {c["chunk_id"]: c for c in full_out["retrieval_chunks"]}
    for e in ev.values():
        assert e["chunk_ids"], e["evidence_id"]
        for cid in e["chunk_ids"]:
            assert norm(e["evidence_text"]) in norm(ch[cid]["text"])
            assert ch[cid]["source_file"] == e["source_file"] and ch[cid]["page_number"] == e["page_number"]


# ---------------------------------------------------------------- record ids
def test_two_failures_and_work_orders_on_one_page_stay_separate(full_out):
    ch = by(full_out["retrieval_chunks"], source_file="02_Maintenance_Repair_And_PM_Orders.pdf",
            page_number=49, chunk_type="prose", section_no="02")
    wo1 = chunk_with(ch, "WO-20261129-01", "toz yığılması")[0]
    wo2 = chunk_with(ch, "WO-20261129-02", "sensor")[0]
    assert wo1["chunk_id"] != wo2["chunk_id"]
    assert "Fan dəyişdirildi" in wo1["text"]            # diagnosis and corrective action stay together
    assert "sensor" not in wo1["text"].lower() and "fan" not in wo2["text"].lower()
    assert wo1["record_ids"] == ["WO-20261129-01"] and wo2["record_ids"] == ["WO-20261129-02"]
    assert wo1["evidence_refs"] and wo2["evidence_refs"]
    assert not set(wo1["evidence_refs"]) & set(wo2["evidence_refs"])


def test_identical_text_under_three_records_is_disentangled(full_out):
    """2026-11-11: three work orders share identical diagnosis text; the source spans cover all three."""
    ch = by(full_out["retrieval_chunks"], source_file="02_Maintenance_Repair_And_PM_Orders.pdf",
            page_number=31, chunk_type="prose", section_no="02")
    assert len(ch) == 3
    assert sorted(c["record_ids"][0] for c in ch) == ["WO-20261111-01", "WO-20261111-02", "WO-20261111-03"]
    assert all(len(c["record_ids"]) == 1 for c in ch)
    ev = {e["evidence_id"]: e for e in full_out["evidence_index"]}
    narrowed = [e for e in ev.values() if e["anchor_status"] == "narrowed"
                and e["source_file"].startswith("02_") and e["page_number"] == 31]
    assert len(narrowed) == 6
    for e in narrowed:
        assert len(e["resolved_highlight_rects"]) < len(e["highlight_rects"])  # one occurrence, not three
        assert all(r in e["highlight_rects"] for r in e["resolved_highlight_rects"])  # original coords reused


def test_unknown_record_stays_unknown(full_out):
    # general notes ("Yoxlama", "Sübut qaydası") carry no record id and must not borrow one
    notes = [c for c in by(full_out["retrieval_chunks"], chunk_type="prose")
             if c["text"].startswith(("Yoxlama", "Sübut qaydası"))]
    assert notes and all(not c["record_ids"] and not c["inferred_record_ids"] for c in notes)


# ---------------------------------------------------------------- chunking rules
def test_group_paragraphs_never_merges_different_records():
    u = [chunking.ParaUnit("a", "x", ("R1",)), chunking.ParaUnit("b", "y", ("R1",)),
         chunking.ParaUnit("c", "z", ("R2",)), chunking.ParaUnit("d", "w", ())]
    g = chunking.group_paragraphs(u)
    assert [[x.element_id for x in grp] for grp in g] == [["a", "b"], ["c"], ["d"]]


def test_oversized_paragraph_splits_on_sentences():
    sent = "Bu bir sınaq cümləsidir və kifayət qədər uzundur. "
    para = chunking.ParaUnit("p", (sent * 80).strip(), ("R1",))
    pieces = chunking.split_oversized([para], max_tokens=100)
    assert len(pieces) > 1
    for piece in pieces:
        text = " ".join(t for _, t in piece)
        assert chunking.est_tokens(text) <= 100 and text.endswith(".")


def test_chunks_respect_page_and_document_boundaries(full_out):
    el_page = {e["element_id"]: (e["source_file"], e["page_number"]) for e in full_out["parsed_elements"]}
    for c in full_out["retrieval_chunks"]:
        assert {el_page[i] for i in c["element_ids"]} == {(c["source_file"], c["page_number"])}


# ---------------------------------------------------------------- determinism / repeat / malformed
def _hashes(d):
    import hashlib
    return {n: hashlib.sha256((d / n).read_bytes()).hexdigest() for n in OUTPUT_FILES}


def test_stable_id_is_content_based():
    assert stable_id("ch", "a", 1, "x") == stable_id("ch", "a", 1, "x")
    assert stable_id("ch", "a", 1, "x") != stable_id("ch", "a", 2, "x")


def test_repeated_ingestion_is_deterministic_and_idempotent(subset_ds, tmp_path):
    out1, out2 = tmp_path / "a", tmp_path / "b"
    r1 = ingest(subset_ds, out1)
    ingest(subset_ds, out2)
    assert not r1.skipped
    assert _hashes(out1) == _hashes(out2)                        # same chunk ids, byte-identical outputs
    before = _hashes(out1)
    r3 = ingest(subset_ds, out1)                                 # unchanged inputs -> no work
    assert r3.skipped and _hashes(out1) == before
    r4 = ingest(subset_ds, out1, rebuild=True)                   # forced rebuild -> same bytes
    assert not r4.skipped and _hashes(out1) == before
    # tampering with an output triggers a rebuild that restores it
    (out1 / "retrieval_chunks.jsonl").write_text("corrupted", encoding="utf-8")
    assert not ingest(subset_ds, out1).skipped and _hashes(out1) == before
    assert sorted(p.name for p in out1.iterdir()) == sorted([*OUTPUT_FILES, MANIFEST, "ingestion_report.json"])


def test_outputs_reload_without_pdfs(subset_ds, tmp_path):
    ingest(subset_ds, tmp_path)
    data = load_outputs(tmp_path)
    assert len(data["parsed_pages"]) == 24 and len(data["evidence_index"]) == 139
    assert data["retrieval_chunks"][0]["text"]
    with pytest.raises(DatasetError):
        load_outputs(tmp_path / "nothing")


def _mini_dataset(tmp_path, pdf_builder, spans="", index_rows=None):
    root = tmp_path / "ds"
    root.mkdir()
    pdf = root / "01_Test.pdf"
    pdf_builder(pdf)
    (root / "manifest.json").write_text(json.dumps({"pdfs": ["01_Test.pdf"]}))
    (root / "source_spans.jsonl").write_text(spans, encoding="utf-8")
    rows = index_rows if index_rows is not None else ["01_Test.pdf,1,2026-01-01,T-1,production,,admin"]
    (root / "document_page_index.csv").write_text(
        "source_file,page_number,date,document_id,department,record_ids,access_roles\n" + "\n".join(rows) + "\n",
        encoding="utf-8")
    return discover_dataset(root)


def test_blank_page_is_reported_empty_not_crashing(tmp_path):
    def build(p):
        d = pymupdf.open()
        d.new_page()
        d.save(p)
    ds_ = _mini_dataset(tmp_path, build)
    res = ingest(ds_, tmp_path / "out")
    assert res.report["empty_pages"] == 1 and res.report["processed_pages"] == 1 and res.report["chunks"] == 0


def test_corrupt_pdf_is_an_error_not_silent(tmp_path):
    ds_ = _mini_dataset(tmp_path, lambda p: p.write_bytes(b"%PDF-1.4 garbage"))
    res = ingest(ds_, tmp_path / "out")
    assert res.report["parsing_errors"] >= 1 and res.report["processed_pages"] == 0


def test_missing_page_index_row_is_reported(tmp_path):
    def build(p):
        d = pymupdf.open()
        d.new_page().insert_text((72, 72), "Salam")
        d.save(p)
    ds_ = _mini_dataset(tmp_path, build, index_rows=[])
    res = ingest(ds_, tmp_path / "out")
    assert any("page index" in e["error"] for e in res.report["errors"])


def test_missing_spans_file_is_rejected(subset_ds, tmp_path):
    root = tmp_path / "x"
    root.mkdir()
    shutil.copy(subset_ds.pdfs[0], root)
    (root / "manifest.json").write_text(json.dumps({"pdfs": [subset_ds.pdfs[0].name]}))
    with pytest.raises(DatasetError):
        ingest(discover_dataset(root), tmp_path / "o")


# ---------------------------------------------------------------- 29 November scenario
def test_29_november_bl02_scenario(full_out):
    ch = [c for c in full_out["retrieval_chunks"] if c["date"] == "2026-11-29"]
    ev = {e["evidence_id"]: e for e in full_out["evidence_index"]}

    # initial operator observation (shift handover; operator notes are a preliminary source)
    sh = chunk_with(ch, "SH-20261129-02B", "14:05-də vibrasiya", chunk_type="prose", section_no="01")[0]
    assert sh["source_file"].startswith("04_") and "ilkin mənbədir" in sh["section_note"]
    assert sh["evidence_refs"]

    # confirmed maintenance diagnosis
    mt = chunk_with(ch, "WO-20261129-01", "toz yığılması", chunk_type="prose", section_no="02")[0]
    assert mt["source_file"].startswith("02_") and mt["section_note"] == "Təsdiqlənmiş texniki qeyd"
    assert "Fan dəyişdirildi" in mt["text"] and mt["evidence_refs"]
    assert any("toz yığılması" in ev[r]["evidence_text"] for r in mt["evidence_refs"])

    # production downtime duration: separate prose evidence + table row
    dt_prose = chunk_with(ch, "DT-20261129-01", "70 dəqiqəlik", chunk_type="prose")[0]
    assert dt_prose["source_file"].startswith("01_") and dt_prose["evidence_refs"]
    dt_row = chunk_with(ch, "DT-20261129-01", chunk_type="table_row")[0]
    assert dt_row["table"]["values"]["Müddət"] == "70 dəq" and "BL-02" in dt_row["text"]
    assert dt_row["related_evidence_refs"]
    assert "təsdiqləmir" in dt_row["section_note"]       # downtime log does not confirm the technical cause

    # quality: BL-02 shift B sample on HOLD
    qc = chunk_with(ch, "QC-20261129-02B", "HOLD", chunk_type="prose", section_no="04")[0]
    assert qc["source_file"].startswith("03_") and qc["evidence_refs"]
    qc_row = chunk_with(ch, "QC-20261129-02B", chunk_type="table_row")[0]
    assert qc_row["table"]["values"]["Qüsur"] == "16" and qc_row["table"]["values"]["Qərar"] == "HOLD"

    # sales impact exists, but its cause is explicitly not established by the source
    so = chunk_with(ch, "SO-20261129-02", chunk_type="prose")
    assert any("təsir bölgüsü təsdiqlənməyib" in c["text"] for c in so)
    assert not any("BL-02" in c["text"] and "DT-20261129-01" in c["record_ids"] for c in so)

    # BL-03 (18 min) stays distinct from BL-02 (70 min)
    dt2 = chunk_with(ch, "DT-20261129-02", "18 dəqiqəlik", chunk_type="prose")[0]
    assert dt2["chunk_id"] != dt_prose["chunk_id"] and "70" not in dt2["text"] and "BL-03" in dt2["text"]
    assert "18 dəq" not in dt_prose["text"] and "BL-03" not in dt_prose["text"]
    for c in ch:  # no chunk claims both incidents as its own
        assert not {"DT-20261129-01", "DT-20261129-02"} <= set(c["record_ids"])
    wo2 = chunk_with(ch, "WO-20261129-02", "sensor", chunk_type="prose", section_no="02")[0]
    assert "toz" not in wo2["text"]
