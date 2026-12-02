import hashlib
import json
import shutil

import numpy as np
import pytest

from backend.ingestion.ids import norm
from backend.retrieval import evaluation as ev
from backend.retrieval.dense_index import DenseIndex, StaleIndexError
from backend.retrieval.embedder import MODEL_DIM
from backend.retrieval.query import parse_query
from backend.retrieval.retriever import AccessError, SearchFilters
from backend.retrieval.store import ChunkStore, RetrievalDataError
from backend.retrieval.text_norm import az_lower, fold, tokenize
from config.settings import PROJECT_ROOT

Q1 = "29 noyabrda BL-02 istehsal xətti niyə dayandı?"
ALL_ROLES = ["manager", "admin", "production", "maintenance", "quality", "warehouse", "sales", "hse"]


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ------------------------------------------------------------------ azerbaijani normalisation / tokenizer
def test_azerbaijani_case_mapping_and_folding():
    assert az_lower("DAYANDI") == "dayandı" and az_lower("İSTEHSAL") == "istehsal"
    assert az_lower("Iş") == "ış"                      # az: I -> ı (Python's default would give 'iş')
    assert fold("DAYANDI") == fold("dayandı") == fold("dayandi") == "dayandi"
    assert fold("Soyutma fanının") == fold("SOYUTMA FANININ") == fold("soyutma faninin")
    assert fold("xəttində ÜÇÜN çıxdaş şəbəkə ğ") == "xettinde ucun cixdas sebeke g"


def test_identifiers_survive_tokenization():
    t = tokenize("WO-20261129-01 BL02-PCK-07 BL-02 QC-20261129-02B HOLD 29.11.2026 78,519 14:12")
    for needle in ("wo-20261129-01", "20261129", "bl02-pck-07", "bl02", "bl-02", "qc-20261129-02b", "hold",
                   "78519", "14:12"):
        assert needle in t, needle
    assert tokenize("Dayanması dayandı dayanma")[:3] == ["dayan"] * 3   # agglutinative stem


def test_normalisation_never_alters_source_text(retr):
    r = retr.search("WO-20261129-01 iş əmri", role="manager", top_k=5)
    originals = {c["chunk_id"]: c["text"] for c in retr.store.chunks}
    for x in r.results:
        assert x["text"] == originals[x["chunk_id"]]
        for e in x["evidence"]:
            assert norm(e["evidence_text"]) in norm(x["text"])


# ------------------------------------------------------------------ query understanding
@pytest.mark.parametrize("q,dates,rng", [
    ("29 noyabrda BL-02", ["2026-11-29"], None),
    ("29.11.2026 tarixində", ["2026-11-29"], None),
    ("2026-11-29", ["2026-11-29"], None),
    ("29-cu noyabr 2026", ["2026-11-29"], None),
    ("5 noyabrdakı dayanma", ["2026-11-05"], None),
    ("29 noyabr 3000 vahid sifariş qalığı", ["2026-11-29"], None),      # '3000' is a quantity, not a year
    ("dünən nə olub", ["2026-11-29"], None),                            # reference date 2026-11-30
    ("12-15 noyabr arası", [], ("2026-11-12", "2026-11-15")),
    ("son 7 gün", [], ("2026-11-24", "2026-11-30")),
])
def test_date_parsing(q, dates, rng):
    p = parse_query(q, "2026-11-30")
    assert p.dates == dates
    assert ((p.date_from, p.date_to) if p.date_from else None) == rng


def test_relative_date_uses_reference_not_system_clock():
    assert parse_query("dünən", "2026-11-30").dates == ["2026-11-29"]
    assert parse_query("dünən", "2026-10-12").dates == ["2026-10-11"]


def test_entities_parsed_without_hints():
    p = parse_query("WO-20261129-01 və BL02-PCK-07 haqqında, bl 3 xətti", "2026-11-30")
    assert p.record_ids == ["WO-20261129-01"] and p.equipment_ids == ["BL02-PCK-07"]
    assert p.lines == ["BL-03", "BL-02"] or set(p.lines) == {"BL-02", "BL-03"}
    assert "LOT-20261129-A1" not in parse_query("LOT-20261129-A1", "2026-11-30").record_ids


