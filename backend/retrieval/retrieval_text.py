"""Text used for dense + BM25 indexing (derived; never shown to users, never a citation).

= contextual_text
  + table rows: original column headers and cells
  + prose with established record ids: the table row of the SAME record on the SAME page
    (so a maintenance diagnosis chunk also carries 'BL02-PCK-07' / line context from its own work-order row)
Only established record_ids are used - inferred or mentioned ids never create a relationship."""
from __future__ import annotations

EMBED_TEXT_VERSION = "2"


def build_retrieval_texts(chunks: list[dict]) -> list[str]:
    rows: dict[tuple, str] = {}
    for c in chunks:
        if c["chunk_type"] == "table_row":
            for rid in c["record_ids"]:
                rows.setdefault((c["source_file"], c["page_number"], rid), c["text"])
    out = []
    for c in chunks:
        t = c["contextual_text"]
        if c["chunk_type"] == "table_row" and c.get("table"):
            tb = c["table"]
            t += "\nSütunlar: " + ", ".join(tb["headers"]) + "\nXanalar: " + " | ".join(tb["source_cells"])
        elif c["chunk_type"] == "prose":
            extra = list(dict.fromkeys(rows[k] for rid in c["record_ids"]
                                       if (k := (c["source_file"], c["page_number"], rid)) in rows))
            if extra:
                t += "\nƏlaqəli cədvəl sətri (eyni səhifə, eyni qeyd): " + " ".join(extra)
        out.append(t)
    return out
