import { describe, expect, it } from "vitest";
import { citationMap, groupBlocks, resolvableIds } from "../lib/citations";
import { ANSWERS, FX } from "./helpers";

describe("citation contract (real responses)", () => {
  for (const [name, r] of Object.entries(ANSWERS)) {
    if (!r.answer_blocks.length) continue;
    it(`${name}: numbers are sequential, unique per evidence span, and every block id resolves`, () => {
      const nums = r.citations.map((c) => c.citation_id);
      expect(nums).toEqual(Array.from({ length: nums.length }, (_, i) => i + 1));
      expect(new Set(r.citations.map((c) => c.evidence_id)).size).toBe(r.citations.length); // distinct evidence -> distinct numbers
      const map = citationMap(r);
      for (const b of r.answer_blocks) for (const n of b.citation_ids) expect(map.has(n), `${name} block ${b.block_id} -> [${n}]`).toBe(true);
    });
  }
  it("citation -> evidence -> pdf -> page -> rects mapping is complete", () => {
    for (const c of FX.incident.citations) {
      expect(c.evidence_id).toMatch(/^ev_/); expect(c.source_file).toMatch(/\.pdf$/); expect(c.page_number).toBeGreaterThanOrEqual(1);
      expect(c.pdf_url).toContain(encodeURIComponent(c.source_file)); expect(c.resolved_highlight_rects.length).toBeGreaterThan(0);
      expect(c.provenance).toBe("verbatim_text"); expect(c.evidence_text.length).toBeGreaterThan(10);
    }
  });
  it("different evidence spans on the SAME page get different numbers", () => {
    const p49 = FX.incident.citations.filter((c) => c.source_file.startsWith("02_") && c.page_number === 49);
    expect(p49.length).toBeGreaterThan(1); expect(new Set(p49.map((c) => c.citation_id)).size).toBe(p49.length);
  });
  it("multiple evidence references for one claim are supported", () => {
    expect(FX.incident.answer_blocks.some((b) => b.citation_ids.length >= 2)).toBe(true);
  });
  it("invented/unknown citation ids never resolve", () => {
    const map = citationMap(FX.doc);
    expect(resolvableIds([1, 99, 1, 0, -3], map)).toEqual([1]);
  });
  it("calculation references stay separate from document citations", () => {
    const calcBlocks = FX.combined.answer_blocks.filter((b) => b.calc_refs.length);
    expect(calcBlocks.length).toBeGreaterThan(0);
    for (const b of calcBlocks) { expect(b.citation_ids).toEqual([]); expect(b.calc_refs[0]).toMatch(/^H\d+$/); }
    expect(FX.analytics.citations).toEqual([]);
  });
  it("groups consecutive blocks into paragraphs by group id", () => {
    const g = groupBlocks(FX.combined.answer_blocks);
    expect(g.length).toBeGreaterThanOrEqual(2); expect(g.reduce((n, x) => n + x.blocks.length, 0)).toBe(FX.combined.answer_blocks.length);
  });
});