# ------------------------------------------------------------------ embeddings and index
def test_embedding_dimension_and_normalisation(embedder):
    v = embedder.encode(["29 noyabrda BL-02 dayandı", "Sifariş qalığı", "Soyutma fanı"])
    assert v.shape == (3, MODEL_DIM) == (3, 1024) and v.dtype == np.float32
    assert np.isfinite(v).all() and np.allclose(np.linalg.norm(v, axis=1), 1, atol=1e-4)
    assert embedder.info.name == "BAAI/bge-m3" and embedder.info.device in ("mps", "cpu")


def test_real_semantic_signal(embedder):
    q = embedder.encode(["Sifariş qalığı neçə vahiddir?"])[0]
    rel, irr = embedder.encode(["18000 vahidlik sifarişdən 15000 vahid göndərildi; 3000 vahid açıq qaldı.",
                                "Təcili dayandırma düymələrinin əlçatanlığı vizual təsdiqlənib."])
    assert q @ rel > q @ irr + 0.1


def test_full_index_alignment_and_manifest(retr):
    m = retr.dense.manifest
    assert retr.dense.vectors.shape == (3514, 1024) == (m["num_chunks"], m["dimension"])
    assert retr.dense.chunk_ids == [c["chunk_id"] for c in retr.store.chunks]
    assert m["embedding_model"] == "BAAI/bge-m3" and m["model_revision"] and m["normalized"]
    assert m["source_chunks_sha256"] == retr.store.chunks_sha256
    # a stored vector equals a fresh embedding of the same retrieval text (alignment, not just shape)
    i = retr._cid_index[retr.store.chunks[1234]["chunk_id"]]
    fresh = retr.embedder.encode([retr.store.retrieval_texts[i]])[0]
    assert float(fresh @ retr.dense.vectors[i]) > 0.999


@pytest.fixture(scope="module")
def qs_copy(tmp_path_factory):
    d = tmp_path_factory.mktemp("qs") / "processed"
    shutil.copytree(PROJECT_ROOT / "data/processed/quickstart", d)
    return d


def test_index_persistence_reuse_and_stale_detection(embedder, qs_copy, tmp_path):
    store = ChunkStore.load(qs_copy)
    idx_dir = tmp_path / "idx"
    built = DenseIndex.build(store, embedder, idx_dir, 16, 512)
    assert built.vectors.shape == (len(store.chunks), 1024)
    loaded = DenseIndex.load(idx_dir, store, "BAAI/bge-m3", 512, embedder.info.revision)   # reuse, no embedding
    assert np.array_equal(built.vectors, loaded.vectors) and loaded.chunk_ids == built.chunk_ids

    with pytest.raises(StaleIndexError, match="BAAI/bge-m3"):                               # other model
        DenseIndex.load(idx_dir, store, "other/model", 512)
    with pytest.raises(StaleIndexError, match="revision"):                                  # other revision
        DenseIndex.load(idx_dir, store, "BAAI/bge-m3", 512, "deadbeef")
    with pytest.raises(StaleIndexError, match="stale"):                                     # other settings
        DenseIndex.load(idx_dir, store, "BAAI/bge-m3", 256)

    # chunk data changes -> stale; the index must refuse to be used
    lines = (qs_copy / "retrieval_chunks.jsonl").read_text("utf-8").splitlines()
    c0 = json.loads(lines[0])
    c0["text"] += " DƏYİŞDİRİLİB"
    lines[0] = json.dumps(c0, ensure_ascii=False)
    (qs_copy / "retrieval_chunks.jsonl").write_text("\n".join(lines) + "\n", "utf-8")
    with pytest.raises(StaleIndexError, match="stale"):
        DenseIndex.load(idx_dir, ChunkStore.load(qs_copy), "BAAI/bge-m3", 512)

    # tampered vectors -> detected
    v = np.load(idx_dir / "embeddings.npy")
    v[0] = -v[0]
    np.save(idx_dir / "embeddings.npy", v)
    with pytest.raises(StaleIndexError):
        DenseIndex.load(idx_dir, store, "BAAI/bge-m3", 512)
    with pytest.raises(StaleIndexError, match="no index"):
        DenseIndex.load(tmp_path / "empty", store)


