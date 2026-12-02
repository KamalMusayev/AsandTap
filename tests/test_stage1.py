import json

import pymupdf
import pytest

from backend.parsing.citations import verify_sample, verify_span
from backend.parsing.dataset import DatasetError, discover_dataset, load_source_spans
from backend.parsing.pymupdf_parser import PDFParseError, PyMuPDFParser, get_parser
from backend.schemas import ElementType
from config.settings import PROJECT_ROOT, Settings

PROD = "01_Production_Shift_and_Downtime.pdf"


# --- configuration ---
def test_settings_defaults(monkeypatch):
    for k in ("APP_NAME", "XAI_MODEL", "PARSER_BACKEND", "ENABLE_OCR", "DATASET_DIR"):
        monkeypatch.delenv(k, raising=False)
    s = Settings(_env_file=None)
    assert s.APP_NAME == "AsandTap" and s.XAI_MODEL == "grok-4.3"
    assert s.EMBEDDING_MODEL == "BAAI/bge-m3" and s.PARSER_BACKEND == "auto"
    assert s.ENABLE_OCR is False and s.ENABLE_IMAGE_DESCRIPTIONS is False
    assert s.DATASET_DIR.is_absolute()


def test_settings_env_override_and_secret_hidden(monkeypatch):
    monkeypatch.setenv("APP_NAME", "Other")
    monkeypatch.setenv("XAI_API_KEY", "sk-supersecret")
    s = Settings(_env_file=None)
    assert s.APP_NAME == "Other"
    assert "sk-supersecret" not in repr(s) and "sk-supersecret" not in str(s.safe_dict())


def test_missing_dataset_dir_is_reported(tmp_path):
    s = Settings(_env_file=None, DATASET_DIR=tmp_path / "nope")
    with pytest.raises(FileNotFoundError):
        s.validate_dataset_dir()


def test_invalid_parser_backend_rejected():
    with pytest.raises(ValueError):
        Settings(_env_file=None, PARSER_BACKEND="bogus")
    with pytest.raises(NotImplementedError):
        get_parser("docling")


# --- dataset discovery ---
def test_dataset_discovery_counts(ds):
    assert len(ds.pdfs) == 8
    assert all(p.parent == ds.root for p in ds.pdfs)  # no subset/demo PDFs
    total = 0
    for p in ds.pdfs:
        with pymupdf.open(p) as d:
            assert d.page_count == 50
            total += d.page_count
    assert total == 400
    assert ds.source_spans_path and ds.golden_questions_path and ds.sqlite_path


def test_discovery_fails_on_missing_pdf(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps({"pdfs": ["x.pdf"]}))
    with pytest.raises(DatasetError):
        discover_dataset(tmp_path)
    with pytest.raises(DatasetError):
        discover_dataset(tmp_path / "missing")


# --- parsing ---
def test_page_49_extraction(ds, page_index):
    pc = PyMuPDFParser(page_index).parse_page(ds.pdf(PROD), 49)
    assert pc.page_number == 49 and pc.source_file == PROD
    text = "\n".join(e.text for e in pc.elements if e.element_type == ElementType.TEXT)
    assert "BL-02 xəttində 14:12-15:22 aralığında 70 dəqiqəlik plansız fasilə" in text
    assert pc.has_tables and any(e.element_type == ElementType.TABLE for e in pc.elements)
    page_rect = (0, 0, pc.width, pc.height)
    for e in pc.elements:
        assert e.page_number == 49 and e.source_file == PROD
        x0, y0, x1, y1 = e.bounding_box
        assert page_rect[0] <= x0 < x1 <= page_rect[2] + 1 and page_rect[1] <= y0 < y1 <= page_rect[3] + 1
        assert e.date == "2026-11-29" and e.department == "production"
    assert any(e.record_id == "DT-20261129-01" for e in pc.elements)


def test_page_numbers_and_dates_match_page_content(ds, page_index):
    # page_index says page N has a given date; the page's own header must contain it (dd.mm.yyyy)
    p = PyMuPDFParser(page_index)
    for n in (1, 25, 50):
        pc = p.parse_page(ds.pdf(PROD), n)
        y, m, d = pc.elements[0].date.split("-")
        txt = " ".join(e.text for e in pc.elements)
        assert f"{d}.{m}.{y}" in txt
        assert f"Səhifə {n}/50" in txt


def test_invalid_inputs(ds, tmp_path):
    p = PyMuPDFParser()
    with pytest.raises(PDFParseError):
        p.parse_page(tmp_path / "nope.pdf", 1)
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    with pytest.raises(PDFParseError):
        p.parse_page(bad, 1)
    with pytest.raises(PDFParseError):
        p.parse_page(ds.pdf(PROD), 51)
    with pytest.raises(PDFParseError):
        p.parse_page(ds.pdf(PROD), 0)


# --- citations ---
def test_source_spans_loaded(ds):
    spans = load_source_spans(ds.source_spans_path)
    assert len(spans) == 2348
    assert {"source_file", "page_number", "evidence_text", "highlight_rects", "access_roles"} <= spans[0].keys()
    assert {s["source_file"] for s in spans} == {p.name for p in ds.pdfs}


def test_malformed_spans_not_silently_dropped(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text('{"a": 1}\n{broken\n')
    with pytest.raises(DatasetError):
        load_source_spans(f)


def test_exact_citation_matching_sample(ds):
    spans = load_source_spans(ds.source_spans_path)
    res = verify_sample(spans, ds.pdf, n=160)
    assert len(res) >= 160
    failed = [(r.record_id, r.problems) for r in res if not r.ok]
    assert not failed, failed


def test_tampered_evidence_is_detected(ds):
    span = dict(next(s for s in load_source_spans(ds.source_spans_path) if s["page_number"] == 49))
    span["evidence_text"] = "bu cümlə PDF-də yoxdur"
    assert not verify_span(span, ds.pdf(span["source_file"])).ok
    span2 = dict(next(s for s in load_source_spans(ds.source_spans_path)))
    span2["highlight_rects"] = [[0, 0, 9999, 9999]]
    assert not verify_span(span2, ds.pdf(span2["source_file"])).ok
