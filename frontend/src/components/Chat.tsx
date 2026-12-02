import { useEffect, useRef, useState } from "react";
import { ArrowRight, Send, Square } from "lucide-react";
import { useApp } from "../lib/store";
import { Logo, useElapsed } from "./common";
import { fmtSeconds } from "../lib/format";
import { AssistantMessage, UserMessage } from "./Messages";

// Example prompts are clickable questions only; every one triggers a REAL backend request.
const EXAMPLES = [
  "29 noyabrda BL-02 niyə dayandı?",
  "Noyabr ayında hansı istehsal xətti ən çox dayanıb?",
  "İstehsal planı ilə faktiki nəticələri müqayisə et.",
  "Noyabr ayı üzrə istehsalat hesabatı hazırla.",
];

function Home() {
  const { send, pending } = useApp();
  return (
    <div className="mx-auto flex h-full max-w-2xl flex-col justify-center px-6 py-10" data-testid="home">
      <h2 className="text-center text-3xl font-semibold tracking-tight text-navy">Müəssisənizin məlumatlarına bir sualla çatın.</h2>
      <p className="mt-3 text-center text-muted">Cavablar sənəd sübutları və SQL hesablamaları ilə təsdiqlənir.</p>
      <div className="mt-9 grid gap-2 sm:grid-cols-2">
        {EXAMPLES.map((q) => (
          <button key={q} onClick={() => send(q)} disabled={!!pending} data-testid="example"
            className="flex items-center justify-between gap-2 rounded-xl border border-line px-4 py-3 text-left text-[14px] text-ink transition hover:border-teal hover:bg-teal-50 disabled:opacity-50">{q}<ArrowRight className="h-4 w-4 shrink-0 text-teal" /></button>
        ))}
      </div>
    </div>
  );
}

function Pending() {
  const { pending, cancel } = useApp();
  const el = useElapsed(pending?.startedAt ?? null);
  if (!pending) return null;
  return (
    <div className="flex items-center gap-3 text-sm text-muted" role="status" aria-live="polite" data-testid="pending">
      <Logo size={26} />
      <span className="flex gap-1"><i className="dot h-2 w-2 rounded-full bg-teal" /><i className="dot h-2 w-2 rounded-full bg-teal" /><i className="dot h-2 w-2 rounded-full bg-teal" /></span>
      <span>Cavab hazırlanır…</span><span className="tabular-nums">{fmtSeconds(el)}</span>
      <button onClick={cancel} className="ml-auto inline-flex items-center gap-1.5 rounded-lg px-2 py-1 hover:bg-slate-100" data-testid="cancel"><Square className="h-3 w-3" /> Ləğv et</button>
    </div>
  );
}

export function Composer() {
  const { send, pending } = useApp();
  const [v, setV] = useState("");
  const ta = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { const el = ta.current; if (el) { el.style.height = "auto"; el.style.height = Math.min(el.scrollHeight, 160) + "px"; } }, [v]);
  const submit = () => { if (v.trim() && !pending) { send(v); setV(""); } };
  return (
    <div className="bg-surface px-4 pb-3 pt-2">
      <div className="mx-auto flex max-w-3xl items-end gap-2 rounded-2xl border border-line bg-surface p-2 shadow-card focus-within:border-teal">
        <textarea ref={ta} value={v} rows={1} onChange={(e) => setV(e.target.value)} aria-label="Sualınızı yazın" data-testid="composer" maxLength={1500}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); } }}
          placeholder="Sual verin…" className="max-h-40 flex-1 resize-none bg-transparent px-2 py-2 text-[15px] focus:outline-none" />
        <button onClick={submit} disabled={!v.trim() || !!pending} aria-label="Göndər" data-testid="send"
          className="grid h-10 w-10 place-items-center rounded-xl bg-teal text-white hover:bg-teal-600 disabled:cursor-not-allowed disabled:opacity-40"><Send className="h-4 w-4" /></button>
      </div>
    </div>
  );
}

export default function Chat() {
  const { active, pending, health, healthError, branding } = useApp();
  const end = useRef<HTMLDivElement>(null);
  const msgs = active?.messages ?? [];
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [msgs.length, pending]);
  const llmOk = health?.llm?.configured;
  return (
    <section className="flex min-w-0 flex-1 flex-col bg-surface" aria-label="Söhbət">
      <header className="flex items-center justify-between gap-3 px-5 py-3">
        <h1 className="min-w-0 truncate pl-10 text-[15px] font-medium text-muted md:pl-0" data-testid="conv-title">{active?.title ?? "Yeni söhbət"}</h1>
        <div className="flex shrink-0 items-center gap-3">
          {/* technical status stays available to the UI/tests but is only visible when something is wrong */}
          {healthError && <span className="inline-flex items-center gap-1.5 text-xs text-amber-800" role="status"><span className="h-1.5 w-1.5 rounded-full bg-amber-500" />Backend əlçatan deyil</span>}
          {!healthError && health && !llmOk && <span className="text-xs text-amber-800" role="status">LLM konfiqurasiya olunmayıb</span>}
          <Logo size={34} />
        </div>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {msgs.length === 0 && !pending ? <Home /> : (
          <div className="mx-auto max-w-3xl space-y-7 px-5 py-4" data-testid="messages">
            {msgs.map((m, i) => m.kind === "user" ? <UserMessage key={m.id} m={m} /> : <AssistantMessage key={m.id} m={m} isLast={i === msgs.length - 1} />)}
            <Pending /><div ref={end} />
          </div>
        )}
      </div>
      <Composer />
      <p className="bg-surface pb-2 text-center text-[11px] text-muted/70" data-testid="dataset-notice" data-backend-status={healthError ? "down" : health ? "ok" : "unknown"} title={healthError ? "Backend əlçatan deyil" : "Backend qoşulub"}>Sintetik demo məlumatı · cavablar mənbələrlə yoxlanılır</p>
      <span className="sr-only">{branding?.app_name}</span>
    </section>
  );
}
