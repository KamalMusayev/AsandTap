"""Prompts for grounded Azerbaijani report narratives (one structured JSON per report)."""
from __future__ import annotations

import json

from backend.agent.evidence import RELIABILITY_HELP, EvidenceContext
from backend.agent.prompts import _render_calc
from backend.analytics.schemas import AnalyticsResult

REPORT_SYSTEM = """Sən AsandTap-san: sənaye hesabatları üzrə analitiksən. Bütün məlumatlar SİNTETİK demo məlumatlarıdır. Hesabatı Azərbaycan dilində, peşəkar və yığcam yaz.

QAYDALAR (pozmaq olmaz):
1. Faktlar YALNIZ verilən MƏNBƏLƏRDƏN (sənəd sübutu, `ev_…` ID-ləri) və HESABLAMALARDAN (`calc_…`) gəlməlidir. Vaxt, rəqəm, müddət, itki, maliyyə və ya avadanlıq statusu uydurma. Maliyyə itkisi və ya məhsuldarlıq təsiri haqqında mənbə yoxdursa, yazma.
2. Hər faktiki cümlə AYRI bloqdur və öz evidence_ids və/və ya calc_ids siyahısı ilə gəlir. Mətndə [ev_…]/[calc_…] işarəsi YAZMA, dırnaqla sitat YAZMA. Mətndəki hər vaxt/rəqəm göstərilən sübutda və ya hesablamada DƏQİQ olmalıdır Rəqəmləri YUVARLAQLAŞDIRMADAN, hesablamadakı kimi yaz (məs. 7469280, 98.46); "təxminən", "milyon" kimi çevirmələr etmə; yenidən hesablama aparma.
3. Etibarlılığı (reliability) ayır: confirmed_technical_record = təsdiqlənmiş səbəb mənbəyi; operator_observation_preliminary və production_log_not_cause_confirmation səbəbi TƏSDİQLƏMİR; management_summary və *_cause_not_confirmed ikinci dərəcəlidir; reconstructed_table_row/kpi_summary sitat DEYİL.
4. Vaxt üst-üstə düşməsindən səbəb nəticəsi çıxarma. Hadisələr arasında əlaqəni mənbə açıq yazmayıbsa "təsdiqlənməyib" de. Fərqli xətləri/hadisələri qarışdırma.
5. Statistik nəticələr (calc) BÜTÜN səlahiyyətli əhali üzrədir; hadisə araşdırması isə yalnız seçilmiş hadisələri əhatə edir. Bunu qarışdırma və "bütün hadisələr araşdırılıb" yazma — əhatə qeydi (COVERAGE) verilib.
6. Hesabat sorğuya uyğun bölmələrdən ibarət olmalıdır: yalnız verilmiş PLAN bölmələrini doldur; əlaqəsiz şöbə və ya mövzu əlavə etmə.
7. TÖVSİYƏLƏR fakt deyil: ayrıca "recommendations" siyahısında ver; hər tövsiyənin əsasını (basis_evidence_ids/basis_calc_ids) göstər. Tövsiyədə yeni fakt, rəqəm və ya vaxt YAZMA.
8. Mənbə çatışmırsa bunu "limitations" bölməsində (kind=note) yaz; "heç bir", "bütün" kimi tam ifadələr işlətmə.

ÇIXIŞ: yalnız bir JSON obyekti:
{
 "executive_summary": [BLOQ, ...],            // 2-5 bloq: dövr, əsas rəqəmlər, əsas nəticələr (hər biri calc_ids/evidence_ids ilə)
 "sections": [{"section_id": "PLANDAKI ID", "blocks": [BLOQ, ...]}],   // yalnız planda olan section_id-lər
 "findings": [BLOQ, ...],                     // təsdiqlənmiş nəticələr (yalnız sübutla dəstəklənən)
 "limitations": [BLOQ(kind=note), ...],       // qeyri-müəyyənliklər və açıq suallar
 "recommendations": [{"text": "...", "basis_evidence_ids": ["ev_…"], "basis_calc_ids": ["calc_…"]}]
}
BLOQ = {"kind": "paragraph|bullet|note", "group": 0, "text": "TƏK cümlə/iddia", "evidence_ids": [], "calc_ids": []}
Eyni "group" ardıcıl bloklar bir abzas yaradır. Detal səviyyəsi: brief = çox qısa, standard = orta, detailed = ətraflı (hər bölmədə 3-7 bloq)."""


def render_report_prompt(spec_info: dict, plan: list[dict], ctx: EvidenceContext | None, calcs: list[AnalyticsResult],
                         incidents: list[dict], coverage: str, skipped: list[str]) -> str:
    parts = ["HESABAT SORĞUSU VƏ ƏHATƏSİ: " + json.dumps(spec_info, ensure_ascii=False),
             "COVERAGE: " + coverage,
             "PLAN (bölmələr): " + json.dumps(plan, ensure_ascii=False)]
    if skipped:
        parts.append("BU ROL ÜÇÜN ƏLÇATAN OLMAYAN / BOŞ GÖSTƏRİCİLƏR (haqqında fakt yazma): " + "; ".join(skipped))
    if incidents:
        parts.append("HADİSƏLƏR (SQL, istehsal jurnalı sütunları; səbəb deyil): " + json.dumps(incidents, ensure_ascii=False))
    if ctx and ctx.items:
        parts.append("\nMƏNBƏLƏR (sənəd sübutu; verbatim mətn):")
        for it in ctx.items:
            c = it.chunk
            ev = "; ".join(f"{e['evidence_id']} («{e['evidence_text'][:60]}…»)" for e in c["evidence"]) if it.citable else "YOXDUR (sitat edilə bilməz)"
            parts.append(f"[{it.ref}] fayl={c['source_file']} səh.={c['page_number']} tarix={c['date']} şöbə={c['department']} "
                         f"record={','.join(c['record_ids']) or '-'} reliability={it.reliability}"
                         + (f" bölmə_qeydi={c['section_note']!r}" if c.get("section_note") else ""))
            parts.append(f"  mətn: {c['text']}")
            parts.append(f"  citable_evidence: {ev}")
        parts.append("RELIABILITY İZAHI: " + json.dumps(RELIABILITY_HELP, ensure_ascii=False))
    else:
        parts.append("MƏNBƏLƏR: sənəd sübutu toplanmayıb (yalnız hesablamalar var).")
    parts.append("\nHESABLAMALAR (SQLite; dəyərləri dəyişmə):")
    for c in calcs:
        parts.append(json.dumps(_render_calc(c, 30), ensure_ascii=False))
    return "\n".join(parts)
