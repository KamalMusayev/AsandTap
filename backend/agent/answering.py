"""LLM answer generation + backend validation.

The model proposes claim-level `answer_blocks` (text + evidence ids). The backend then, for EVERY block and every
structured incident item with the same function:
  1. validates ids (exist, authorised, inside the retrieved context),
  2. checks that numbers/times in the text occur in the cited evidence (or calculation),
  3. tries to RESCUE an unsupported time/number by attaching another context evidence that really contains it,
  4. otherwise removes the claim (never leaves it standing in one field and rejected in another),
  5. flags uncited / weakly supported claims instead of presenting them as verified.
The final `answer` string is assembled from the validated blocks, so all fields stay consistent."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from backend.agent import prompts
from backend.agent.evidence import (CitationValidator, EvidenceContext, has_fact_tokens, support_overlap, ungrounded_numbers,
                                    unsupported_times, unverified_quotes)
from backend.agent.schemas import AnswerBlock, CalcRef, Claim, IncidentAnalysis, IncidentItem, Warning_
from backend.analytics.schemas import AnalyticsResult
from backend.llm.base import LLMClient, LLMError

EV_TOKEN = re.compile(r"ev_[0-9a-f]{16}(?:-\d+)?")
CALC_TOKEN = re.compile(r"calc_[0-9a-f]{16}")
BRACKET = re.compile(r"\[([^\]\[]*(?:ev_|calc_)[^\]\[]*)\]")
SENTENCE = re.compile(r"\S.*?(?:[.!?](?=\s|$|\[)|$)(?:\s*\[[^\]\[]+\])*", re.S)
WEAK_OVERLAP = 0.2


@dataclass
class Generated:
    answer: str | None = None
    answer_blocks: list[AnswerBlock] = field(default_factory=list)
    answer_format: str = "none"
    claims: list[Claim] = field(default_factory=list)
    incident: IncidentAnalysis | None = None
    calc_refs: list[CalcRef] = field(default_factory=list)
    warnings: list[Warning_] = field(default_factory=list)
    clarification_question: str | None = None
    insufficient: bool = False
    uncertainty_notes: list[str] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    llm_ms: float | None = None
    model: str | None = None


def parse_json_object(text: str) -> dict:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        obj = json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", t, re.S)
        if not m:
            raise ValueError("no JSON object in model output")
        obj = json.loads(m.group(0))
    if not isinstance(obj, dict):
        raise ValueError("model output is not a JSON object")
    return obj


class Answerer:
    def __init__(self, llm: LLMClient):
        self.llm = llm

    def _call(self, system: str, user: str) -> tuple[dict, dict, float]:
        res = self.llm.complete_json(system, user)
        try:
            return parse_json_object(res.text), res.usage, res.latency_ms
        except (ValueError, json.JSONDecodeError):
            res2 = self.llm.complete_json(system, user + "\n\nƏvvəlki cavab etibarlı JSON deyildi. Yalnız sxemə uyğun bir JSON obyekti qaytar.")
            try:
                return parse_json_object(res2.text), res2.usage, res.latency_ms + res2.latency_ms
            except (ValueError, json.JSONDecodeError) as e:
                raise LLMError("bad_response", "LLM output was not valid JSON") from e

    def generate(self, question: str, *, ctx: EvidenceContext | None, calcs: list[AnalyticsResult], resolved: dict,
                 format_hint: str, validator: CitationValidator) -> Generated:
        self._question = question
        user = prompts.render_user_prompt(question, ctx=ctx, calcs=calcs, resolved=resolved, format_hint=format_hint)
        raw, usage, ms = self._call(prompts.SYSTEM_PROMPT, user)
        snapshot = dict(validator._numbers)
        g = self._validate(raw, ctx, calcs, validator)
        if not any(b.kind != "heading" for b in g.answer_blocks) and not g.insufficient:
            # Nothing factual survived validation (e.g. the model rounded a figure). Retry ONCE, telling it why; keep whichever is better.
            why = "; ".join(w.message[:110] for w in g.warnings if w.code not in ("empty_answer",))[:600]
            hint = ("\n\nƏvvəlki cavabdakı iddialar yoxlamadan keçmədi" + (f" ({why})" if why else "") + ". Rəqəmləri və vaxtları hesablamada/sübutda olduğu kimi, "
                    "yuvarlaqlaşdırmadan yaz; hər iddianı verilmiş evidence_ids/calc_ids ilə bağla.")
            try:
                raw2, usage2, ms2 = self._call(prompts.SYSTEM_PROMPT, user + hint)
            except LLMError:
                raw2 = None
            if raw2 is not None:
                kept = dict(validator._numbers)
                validator._numbers.clear(); validator._numbers.update(snapshot)
                g2 = self._validate(raw2, ctx, calcs, validator)
                if any(b.kind != "heading" for b in g2.answer_blocks):
                    g2.warnings = [*g.warnings, *g2.warnings]
                    g, usage, ms = g2, usage2, ms + ms2
                else:
                    validator._numbers.clear(); validator._numbers.update(kept)   # keep the first attempt's state
        g.usage, g.llm_ms, g.model = usage, ms, getattr(self.llm, "model", None)
        return g

    # ------------------------------------------------------------------ raw -> candidate blocks
    @staticmethod
    def _raw_blocks(raw: dict) -> list[dict]:
        blocks = raw.get("answer_blocks")
        if isinstance(blocks, list) and blocks:
            out = []
            for i, b in enumerate(blocks):
                if isinstance(b, dict) and isinstance(b.get("text"), str) and b["text"].strip():
                    kind = b.get("kind") if b.get("kind") in ("heading", "paragraph", "bullet", "note") else "paragraph"
                    ev = [x for x in (b.get("evidence_ids") or []) if isinstance(x, str)]
                    cc = [x for x in (b.get("calc_ids") or []) if isinstance(x, str)]
                    # stray inline markers inside the text are treated as additional references
                    for m in BRACKET.finditer(b["text"]):
                        ev += EV_TOKEN.findall(m.group(1))
                        cc += CALC_TOKEN.findall(m.group(1))
                    out.append({"kind": kind, "text": BRACKET.sub("", b["text"]).strip(), "ev": ev, "calc": cc,
                                "group": b.get("group") if isinstance(b.get("group"), int) else None})
            return out
        ans = raw.get("answer")
        if not isinstance(ans, str) or not ans.strip():
            return []
        out = []
        for gi, para in enumerate(p for p in re.split(r"\n\s*\n|\n(?=\s*[-*•]\s)", ans) if p.strip()):
            bullet = bool(re.match(r"\s*[-*•]\s", para))
            para = re.sub(r"^\s*[-*•]\s+", "", para)
            for m in SENTENCE.finditer(para.strip()):
                chunk = m.group(0)
                ev = EV_TOKEN.findall(" ".join(BRACKET.findall(chunk)))
                cc = CALC_TOKEN.findall(" ".join(BRACKET.findall(chunk)))
                text = re.sub(r"\s+", " ", BRACKET.sub("", chunk)).strip()
                if text:
                    out.append({"kind": "bullet" if bullet else "paragraph", "text": text, "ev": ev, "calc": cc, "group": gi})
        return out

    # ------------------------------------------------------------------ validation
    def _validate(self, raw: dict, ctx, calcs, v: CitationValidator, calc_no: dict | None = None) -> Generated:
        g = Generated()
        W = g.warnings
        calc_ids = {c.calc_id: c for c in calcs}
        calc_no = {} if calc_no is None else calc_no     # callers (reports) may share one numbering across many calls
        ctx_ev = {e["evidence_id"]: e["evidence_text"] for it in (ctx.items if ctx else []) if it.citable for e in it.chunk["evidence"]}
        ctx_rec = {e["evidence_id"]: it.chunk["record_ids"] for it in (ctx.items if ctx else []) for e in it.chunk["evidence"]}

        def valid_ev(ids, where: str) -> list[str]:
            out = []
            for i in ids or []:
                if not isinstance(i, str) or i in out:
                    continue
                ok, why = v.check(i)
                if ok:
                    out.append(i)
                else:
                    W.append(Warning_(code="invalid_citation_removed", message=f"{where}: {i} rədd edildi ({why})"))
            return out

        def calc_ref(cid: str) -> str | None:
            if cid not in calc_ids:
                W.append(Warning_(code="invalid_calc_reference", message=f"naməlum hesablama {cid} rədd edildi"))
                return None
            calc_no.setdefault(cid, len(calc_no) + 1)
            return f"H{calc_no[cid]}"

        def calc_texts(cids) -> list[str]:
            out = []
            for c in cids:
                if c in calc_ids:
                    r = calc_ids[c]
                    out.append(json.dumps([r.summary, [m.model_dump() for m in r.metrics], r.table.rows], ensure_ascii=False, default=str))
                    out.append(f"{r.period.date_from} {r.period.date_to}")
            return out

        def ground(text: str, ev: list[str], cids: list[str], where: str, restate_ok: bool = False):
            """-> (evidence_ids, ok). Rescues unsupported times/numbers with other context evidence; else not ok.
            restate_ok: an uncited NOTE may repeat figures the USER wrote in the question (e.g. to correct a false premise)."""
            texts = [v.store.evidence[e]["evidence_text"] for e in ev] + calc_texts(cids)
            if restate_ok and not ev and not cids:
                texts.append(getattr(self, "_question", ""))
            miss_t, miss_n = unsupported_times(text, texts), ungrounded_numbers(text, texts, min_digits=2)
            if not (miss_t or miss_n):
                return ev, True
            need = " ".join(miss_t + miss_n)
            if not ev and not cids:      # nothing cited: never attach support to a claim just because a number matches
                W.append(Warning_(code="unsupported_claim_removed", message=f"{where}: sübutsuz iddia '{need}' ehtiva edir; çıxarıldı: {text[:70]}"))
                return ev, False
            same_rec = {r for e in ev for r in ctx_rec.get(e, [])}
            cands = [e for e, t in ctx_ev.items() if e not in ev and v.check(e)[0]
                     and not unsupported_times(" ".join(miss_t), [t]) and not ungrounded_numbers(" ".join(miss_n), [t], 1)]
            cands.sort(key=lambda e: (0 if same_rec & set(ctx_rec.get(e, [])) else 1))
            if cands:
                W.append(Warning_(code="citation_added", message=f"{where}: '{need}' üçün dəstəkləyən sübut avtomatik bağlandı"))
                return ev + [cands[0]], True
            W.append(Warning_(code="unsupported_claim_removed", message=f"{where}: '{need}' göstərilən/mövcud sübutda yoxdur; iddia çıxarıldı: {text[:70]}"))
            return ev, False

        # ---- answer blocks
        group_map: dict = {}
        for b in self._raw_blocks(raw):
            kind, text = b["kind"], b["text"]
            ev = valid_ev(b["ev"], f"cavab ({text[:30]}…)")
            refs_ids = [c for c in b["calc"] if isinstance(c, str)]
            refs_ids = [c for c in dict.fromkeys(refs_ids) if c in calc_ids or W.append(Warning_(code="invalid_calc_reference", message=f"naməlum hesablama {c} rədd edildi"))]
            flags: list[str] = []
            factual = kind != "heading" and (kind != "note" or has_fact_tokens(text))
            if factual:
                before = list(ev)
                ev, ok = ground(text, ev, refs_ids, "cavab", restate_ok=(kind == "note"))
                if not ok:
                    continue
                if ev != before:
                    flags.append("citation_added")
            verified = True
            if factual and not ev and not refs_ids:
                verified = False
                flags.append("uncited")
                W.append(Warning_(code="uncited_claim", message=f"mənbəsiz iddia 'təsdiqlənməmiş' kimi işarələndi: {text[:80]}"))
            elif factual and ev and not refs_ids and support_overlap(text, [v.store.evidence[e]["evidence_text"] for e in ev]) < WEAK_OVERLAP:
                verified = False
                flags.append("weak_support")
                W.append(Warning_(code="weak_support", message=f"göstərilən sübut iddianı zəif dəstəkləyir: {text[:80]}"))
            gk = b["group"] if b["group"] is not None else ("solo", len(g.answer_blocks))
            gid = group_map.setdefault(gk, len(group_map))
            if kind == "note":
                flags.append("note")
            g.answer_blocks.append(AnswerBlock(
                block_id=len(g.answer_blocks), group=gid, kind=kind, text=text,
                citation_ids=[v.number(e) for e in ev], calc_refs=[r for r in (calc_ref(c) for c in refs_ids) if r],
                verified=verified, flags=flags))

        if g.answer_blocks:
            g.answer = assemble_answer(g.answer_blocks)
        fmt = raw.get("answer_format")
        g.answer_format = fmt if fmt in ("conversational", "incident_analysis", "analytics_summary") else "conversational"

        def texts_for(nums: list[int]) -> list[str]:
            by_n = {n: eid for eid, n in v._numbers.items()}
            return [v.store.evidence[by_n[n]]["evidence_text"] for n in nums if n in by_n]

        # ---- claims (secondary list)
        for c in raw.get("claims") or []:
            if not isinstance(c, dict) or not isinstance(c.get("text"), str):
                continue
            ev = valid_ev(c.get("evidence_ids"), "iddia")
            nums = [v.number(e) for e in ev]
            refs = [r for r in (calc_ref(x) for x in (c.get("calc_ids") or []) if isinstance(x, str)) if r]
            status = c.get("status") if c.get("status") in ("confirmed", "preliminary", "unverified", "calculated") else "unverified"
            if status in ("confirmed", "preliminary") and not nums:
                W.append(Warning_(code="claim_without_support", message=f"sübutsuz iddia 'unverified' olaraq işarələndi: {c['text'][:80]}"))
                status = "unverified"
            if status == "calculated" and not refs:
                status = "unverified"
                W.append(Warning_(code="claim_without_support", message=f"hesablama istinadı olmayan iddia: {c['text'][:80]}"))
            bad = ungrounded_numbers(c["text"], texts_for(nums) + calc_texts([x for x in (c.get("calc_ids") or []) if isinstance(x, str)]))
            if bad and status != "unverified":
                W.append(Warning_(code="ungrounded_number", message=f"iddiadakı rəqəm(lər) {bad} göstərilən mənbədə tapılmadı; 'unverified': {c['text'][:80]}"))
                status = "unverified"
            g.claims.append(Claim(text=c["text"], status=status, citation_ids=nums, calc_refs=refs))

        ia = raw.get("incident_analysis")
        if isinstance(ia, dict):
            g.incident = self._incident(ia, valid_ev, ground, v, W)
            if not g.answer_blocks and g.incident:
                # The model put everything into incident_analysis and left answer_blocks empty. Build the readable answer ONLY from the
                # already-validated incident items (same citations, nothing new is introduced).
                inc, items = g.incident, []
                if inc.confirmed_cause:
                    items.append(inc.confirmed_cause)
                if inc.downtime and inc.downtime.get("duration_minutes") is not None:
                    d = inc.downtime
                    rng = f" ({d.get('start')}–{d.get('end')})" if d.get("start") and d.get("end") else ""
                    items.append(IncidentItem(text=f"Dayanma müddəti {d['duration_minutes']} dəqiqə{rng} olub.", time=None, status=None, citation_ids=d.get("citation_ids") or []))
                items += inc.repair_actions[:2]
                for gi, it in enumerate(items):
                    g.answer_blocks.append(AnswerBlock(block_id=len(g.answer_blocks), group=gi, kind="paragraph", text=it.text.rstrip(".") + ".",
                                                       citation_ids=it.citation_ids, calc_refs=[], verified=True, flags=["from_incident_analysis"]))
                if g.answer_blocks:
                    g.answer = assemble_answer(g.answer_blocks)

        if g.answer:
            bad_q = unverified_quotes(g.answer, list(ctx_ev.values()))
            if bad_q:
                W.append(Warning_(code="quote_not_verbatim", message=f"{len(bad_q)} dırnaq içi mətn mənbədə verbatim tapılmadı"))
        g.calc_refs = [CalcRef(ref_id=f"H{n}", calc_id=cid, title=calc_ids[cid].title, metric=calc_ids[cid].metric)
                       for cid, n in sorted(calc_no.items(), key=lambda kv: kv[1])]
        g.insufficient = bool(raw.get("insufficient_evidence"))
        g.uncertainty_notes = [x for x in (raw.get("uncertainty_notes") or []) if isinstance(x, str)]
        cq = raw.get("clarification_question")
        g.clarification_question = cq if isinstance(cq, str) and cq.strip() else None
        if not g.answer:
            W.append(Warning_(code="empty_answer", message="Model cavab mətni qaytarmadı"))
        return g

    def _incident(self, ia: dict, valid_ev, ground, v: CitationValidator, W) -> IncidentAnalysis:
        def item(d, text_key="text", with_time=False, status=None, where="") -> IncidentItem | None:
            if not isinstance(d, dict) or not isinstance(d.get(text_key), str):
                return None
            ev = valid_ev(d.get("evidence_ids"), where)
            if not ev:
                W.append(Warning_(code="incident_item_removed", message=f"{where}: etibarlı sübutu olmadığı üçün element çıxarıldı: {d[text_key][:70]}"))
                return None
            t = d.get("time") if with_time and isinstance(d.get("time"), str) else None
            ev, ok = ground(" ".join(filter(None, [d[text_key], t])), ev, [], where)
            if not ok:
                return None
            return IncidentItem(text=d[text_key], time=t, status=d.get("status") if isinstance(d.get("status"), str) else status,
                                citation_ids=[v.number(e) for e in ev])

        out = IncidentAnalysis(title=ia.get("title") if isinstance(ia.get("title"), str) else None,
                               summary=ia.get("summary") if isinstance(ia.get("summary"), str) else None)
        cc = ia.get("confirmed_cause")
        if isinstance(cc, dict):
            out.confirmed_cause = item(cc, where="təsdiqlənmiş səbəb", status="confirmed")
            if out.confirmed_cause is None:
                W.append(Warning_(code="confirmed_cause_unsupported", message="Təsdiqlənmiş səbəb sübutsuz olduğu üçün çıxarıldı"))
        out.first_symptoms = [x for x in (item(d, with_time=True, where="ilkin əlamət") for d in ia.get("first_symptoms") or []) if x]
        tl = []
        for d in ia.get("timeline") or []:
            if isinstance(d, dict) and isinstance(d.get("event"), str):
                it = item({"text": d["event"], "time": d.get("time"), "evidence_ids": d.get("evidence_ids")}, with_time=True, where="xronologiya")
                if it:
                    tl.append(it)
        out.timeline = sorted(tl, key=lambda x: x.time or "99:99")
        out.repair_actions = [x for x in (item(d, where="təmir") for d in ia.get("repair_actions") or []) if x]
        out.operational_impact = [x for x in (item(d, where="təsir", status="unverified") for d in ia.get("operational_impact") or []) if x]
        out.unverified_observations = [x for x in (item(d, where="təsdiqlənməmiş müşahidə", status="unverified") for d in ia.get("unverified_observations") or []) if x]
        dt = ia.get("downtime")
        if isinstance(dt, dict):
            ev = valid_ev(dt.get("evidence_ids"), "dayanma")
            dur = dt.get("duration_minutes")
            txt = f"{dur if dur is not None else ''} {dt.get('start') or ''} {dt.get('end') or ''}"
            ok = False
            if ev:
                ev, ok = ground(txt, ev, [], "dayanma")
            if ok:
                out.downtime = {"duration_minutes": dur, "start": dt.get("start"), "end": dt.get("end"),
                                "citation_ids": [v.number(e) for e in ev]}
            else:
                W.append(Warning_(code="downtime_unsupported", message="Dayanma müddəti/vaxtları göstərilən sübutla təsdiqlənmədi; çıxarıldı"))
        out.evidence_gaps = [x for x in (ia.get("evidence_gaps") or []) if isinstance(x, str)]
        return out


def assemble_answer(blocks: list[AnswerBlock]) -> str:
    """Plain-text/markdown answer with [n]/[Hn] markers, built ONLY from validated blocks."""
    paras: dict[int, list[AnswerBlock]] = {}
    for b in blocks:
        paras.setdefault(b.group, []).append(b)
    out = []
    for grp in paras.values():
        parts = []
        for b in grp:
            mk = "".join(f"[{n}]" for n in b.citation_ids) + "".join(f"[{r}]" for r in b.calc_refs)
            t = f"{b.text} {mk}".strip()
            parts.append(f"**{t}**" if b.kind == "heading" else (f"- {t}" if b.kind == "bullet" else t))
        out.append("\n".join(parts) if grp[0].kind == "bullet" else " ".join(parts))
    return "\n\n".join(out)
