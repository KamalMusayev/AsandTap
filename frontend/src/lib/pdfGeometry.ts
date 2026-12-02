import type { Rect } from "./types";

/**
 * Coordinate convention (verified against the backend): highlight rects are PyMuPDF page coordinates in PDF points with the
 * ORIGIN AT THE TOP-LEFT of the (rotated, crop-box) page - the same convention as a pdf.js viewport. Therefore
 * viewport px = point * scale; no y-flip is needed. Pages are 1-based in the backend and in pdf.js getPage().
 * Rects are validated against the page size; anything outside is rejected (never drawn).
 */
export interface Box { left: number; top: number; width: number; height: number }

const TOL = 2; // points

export function validateRects(rects: Rect[] | undefined | null, pageW: number, pageH: number): { valid: Rect[]; invalid: number } {
  const valid: Rect[] = [];
  let invalid = 0;
  for (const r of rects ?? []) {
    const ok = Array.isArray(r) && r.length === 4 && r.every((n) => Number.isFinite(n)) &&
      r[2] > r[0] && r[3] > r[1] && r[0] >= -TOL && r[1] >= -TOL && r[2] <= pageW + TOL && r[3] <= pageH + TOL;
    if (ok) valid.push(r); else invalid++;
  }
  return { valid, invalid };
}

export function rectToBox(r: Rect, scale: number): Box {
  return { left: r[0] * scale, top: r[1] * scale, width: (r[2] - r[0]) * scale, height: (r[3] - r[1]) * scale };
}

/** Fit-to-width scale for a container of `containerWidth` px and a page `pageWidth` points wide. */
export function fitWidthScale(containerWidth: number, pageWidth: number, padding = 24): number {
  return Math.max(0.25, Math.min(4, (containerWidth - padding) / pageWidth));
}
