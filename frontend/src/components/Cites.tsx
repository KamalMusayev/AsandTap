import { createContext, useContext, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import type { AnswerBlock, AskResponse } from "../lib/types";
import { citationMap, docTitle, groupBlocks, resolvableIds } from "../lib/citations";
import { useApp } from "../lib/store";

export const RespCtx = createContext<{ response: AskResponse; messageId: string } | null>(null);
const useResp = () => { const c = useContext(RespCtx); if (!c) throw new Error("RespCtx"); return c; };

/** Clickable numbered markers. ONE click opens the evidence panel at the right document/page/highlight. */
export function Cites({ ids }: { ids: number[] }) {
  const { response, messageId } = useResp();
  const { openCitation } = useApp();
  const map = citationMap(response);
  return (
    <>
      {resolvableIds(ids, map).map((n) => {
        const c = map.get(n)!;
        return (
          <button key={n} type="button" data-citation={n} data-evidence-id={c.evidence_id}
            aria-label={`Mənbə ${n}: ${docTitle(c.source_file)}, səhifə ${c.page_number}${c.record_id ? ", " + c.record_id : ""}`}
            title={`${docTitle(c.source_file)} · səh. ${c.page_number}${c.record_id ? " · " + c.record_id : ""}`}
            onClick={() => openCitation(messageId, response, n)}
            className="mx-0.5 inline-flex h-[18px] min-w-[18px] -translate-y-px items-center justify-center rounded border border-teal/50 bg-teal-50 px-1 align-middle text-[11px] font-semibold leading-none text-teal-600 hover:bg-teal hover:text-white">
            {n}
          </button>
        );
      })}
    </>
  );
}

export function CalcCites({ refs }: { refs: string[] }) {
  const { response, messageId } = useResp();
  const { openCalc } = useApp();
  return (
    <>
      {refs.filter((r) => response.calculations.some((c) => c.ref_id === r)).map((r) => (
        <button key={r} type="button" data-calc={r} aria-label={`Hesablama ${r.slice(1)}: metodologiyanı göstər`} title="Hesablama metodologiyası"
          onClick={() => openCalc(messageId, response, r)}
          className="mx-0.5 inline-flex h-[18px] min-w-[18px] -translate-y-px items-center justify-center rounded border border-navy-500/40 bg-slate-100 px-1 align-middle text-[11px] font-semibold leading-none text-navy hover:bg-navy hover:text-white">
          {r}
        </button>
      ))}
    </>
  );
}

const inlineMd = { p: ({ children }: { children?: ReactNode }) => <>{children}</>, a: ({ children }: { children?: ReactNode }) => <>{children}</> };

function BlockText({ b }: { b: AnswerBlock }) {
  const flag = !b.verified ? (b.flags.includes("uncited") ? "Mənbəsiz" : "Zəif dəstək") : null;
  return (
    <span data-block={b.block_id} data-verified={b.verified} className={!b.verified ? "rounded bg-amber-50 px-0.5 underline decoration-amber-400 decoration-dotted underline-offset-4" : ""}>
      <ReactMarkdown components={inlineMd} disallowedElements={["img", "script", "iframe"]} unwrapDisallowed>{b.text}</ReactMarkdown>
      <Cites ids={b.citation_ids} /><CalcCites refs={b.calc_refs} />
      {flag && <span className="ml-1 rounded bg-amber-100 px-1 text-[10px] font-medium text-amber-800" title="Bu cümlə sübutla tam təsdiqlənməyib">{flag}</span>}{" "}
    </span>
  );
}

/** Claim-level rendering: text + markers come from the validated answer_blocks only (no guessing on the client). */
export function AnswerBlocks({ blocks }: { blocks: AnswerBlock[] }) {
  return (
    <div className="space-y-3 text-[15px] leading-relaxed text-ink">
      {groupBlocks(blocks).map((g) => {
        if (g.kind === "heading") return <h4 key={g.group} className="text-base font-semibold">{g.blocks.map((b) => <BlockText key={b.block_id} b={b} />)}</h4>;
        if (g.kind === "bullet") return <ul key={g.group} className="list-disc space-y-1 pl-5">{g.blocks.map((b) => <li key={b.block_id}><BlockText b={b} /></li>)}</ul>;
        if (g.kind === "note") return <p key={g.group} className="rounded-lg bg-slate-50 px-3 py-2 text-sm text-muted">{g.blocks.map((b) => <BlockText key={b.block_id} b={b} />)}</p>;
        return <p key={g.group}>{g.blocks.map((b) => <BlockText key={b.block_id} b={b} />)}</p>;
      })}
    </div>
  );
}
