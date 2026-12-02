import type { AskResponse, Citation } from "./types";

/** Deterministic mapping: citation number -> citation (evidence id, original PDF, page, resolved rects). Built only from the backend. */
export function citationMap(resp: AskResponse | undefined): Map<number, Citation> {
  const m = new Map<number, Citation>();
  for (const c of resp?.citations ?? []) m.set(c.citation_id, c);
  return m;
}

/** Citation ids that actually resolve; ids missing from the response are never rendered as working markers. */
export function resolvableIds(ids: number[], map: Map<number, Citation>): number[] {
  return ids.filter((n, i) => map.has(n) && ids.indexOf(n) === i);
}

export interface BlockGroup { group: number; kind: "heading" | "paragraph" | "bullet" | "note"; blocks: import("./types").AnswerBlock[] }

/** Consecutive blocks with the same group form one paragraph / list. */
export function groupBlocks(blocks: import("./types").AnswerBlock[]): BlockGroup[] {
  const out: BlockGroup[] = [];
  for (const b of blocks) {
    const last = out[out.length - 1];
    if (last && last.group === b.group) last.blocks.push(b);
    else out.push({ group: b.group, kind: b.kind, blocks: [b] });
  }
  return out;
}

export const RELIABILITY_AZ: Record<string, string> = {
  confirmed_technical_record: "Təsdiqlənmiş texniki qeyd",
  operator_observation_preliminary: "Operatorun ilkin müşahidəsi",
  production_log_not_cause_confirmation: "İstehsal jurnalı",
  production_record: "İstehsal qeydi",
  maintenance_record: "Texniki xidmət qeydi",
  quality_record: "Keyfiyyət qeydi",
  sales_record: "Satış qeydi",
  sales_record_cause_not_confirmed: "Satış qeydi (səbəb təsdiqlənməyib)",
  warehouse_record: "Anbar qeydi",
  safety_record: "Təhlükəsizlik qeydi",
  management_summary: "Rəhbərlik xülasəsi",
};
export const DEPARTMENT_AZ: Record<string, string> = {
  production: "İstehsal", maintenance: "Texniki xidmət", quality: "Keyfiyyət", shift: "Növbə jurnalı",
  warehouse: "Anbar", sales: "Satış", safety: "Təhlükəsizlik", management: "Rəhbərlik",
};
export const DOC_TITLE_AZ: Record<string, string> = {
  "01_Production_Shift_and_Downtime.pdf": "İstehsal jurnalı",
  "02_Maintenance_Repair_And_PM_Orders.pdf": "Texniki xidmət aktları",
  "03_Quality_Lab_And_Disposition.pdf": "Keyfiyyət laboratoriyası",
  "04_Operator_Shift_Handover.pdf": "Operator növbə jurnalı",
  "05_Warehouse_Stock_And_Reservations.pdf": "Anbar qalıqları",
  "06_Sales_Dispatch_And_Orders.pdf": "Satış və göndəriş",
  "07_HSE_Permits_And_Safety.pdf": "Təhlükəsizlik icazələri",
  "08_Management_Daily_Decision_Briefs.pdf": "Rəhbərlik qərar xülasəsi",
};
export const docTitle = (file: string) => DOC_TITLE_AZ[file] ?? file;