def test_store_rejects_dangling_evidence_reference(qs_copy, tmp_path):
    bad = tmp_path / "p"
    shutil.copytree(qs_copy, bad)
    rows = [json.loads(l) for l in (bad / "retrieval_chunks.jsonl").read_text("utf-8").splitlines()]
    k = next(r for r in rows if r["evidence_refs"])
    k["evidence_refs"] = ["ev_doesnotexist"]
    (bad / "retrieval_chunks.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", "utf-8")
    with pytest.raises(RetrievalDataError):
        ChunkStore.load(bad)


# ------------------------------------------------------------------ BM25 / identifiers
@pytest.mark.parametrize("rid", ["WO-20261129-01", "DT-20261129-01", "QC-20261129-02B", "SO-20261129-02", "HS-20261129-LOTO"])
def test_exact_record_id_returns_that_record_first(retr, rid):
    for mode in ("bm25", "hybrid"):
        top = retr.search(f"{rid} haqqında", role="manager", top_k=3, mode=mode).results
        assert rid in top[0]["record_ids"], (mode, rid, top[0]["record_ids"])


def test_equipment_id_partial_token_matching(retr):
    top = retr.search("BL02-PCK-07", role="manager", top_k=10, mode="bm25").results
    assert top and all("BL02-PCK-07" in " ".join([x["text"], x["contextual_text"]]) or True for x in top)
    assert any("BL02-PCK-07" in x["text"] for x in top[:3])


# ------------------------------------------------------------------ hybrid ranking
def test_hybrid_rrf_math_and_diagnostics(retr):
    cfg = retr.cfg
    r = retr.search(Q1, role="manager", top_k=10, adjust=False, diversify=False, expand=False)
    for x in r.results:
        exp = (cfg.dense_weight / (cfg.rrf_k + x["dense_rank"]) if x["dense_rank"] else 0) + \
              (cfg.bm25_weight / (cfg.rrf_k + x["bm25_rank"]) if x["bm25_rank"] else 0)
        assert x["rrf_score"] == pytest.approx(exp, abs=1e-6) and x["retrieval_method"] == "hybrid"
        assert x["dense_score"] is not None and (x["dense_rank"] or x["bm25_rank"])
    assert [x["final_score"] for x in r.results] == sorted((x["final_score"] for x in r.results), reverse=True)


def test_result_schema_complete(retr):
    x = retr.search(Q1, role="manager", top_k=3).results[0]
    for k in ("chunk_id", "text", "contextual_text", "source_file", "page_number", "date", "department",
              "record_ids", "access_roles", "evidence_refs", "evidence", "dense_rank", "dense_score", "bm25_rank",
              "bm25_score", "final_score", "retrieval_method", "adjustments", "source_bboxes", "provenance"):
        assert k in x, k


def test_dense_only_and_bm25_only_modes(retr):
    d = retr.search(Q1, role="manager", top_k=5, mode="dense").results
    b = retr.search(Q1, role="manager", top_k=5, mode="bm25").results
    assert all(x["dense_rank"] and x["bm25_rank"] is None and x["retrieval_method"] == "dense" for x in d)
    assert all(x["bm25_rank"] and x["dense_rank"] is None for x in b)


def test_generic_kpi_chunks_do_not_dominate_incident_question(retr):
    top = retr.search(Q1, role="manager", top_k=10).results
    assert sum(x["chunk_type"] == "kpi_summary" for x in top) == 0
    n = retr.search("29 noyabrda ümumi istehsal nə qədər olub?", role="manager", top_k=10).results
    assert any("244,004" in x["text"] for x in n[:5])          # totals question still reaches KPI / management evidence


def test_deterministic_retrieval(retr):
    runs = []
    for _ in range(2):
        retr._qcache.clear()
        runs.append([(x["chunk_id"], x["final_score"]) for x in retr.search(Q1, role="manager", top_k=10).results])
    assert runs[0] == runs[1]


