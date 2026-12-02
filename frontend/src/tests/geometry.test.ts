import { describe, expect, it } from "vitest";
import { fitWidthScale, rectToBox, validateRects } from "../lib/pdfGeometry";
import { ALL_CITATIONS, FX } from "./helpers";
import type { Rect } from "../lib/types";

const A4 = { w: 595.2755737304688, h: 841.8897705078125 };

describe("pdf highlight geometry (PyMuPDF top-left points -> viewport px)", () => {
  it("scales a rect linearly with zoom and keeps the top-left origin (no y flip)", () => {
    const r: Rect = [118.93, 384.93, 550.2, 393.43];
    const b1 = rectToBox(r, 1), b2 = rectToBox(r, 2.5);
    expect(b1).toEqual({ left: 118.93, top: 384.93, width: 550.2 - 118.93, height: 393.43 - 384.93 });
    expect(b2.left).toBeCloseTo(b1.left * 2.5); expect(b2.top).toBeCloseTo(b1.top * 2.5);
    expect(b2.width).toBeCloseTo(b1.width * 2.5); expect(b2.height).toBeCloseTo(b1.height * 2.5);
  });
  it("after a resize/fit the highlight keeps the same relative position on the page", () => {
    const r: Rect = [45, 399.63, 346.38, 408.13];
    for (const cw of [500, 700, 1000]) {
      const s = fitWidthScale(cw, A4.w), b = rectToBox(r, s);
      expect(b.left / (A4.w * s)).toBeCloseTo(r[0] / A4.w, 6);
      expect(b.top / (A4.h * s)).toBeCloseTo(r[1] / A4.h, 6);
    }
  });
  it("rejects invalid rectangles instead of drawing a fabricated highlight", () => {
    const bad: Rect[] = [[0, 0, 9999, 9999], [10, 10, 5, 20], [Number.NaN, 0, 1, 1], [-50, 0, 10, 10], [10, 10, 20, 900]];
    const v = validateRects([...bad, [45, 399.63, 346.38, 408.13]], A4.w, A4.h);
    expect(v.valid).toEqual([[45, 399.63, 346.38, 408.13]]); expect(v.invalid).toBe(5);
    expect(validateRects(null, A4.w, A4.h)).toEqual({ valid: [], invalid: 0 });
  });
  it("all REAL backend rects (every fixture) are valid for an A4 page", () => {
    expect(ALL_CITATIONS.length).toBeGreaterThan(30);
    for (const c of ALL_CITATIONS) {
      const res = validateRects(c.resolved_highlight_rects, A4.w, A4.h);
      expect(res.invalid, c.evidence_id).toBe(0); expect(res.valid.length).toBeGreaterThan(0);
    }
  });
  it("repeated-text evidence: resolved rects are a strict subset of the original ones", () => {
    const n = FX.repeated.citations.filter((c) => c.anchor_status === "narrowed");
    expect(n.length).toBeGreaterThan(0);
    for (const c of n) {
      expect(c.resolved_highlight_rects.length).toBeLessThan(c.highlight_rects.length);
      for (const r of c.resolved_highlight_rects) expect(c.highlight_rects).toContainEqual(r);
    }
  });
  it("fit-to-width is clamped", () => { expect(fitWidthScale(10, 600)).toBe(0.25); expect(fitWidthScale(99999, 600)).toBe(4); });
});
