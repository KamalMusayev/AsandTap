import type { AskResponse, Citation } from "../lib/types";
import { docTitle } from "../lib/citations";
import { useApp } from "../lib/store";
import { FileText } from "lucide-react";

/** Compact source list: one line per PDF page, numbered chips open the exact evidence (one click). */
export default function SourcesList({ citations, messageId, response }: { citations: Citation[]; messageId: string; response: AskResponse }) {
  const { openCitation } = useApp();
  if (!citations.length) return null;
  const groups: { key: string; file: string; page: number; items: Citation[] }[] = [];
  for (const c of citations) {
    const key = `${c.source_file}#${c.page_number}`;
    const g = groups.find((x) => x.key === key);
    if (g) g.items.push(c); else groups.push({ key, file: c.source_file, page: c.page_number, items: [c] });
  }
  return (
    <section aria-label="Mənbələr" data-testid="sources" className="border-t border-line/70 pt-3">
      <ul className="space-y-1">
        {groups.map((g) => (
          <li key={g.key} className="flex items-center gap-2 text-[13px] text-muted" data-source-row>
            <FileText className="h-3.5 w-3.5 shrink-0" />
            <button onClick={() => openCitation(messageId, response, g.items[0].citation_id)} className="truncate text-left text-ink hover:text-teal-600 hover:underline"
              title={g.file}>{docTitle(g.file)} · səh. {g.page}</button>
            <span className="flex shrink-0 gap-1">{g.items.map((c) => (
              <button key={c.evidence_id} onClick={() => openCitation(messageId, response, c.citation_id)} aria-label={`Mənbə ${c.citation_id} aç`} data-source-chip={c.citation_id}
                className="h-[18px] min-w-[18px] rounded border border-teal/40 bg-teal-50 px-1 text-[11px] font-semibold leading-none text-teal-600 hover:bg-teal hover:text-white">{c.citation_id}</button>))}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