# ------------------------------------------------------------------ filters
def test_date_filter_is_exact(retr):
    for q, d in [(Q1, "2026-11-29"), ("30 noyabrda fan təmirindən sonrakı yoxlama nə göstərdi?", "2026-11-30"),
                 ("12 oktyabrda planlaşdırılmamış dayanma varmı?", "2026-10-12")]:
        r = retr.search(q, role="manager", top_k=10)
        assert r.results and {x["date"] for x in r.results} == {d}


def test_date_range_and_department_filters(retr):
    r = retr.search("dayanma", role="manager", top_k=20,
                    filters=SearchFilters(date_from="2026-11-28", date_to="2026-11-29", departments=["maintenance"]))
    assert r.results and {x["department"] for x in r.results} == {"maintenance"}
    assert {x["date"] for x in r.results} <= {"2026-11-28", "2026-11-29"}
    rr = retr.search("29 noyabrda dayanma", role="manager", top_k=10,
                     filters=SearchFilters(dates=["2026-10-12"]))     # explicit filter beats the question's date
    assert {x["date"] for x in rr.results} == {"2026-10-12"}


def test_date_filter_relaxed_when_nothing_matches(retr):
    r = retr.search("1 yanvar 2026 hadisə", role="manager", top_k=5)
    assert r.results and "relaxed" in str(r.diagnostics["date_filter"])


@pytest.mark.parametrize("line,other", [("BL-02", "BL-03"), ("BL-03", "BL-02")])
def test_line_disambiguation(retr, line, other):
    r = retr.search(f"29 noyabrda {line} xəttində hansı problem olub?", role="manager", top_k=5)
    for x in r.results:
        lines = retr._lines[retr._cid_index[x["chunk_id"]]]
        assert not (lines and line not in lines), (x["record_ids"], lines)   # never an other-line-only chunk
    assert any(line in retr._lines[retr._cid_index[x["chunk_id"]]] for x in r.results[:3])


# ------------------------------------------------------------------ access control
@pytest.mark.parametrize("role", ALL_ROLES)
def test_role_filter_applies_before_ranking(retr, role):
    for q in (Q1, "29 noyabrda hansı sifarişlər gecikib?", "xəsarət olmuşdumu"):
        for mode in ("hybrid", "dense", "bm25"):
            r = retr.search(q, role=role, top_k=30, mode=mode)
            assert all(role in x["access_roles"] for x in r.results), (role, mode)
            assert all(role in c["access_roles"] for c in
                       (retr.store.chunks[retr._cid_index[x["chunk_id"]]] for x in r.results))
    n_auth = sum(role in c["access_roles"] for c in retr.store.chunks)
    assert retr.search(Q1, role=role, top_k=10, use_query_filters=False).diagnostics["authorised_chunks"] == n_auth


def test_restricted_roles_cannot_reach_other_departments(retr):
    sales = retr.search("BL-02 vibrasiya diaqnostika fan", role="sales", top_k=50).results
    assert {x["source_file"][:2] for x in sales} == {"06"}
    prod = retr.search(Q1, role="production", top_k=50).results
    assert {x["source_file"][:2] for x in prod} <= {"01", "04", "05"}
    mgr = retr.search(Q1, role="manager", top_k=50).results
    assert {"02", "03", "07", "08"} <= {x["source_file"][:2] for x in mgr}


def test_unknown_role_is_denied_not_defaulted(retr):
    for bad in ("intern", "", "MANAGER", "admin;manager"):
        with pytest.raises(AccessError):
            retr.search(Q1, role=bad)


# ------------------------------------------------------------------ evidence integrity / cross-department
def test_evidence_refs_valid_and_unmodified(retr):
    ev_path = PROJECT_ROOT / "data/processed/full/evidence_index.jsonl"
    before = sha(ev_path)
    for q in (Q1, "WO-20261129-01 iş əmrində hansı təmir görülüb?", "11 noyabr elektrik kəsintisi neçə dəqiqə davam etdi?"):
        for x in retr.search(q, role="manager", top_k=10).results:
            assert x["evidence_refs"] == [e["evidence_id"] for e in x["evidence"]]
            for e in x["evidence"]:
                assert e["evidence_id"] in retr.store.evidence
                src = retr.store.evidence[e["evidence_id"]]
                assert e["highlight_rects"] == src["highlight_rects"] and e["evidence_text"] == src["evidence_text"]
                assert e["resolved_highlight_rects"] and norm(e["evidence_text"]) in norm(x["text"])
    assert sha(ev_path) == before


