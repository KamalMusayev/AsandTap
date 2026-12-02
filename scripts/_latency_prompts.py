"""TEMPORARY: block-aware prompt decomposition from the REAL captured prompts (fixes multi-line chunk text counted as 'other')."""
import json, re, sys
src = json.load(open(sys.argv[1]))["runs"]
out = {}
for r in src:
    p = r.get("_prompt_text")
    if not p: continue
    system, user = p["system"], p["user"]
    pt = (r["llm"][0].get("prompt_tokens") if r.get("llm") else None)
    i = system.find("ÇIXIŞ:")
    comp = {"system_rules": len(system[:i]) if i > 0 else len(system), "system_output_schema": len(system[i:]) if i > 0 else 0}
    # sections of the user prompt
    sec = {"question": 0, "context_json": 0, "format_hint": 0, "source_metadata": 0, "chunk_text": 0, "citable_evidence": 0, "reliability_help": 0,
           "sql_calc_json": 0, "report_spec_plan_coverage": 0, "report_incidents_sql": 0, "headings_other": 0}
    state = None
    for ln in user.split("\n"):
        n = len(ln) + 1
        if ln.startswith("SUAL:"): sec["question"] += n; state = None
        elif ln.startswith("KONTEKST:"): sec["context_json"] += n; state = None
        elif ln.startswith("ÇIXIŞ FORMATI"): sec["format_hint"] += n; state = None
        elif re.match(r"^\[S\d+\] fayl=", ln): sec["source_metadata"] += n; state = None
        elif ln.startswith("  mətn:"): sec["chunk_text"] += n; state = "text"
        elif ln.startswith("  citable_evidence:"): sec["citable_evidence"] += n; state = "ev"
        elif ln.startswith("RELIABILITY İZAHI"): sec["reliability_help"] += n; state = None
        elif ln.startswith('{"calc_id"'): sec["sql_calc_json"] += n; state = None
        elif ln.startswith(("HESABAT SORĞUSU", "COVERAGE", "PLAN (")): sec["report_spec_plan_coverage"] += n; state = None
        elif ln.startswith("HADİSƏLƏR"): sec["report_incidents_sql"] += n; state = None
        elif state == "text": sec["chunk_text"] += n          # continuation lines of a multi-line chunk
        elif state == "ev": sec["citable_evidence"] += n
        else: sec["headings_other"] += n
    comp.update(sec)
    comp["headings_other"] -= 1            # split("\n") counts one trailing newline too many
    tot = len(system) + len(user)
    assert sum(comp.values()) == tot, (sum(comp.values()), tot)
    est = {k: round(v * pt / tot) for k, v in comp.items() if v} if pt else None
    ids = re.findall(r"ev_[0-9a-f]{16}(?:-\d+)?", user)
    blocks = re.split(r"\n(?=\[S\d+\] fayl=)", user)
    srcs = [b for b in blocks if b.startswith("[S")]
    n_noncit = sum("YOXDUR (sitat edilə bilməz)" in b for b in srcs)
    dup = 0; snip = 0
    for b in srcs:
        m = re.search(r"  mətn: (.*?)\n  citable_evidence: (.*?)(?:\n\n|\nRELIABILITY|$)", b, re.S)
        if not m: continue
        for s in re.findall(r"«(.*?)…»", m.group(2), re.S):
            snip += len(s); dup += len(s) if s in m.group(1) else 0
    # repeated rules: sentences in the system prompt that also appear in the RELIABILITY block or the schema
    rel = re.search(r"RELIABILITY İZAHI: (.*)", user)
    out[r["idx"]] = {"cat": r["cat"], "rep": r["rep"], "provider_prompt_tokens": pt, "total_chars": tot, "chars_per_token": round(tot / pt, 2) if pt else None,
                     "chars": comp, "tokens_est_proportional(NOT provider-measured)": est, "n_sources": len(srcs), "n_noncitable_sources": n_noncit,
                     "n_evidence_id_mentions": len(ids), "n_distinct_evidence_ids": len(set(ids)),
                     "evidence_snippet_chars": snip, "evidence_snippet_chars_duplicated_in_chunk_text": dup,
                     "departments_in_context": sorted(set(re.findall(r"şöbə=(\w+)", user))), "contains_pdf_coordinates": bool(re.search(r"highlight_rects|resolved_highlight|bbox", user)),
                     "reliability_help_chars": len(rel.group(1)) if rel else 0}
json.dump(out, open("reports/_prompt_decomp.json", "w"), ensure_ascii=False, indent=1)
for k, v in out.items():
    if v["rep"] == 1 or v["cat"] in "FG":
        print(v["cat"], v["rep"], "tok", v["provider_prompt_tokens"], "chars", v["total_chars"], {a: b for a, b in v["chars"].items() if b}, "src", v["n_sources"], "noncit", v["n_noncitable_sources"], "ev_ids", v["n_distinct_evidence_ids"], "dup", v["evidence_snippet_chars"], v["evidence_snippet_chars_duplicated_in_chunk_text"])
