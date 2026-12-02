import type { Warning_ } from "./types";

/** Backend warning codes -> friendly Azerbaijani. Codes not listed are shown with the backend message. */
const MAP: Record<string, { text: string; level: "info" | "warn" | "error"; show?: boolean }> = {
  retrieval_not_exhaustive: { text: "Axtarış tam olmaya bilər; cavab yalnız tapılmış sübutlara əsaslanır.", level: "info" },
  period_defaulted: { text: "", level: "warn" },
  period_not_specified: { text: "Sualda tarix göstərilməyib; mənbələr bir neçə hadisəni əhatə edə bilər.", level: "warn" },
  llm_unavailable: { text: "Süni intellekt xidməti hazırda əlçatan deyil. Tapılmış mənbələr aşağıda göstərilir.", level: "error" },
  llm_timeout: { text: "Süni intellekt cavabı vaxtında gəlmədi. Bir az sonra yenidən cəhd edin.", level: "error" },
  llm_auth: { text: "Süni intellekt xidmətinə giriş qurulmayıb.", level: "error" },
  llm_not_configured: { text: "Süni intellekt xidməti konfiqurasiya olunmayıb.", level: "error" },
  llm_bad_response: { text: "Model etibarlı cavab qaytarmadı. Tapılmış mənbələr aşağıda göstərilir.", level: "error" },
  deterministic_narration: { text: "İzah süni intellekt olmadan, hesablanmış nəticələrdən qurulub.", level: "info" },
  missing_evidence: { text: "Səlahiyyətli sənədlərdə sualı dəstəkləyən sübut tapılmadı.", level: "warn" },
  analytics_access_denied: { text: "", level: "warn" },
  analytics_not_supported: { text: "Bu analitik sual üçün dəstəklənən hesablama yoxdur.", level: "warn" },
  analytics_error: { text: "Hesablama icra oluna bilmədi.", level: "error" },
  no_matching_data: { text: "", level: "warn" },
  insufficient_evidence: { text: "Mövcud sübutlar sualı tam cavablandırmağa kifayət etmir.", level: "warn" },
  uncited_claim: { text: "Bəzi cümlələr üçün mənbə göstərilməyib; onlar “təsdiqlənməmiş” kimi işarələnib.", level: "warn" },
  weak_support: { text: "Bəzi cümlələr üçün göstərilən mənbə zəif dəstək verir; onlar işarələnib.", level: "warn" },
  unsupported_claim_removed: { text: "Sübutla təsdiqlənməyən bəzi iddialar cavabdan çıxarılıb.", level: "info" },
  incident_item_removed: { text: "Sübutu olmayan bəzi hadisə elementləri çıxarılıb.", level: "info" },
  invalid_citation_removed: { text: "Etibarsız mənbə istinadları rədd edildi.", level: "info" },
  citation_added: { text: "", level: "info", show: false },
  answer_withheld: { text: "Model cavabındakı iddialar sübutla təsdiqlənmədiyi üçün cavab göstərilmir; tapılmış mənbələr aşağıdadır.", level: "warn" },
  pdf_not_implemented: { text: "PDF faylı hələ yaradılmır (növbəti mərhələ).", level: "info" },
  internal_error: { text: "Sorğu emal edilərkən daxili xəta baş verdi.", level: "error" },
  empty_question: { text: "Sual boşdur.", level: "warn" },
  question_too_long: { text: "Sual çox uzundur.", level: "warn" },
};

export interface UiWarning { code: string; text: string; level: "info" | "warn" | "error" }

export function friendlyWarnings(ws: Warning_[]): UiWarning[] {
  const out: UiWarning[] = [];
  const seen = new Set<string>();
  for (const w of ws) {
    const m = MAP[w.code];
    if (m?.show === false) continue;
    const text = m?.text ? m.text : w.message;
    const key = m?.text ? w.code : w.code + text;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ code: w.code, text, level: m?.level ?? "info" });
  }
  const order = { error: 0, warn: 1, info: 2 } as const;
  return out.sort((a, b) => order[a.level] - order[b.level]);
}

export function fmtNumber(v: number | string | null, unit?: string | null): string {
  if (v === null || v === undefined) return "—";
  const s = typeof v === "number" ? new Intl.NumberFormat("az-AZ", { maximumFractionDigits: 2 }).format(v) : v;
  return unit ? `${s} ${unit}` : s;
}
export const fmtSeconds = (ms: number) => (ms / 1000).toFixed(1) + " san";
export const fmtDate = (iso: string) => iso.split("-").reverse().join(".");
export const fmtTime = (t: number) => new Date(t).toLocaleTimeString("az-AZ", { hour: "2-digit", minute: "2-digit" });