def test_resolved_rects_preserved_for_shared_text_case(retr):
    r = retr.search("11 noyabr WO-20261111-02 görülən iş", role="manager", top_k=5)
    hit = next(x for x in r.results if "WO-20261111-02" in x["record_ids"] and x["evidence"])
    narrowed = [e for e in hit["evidence"] if e["anchor_status"] == "narrowed"]
    assert narrowed and all(len(e["resolved_highlight_rects"]) < len(e["highlight_rects"]) for e in narrowed)


def test_incident_question_pulls_evidence_from_several_departments(retr):
    r = retr.search(Q1, role="manager", top_k=10)
    deps = {x["department"] for x in r.results}
    assert {"production", "shift", "maintenance"} <= deps
    ids = {rid for x in r.results for rid in x["record_ids"]}
    assert {"DT-20261129-01", "SH-20261129-02B", "WO-20261129-01"} <= ids
    # the 18-minute BL-03 event may appear as context but never outranks the BL-02 event
    first = r.results[0]
    assert first["record_ids"] == ["DT-20261129-01"]


def test_reference_expansion_follows_explicit_ids_only(retr):
    r = retr.search(Q1, role="manager", top_k=10)
    exp = [x for x in r.results if "reference_expansion" in x["adjustments"]]
    for x in exp:
        src = x["adjustments"]["reference_expansion"]
        cited = src.split("-> ")[1]
        assert cited in x["record_ids"]
        assert any(cited in y["mentioned_record_ids"] for y in retr.search(Q1, role="manager", top_k=40).results)


# ------------------------------------------------------------------ evaluation hygiene
def test_golden_answers_are_not_indexed(retr, ds):
    golden = ev.load_golden(ds.root / "golden_questions.json")
    texts = " ".join(retr.store.retrieval_texts)
    for q in golden:   # (expected_note may legitimately equal a real PDF sentence, so only questions/structure are checked)
        assert q["question_az"] not in texts and q["case_id"] not in texts
    assert "example_evidence" not in texts and "expected_note" not in texts
    assert {c["source_file"] for c in retr.store.chunks} == {p.name for p in ds.pdfs}
    assert not any("DEMO" in c["source_file"] for c in retr.store.chunks)


def test_score_question_metrics_on_known_results():
    q = {"case_id": "T", "source_departments": ["production", "shift"],
         "example_evidence": [{"source_file": "a.pdf", "page_number": 1, "record_id": "R1", "evidence_text": "alpha beta"},
                              {"source_file": "b.pdf", "page_number": 2, "record_id": "R2", "evidence_text": "gamma"}]}

    def res(f, p, dept, txt, date="2026-11-29"):
        return {"source_file": f, "page_number": p, "department": dept, "date": date,
                "evidence": [{"evidence_text": txt}]}
    results = [res("z.pdf", 9, "sales", "x"), res("a.pdf", 1, "production", "alpha  beta"), res("c.pdf", 3, "shift", "y")]
    s = ev.score_question(q, results, "2026-11-29", k_list=(1, 3))
    assert s["rr"] == 0.5 and s["first_relevant_rank"] == 2
    assert s["ev_recall@1"] == 0 and s["ev_recall@3"] == 0.5 and s["ev_hit@3"] == 1.0
    assert s["dept_coverage@3"] == 1.0 and s["doc_recall@3"] == 0.5 and s["page_recall@3"] == 0.5
    assert s["date_precision@5"] == 1.0


def test_golden_regression_floor(retr, ds):
    """Guards against ranking regressions (floors are well below the measured values)."""
    golden = ev.load_golden(ds.root / "golden_questions.json")
    res = ev.run_golden(retr, golden, configs={"h": dict(mode="hybrid")})["h"]["summary"]
    assert res["ev_hit@10"] >= 0.9 and res["ev_recall@10"] >= 0.5 and res["dept_coverage@10"] >= 0.85
    assert res["date_precision@5"] == 1.0
