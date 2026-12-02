# FACTORY A | RAG DATASET v3 (tam sintetik)

**Məqsəd:** Müxtəlif şöbələrin sənədlərindən idarəetmə suallarına sübutlu cavab vermək.
Bu materialın bütün zavod, şirkət, əməkdaş və hadisə məlumatları uydurmadır.

## Nə dəyişdi?
- 8 fərqli departament sənədi, hərəsində 50 səhifə / cəmi 400 səhifə.
- Sənəd tipləri vizual olaraq fərqlidir: MES, CMMS, QA laboratoriya, növbə təhvili, anbar, ERP, HSE, rəhbərlik.
- Texniki səbəb əsasən CMMS-də; ilk əlamət növbədə; təsir istehsal/QA/satışda qeyd edilir.
- Hər PDF səhifəsi ayrıca tarix və sənəd koduna bağlıdır, tam mətn çıxarılır.
- source_spans.jsonl: mətnin **eyni cümləsi**, dəqiq PDF-səhifə və sarı işarələmə üçün koordinatlar.
- 10 CSV və factory_analytics.sqlite yenilənmiş vahid hadisə mənbəsindən yaradılıb; istehsal, QA, anbar, satış və rəhbərlik rəqəmləri uzlaşdırılıb.
- golden_questions.json: 36 yoxlama sualı, izahat və nümunə mənbələr.
- QUICK_START_3_DAY_SUBSET: 24 səhifəlik sürətli demo və ona uyğun ayrıca citation indeksi.
- EXAMPLES/CITATION_HIGHLIGHT_29NOV_DEMO.pdf: 5 mənbədən konkret cümlənin sarı işarələnməsi nümunəsi (RAG indeksinə daxil edilməməlidir).

## RAG üçün tövsiyə
1. PDF-lərdən səhifə və mətn çıxar, `source_file`, `page_number`, `record_id`, `date` saxla.
2. Mətni `source_spans.jsonl` ilə evidence-based chunk kimi indekslə; date/line/lot filtrlərindən istifadə et.
3. Hər PDF mənbəsini açarkən `highlight_rects` koordinatlarını PyMuPDF/PDF.js overlay-da sarı göstər.
4. `access_roles` metadata-sı ilə sənədin görünmə icazəsini **backend-də**, axtarışdan ƏVVƏL tətbiq et.
5. Məcmu rəqəmlər və tarix aralığı sorğularında SQLite ilə read-only SELECT istifadə et.
6. LLM-dən yalnız verilən sübutları şərh etməsini tələb et, uydurulmuş sitatlar qəbul etmə.

## Əsas hadisə: 29 noyabr 2026
- BL-02, DT-20261129-01, 14:12–15:22, plansız 70 dəqiqə.
- Növbə qeydi: vibrasiya/səs və temperatur 92 C - ilkin müşahidə.
- WO-20261129-01: soyutma fanının filtrində toz, fanın bloklanması, mühərrikin qızması - təsdiqlənmiş diaqnostika.
- QC-20261129-02B: 16/240 qüsur, 900 vahid HOLD - səbəb əlaqəsi ayrıca təsdiqlənməyib.
- SO-20261129-02: 18,000 sifariş, 15,000 göndəriş, 3,000 qalıq - hissələr üzrə təsir bölgüsü bilinmir.
- BL-03 ayrıca 18 dəqiqəlik sensor hadisəsidir, BL-02 ilə eyni səbəb deyil.

## İstinad və mənbənin vurğulanması
`source_spans.jsonl` üzrə hər qeyd `evidence_text`, `page_number`, `highlight_rects` və rol məlumatını saxlayır.
Koordinatlar işlənmiş orijinal PDF üzrə ölçülüb; fərqli PDF render ölçüsündə onları proporsional miqyaslandırın.

## Sintetik məlumatların istinad konteksti
Sənəd sahələrinin dizaynı FDA Food Safety / HACCP lot izlənməsi, corrective-action qeydləri və NIST Maintenance Work Orders prinsiplərinə əsaslanır.
Bu qaynaqlar struktur nümunəsidir, sənədlərdəki konkret uydurma hadisələri təsdiqləmir.
- https://www.fda.gov/food/hazard-analysis-critical-control-point-haccp/haccp-principles-application-guidelines
- https://www.nist.gov/el/enhancing-maintenance-strategies-manufacturing-operations

## Digər qeydlər
- 50 təqvim günü: 12.10.2026–30.11.2026.
- Təkrarlanan standart başlıq və KPI terminləri real gündəlik sənəd arxitekturasını təqlid edir.
- RAG-in çoxsənədli suallar üçün yoxlanması məqsədli hazırlanıb, korrelyasiya səbəb kimi təqdim edilməməlidir.

## V3 mətn əsaslı mənbələr
Hər sənədin cədvəlindən sonra uzun əməliyyat izahları, lot və iş əmri konteksti, şöbələrarası qərar qeydləri var.
Bu versiyada 38 dayanma hadisəsi, 34 şöbələrarası əməliyyat qeydi və 2348 dəqiq sitat mətni var.
Cədvəl göstəriciləri ilə mətn qeydləri ayrı-ayrı RAG sübutları kimi indekslənə bilər.
