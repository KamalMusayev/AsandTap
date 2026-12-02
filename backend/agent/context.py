"""Bounded conversation context: resolved entities (not raw history) + follow-up resolution.

A follow-up ("Bəs təmir nə qədər vaxt çəkdi?") is detected only when the question has NO explicit date/line/record of its own
AND contains an anaphoric cue (or is very short). Explicit constraints always win; topic changes never inherit old filters.
Previously generated answers are never evidence: only entities are carried, the retrieval is re-run and re-authorised."""
from __future__ import annotations

import re
from collections import Counter

from backend.retrieval.query import parse_query
from backend.retrieval.text_norm import fold

ANAPHORA = re.compile(r"\b(bes|hemin|bu hadise|o hadise|bu dayanma|o dayanma|onun|bunun|bu xett|hemin xett|hemin dovr|bu dovr|bu analiz|"
                      r"evvelki|yuxaridaki|bu esasinda|buna gore|buna esasen|davam et|bu temir|o temir|bu hesabat)\b")
_LINE = re.compile(r"\bBL-0\d\b")
_DT = re.compile(r"^DT-(\d{4})(\d{2})(\d{2})-\d{2}$")


def empty_state() -> dict:
    return {"incident": None, "scope": None, "calcs": [], "last_question": None, "last_intent": None}


def is_followup(question: str, ref_date: str) -> bool:
    pq = parse_query(question, ref_date)
    if pq.has_date or pq.lines or pq.record_ids or pq.equipment_ids:
        return False                                   # explicit constraints in the new question take precedence
    f = fold(question)
    return bool(ANAPHORA.search(f)) or len(f.split()) <= 4


def resolve_followup(question: str, state: dict | None, ref_date: str) -> tuple[str, dict]:
    """-> (effective_question, info). Entities are appended in a form the existing parsers understand."""
    info = {"followup": False, "used": None}
    if not state or not is_followup(question, ref_date):
        return question, info
    inc, scope = state.get("incident"), state.get("scope")
    f = fold(question)
    wants_scope = bool(re.search(r"\b(statistika|muqayise|dovr|ay|hesabat|trend|dinamika|ortalama|cemi|umumi)\b", f)) and not re.search(r"hadise|temir|niye|sebeb", f)
    if inc and not (wants_scope and scope and not re.search(r"hadise", f)):
        parts = []
        d = inc.get("date")
        if d:
            parts.append(f"tarix {d.split('-')[2]}.{d.split('-')[1]}.{d.split('-')[0]} ({d})")
        if inc.get("line"):
            parts.append(f"xətt {inc['line']}")
        ids = [i for i in inc.get("record_ids", []) if i][:6]
        if ids:
            parts.append("qeydlər " + ", ".join(ids))
        info = {"followup": True, "used": "incident", "entities": inc}
        return f"{question} [Kontekst: {'; '.join(parts)}]", info
    if scope:
        p = scope.get("period") or {}
        parts = []
        if p.get("date_from") and p.get("date_to"):
            parts.append(f"{p['date_from']} ilə {p['date_to']} arasında")
        if scope.get("lines"):
            parts.append("xətt " + ", ".join(scope["lines"]))
        if parts:
            info = {"followup": True, "used": "scope", "entities": scope}
            return f"{question} [Kontekst: {' '.join(parts)}]", info
    return question, info


def update_state(state: dict | None, question: str, response: dict, ref_date: str) -> dict:
    """Derive resolved entities from the validated response (citations/analytics), not from model prose."""
    st = {**empty_state(), **(state or {})}
    st["last_question"], st["last_intent"] = question[:300], response.get("intent")
    cites = response.get("citations") or []
    ia = response.get("incident_analysis")
    pq = parse_query(re.sub(r"\[Kontekst:.*?\]", "", question), ref_date)
    if cites and response.get("intent") in ("document_qa", "combined") and (ia or pq.record_ids or pq.has_date):
        # the incident = the date most supported by the validated citations, unless the user named one explicitly
        dates = Counter(c["date"] for c in cites)
        date = (pq.dates[0] if len(pq.dates) == 1 else dates.most_common(1)[0][0])
        same = [c for c in cites if c["date"] == date]
        ids = []
        for c in same:
            if c.get("record_id") and c["record_id"] not in ids:
                ids.append(c["record_id"])
        lines = Counter(m for c in same for m in _LINE.findall(c["evidence_text"]))
        line = pq.lines[0] if pq.lines else (lines.most_common(1)[0][0] if lines else None)
        dt = next((i for i in ids if _DT.match(i)), None)
        st["incident"] = {"date": date, "line": line, "record_ids": ids[:8], "downtime_id": dt}
    an = response.get("analytics") or []
    if an:
        a0 = an[0]
        st["scope"] = {"period": {"date_from": a0["period"]["date_from"], "date_to": a0["period"]["date_to"]},
                       "lines": a0["filters"].get("lines") or []}
        st["calcs"] = [{"calc_id": a["calc_id"], "metric": a["metric"]} for a in an][:6]
    return st
