"""Search-friendly sentences for table rows.

These sentences are RECONSTRUCTED from cells (provenance=reconstructed_text); they are
never verbatim PDF quotations. Header names and cell values are inserted unchanged.
"""
from __future__ import annotations

# header tuple -> template using {Header name} placeholders
TEMPLATES: dict[tuple[str, ...], str] = {
    ("Xətt", "Lot ID", "Fakt", "Yaxşı", "P / U dəq"):
        "{Xətt} xətti, {Lot ID} lotu üzrə günlük istehsal: fakt {Fakt}, yaxşı məhsul {Yaxşı}; "
        "planlı / plansız fasilə dəqiqələri (P / U): {P / U dəq}.",
    ("Hadisə ID", "Xətt", "Vaxt", "Növ", "Müddət"):
        "{Hadisə ID} dayanma hadisəsi: {Xətt} xəttində {Vaxt} aralığında, növü {Növ}, müddət {Müddət}. "
        "Bu cədvəl dayanmanın texniki səbəbini təsdiqləmir.",
    ("WO ID", "Aktiv", "İş növü", "Başlanıb", "Status"):
        "{WO ID} iş əmri {Aktiv} aktivinə aiddir. İş növü {İş növü}, başlama vaxtı {Başlanıb}, "
        "statusu {Status} olaraq qeyd edilib.",
    ("QC ID", "Lot / xətt", "Nümunə", "Qüsur", "Qərar"):
        "{QC ID} keyfiyyət nümunəsi ({Lot / xətt}): nümunə sayı {Nümunə}, qüsur sayı {Qüsur}, qərar {Qərar}.",
    ("Mühasibat ID", "SKU", "Yaxşı giriş", "HOLD", "Sərbəst"):
        "{Mühasibat ID} anbar qeydi, SKU {SKU}: yaxşı giriş {Yaxşı giriş}, HOLD {HOLD}, sərbəst qalıq {Sərbəst}.",
    ("Hərəkət ID", "Kod", "Miqdar", "Qalıq", "İstinad"):
        "{Hərəkət ID} ehtiyat hissəsi hərəkəti: kod {Kod}, miqdar {Miqdar}, qalıq {Qalıq}, istinad {İstinad}.",
    ("Sifariş ID", "SKU", "Sifariş", "Göndərilib", "Qalıq"):
        "{Sifariş ID} sifarişi, SKU {SKU}: sifariş {Sifariş}, göndərilib {Göndərilib}, qalıq {Qalıq}.",
    ("Akt ID", "Sahə", "Nəzarət növü", "Nəticə"):
        "{Akt ID} təhlükəsizlik aktı: sahə {Sahə}, nəzarət növü {Nəzarət növü}, nəticə {Nəticə}.",
    ("İndikator", "Günün nəticəsi", "Nə ilə yoxlanır"):
        "Rəhbərlik göstəricisi «{İndikator}»: günün nəticəsi {Günün nəticəsi}; yoxlama mənbəyi: {Nə ilə yoxlanır}.",
}


class _Row(dict):
    def __missing__(self, key):  # unknown placeholder must fail loudly, not print garbage
        raise KeyError(key)


def row_to_dict(headers: list[str], row: list[str]) -> dict[str, str]:
    if len(headers) != len(row):
        raise ValueError(f"row has {len(row)} cells, header has {len(headers)}")
    return dict(zip(headers, row))


def row_sentence(headers: list[str], row: list[str]) -> tuple[str, bool]:
    """Returns (sentence, used_known_template)."""
    d = row_to_dict(headers, row)
    tpl = TEMPLATES.get(tuple(headers))
    if tpl:
        return tpl.format_map(_Row(d)), True
    return "; ".join(f"{h}: {v}" for h, v in d.items()) + ".", False
