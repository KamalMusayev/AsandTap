"""Azerbaijani-aware normalisation for LEXICAL matching only.
Source evidence/citation text is never modified; these functions are used to build search tokens."""
from __future__ import annotations

import re
import unicodedata
from datetime import date

# Azerbaijani case mapping first (Python's default maps I->i and İ->i+U+0307, which is wrong for az)
_AZ_LOWER = str.maketrans({"İ": "i", "I": "ı"})
_FOLD = str.maketrans("əöüçşğı", "eoucsgi")  # diacritic folding: users often type without them
STEM_LEN = 5  # crude prefix stemmer: Azerbaijani is agglutinative (dayan-dı / dayan-ma / dayan-ması)

_DATE_DMY = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")
_DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_GROUPED_NUM = re.compile(r"\b\d{1,3}(?:,\d{3})+\b")
_TOKEN = re.compile(r"\d{1,2}:\d{2}|[a-z0-9]+(?:-[a-z0-9]+)*|\d+(?:\.\d+)?")
_LINE_FROM_EQUIP = re.compile(r"^bl0(\d)(?:-|$)")


def az_lower(s: str) -> str:
    s = unicodedata.normalize("NFC", s.replace("İ", "İ"))
    return s.translate(_AZ_LOWER).lower()


def fold(s: str) -> str:
    return az_lower(s).translate(_FOLD)


def compact_date(y: str, m: str, d: str) -> str:
    return f"{int(y):04d}{int(m):02d}{int(d):02d}"


def tokenize(text: str) -> list[str]:
    """Search tokens. Identifiers survive as whole tokens ('wo-20261129-01', 'bl02-pck-07')
    AND as useful parts ('20261129', 'bl02', derived line 'bl-02'); dates become 'YYYYMMDD'."""
    t = fold(text)
    out: list[str] = []
    t = _DATE_ISO.sub(lambda m: " " + compact_date(*m.groups()) + " ", t)
    t = _DATE_DMY.sub(lambda m: " " + compact_date(m.group(3), m.group(2), m.group(1)) + " ", t)
    t = _GROUPED_NUM.sub(lambda m: m.group(0).replace(",", ""), t)
    for tok in _TOKEN.findall(t):
        if "-" in tok:
            out.append(tok)
            parts = tok.split("-")
            out.extend(p for p in parts if len(p) >= 3 and (not p.isalpha() or len(p) >= 3))
            if (m := _LINE_FROM_EQUIP.match(tok)):
                out.append(f"bl-0{m.group(1)}")
        elif tok.isalpha() and len(tok) > STEM_LEN:
            out.append(tok[:STEM_LEN])
        else:
            out.append(tok)
            if (m := _LINE_FROM_EQUIP.match(tok)):
                out.append(f"bl-0{m.group(1)}")
    return out


MONTHS = {"yanvar": 1, "fevral": 2, "mart": 3, "aprel": 4, "may": 5, "iyun": 6, "iyul": 7,
          "avqust": 8, "sentyabr": 9, "oktyabr": 10, "noyabr": 11, "dekabr": 12}


def iso(d: date) -> str:
    return d.isoformat()
