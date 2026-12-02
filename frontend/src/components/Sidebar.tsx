import { useMemo, useState } from "react";
import { BarChart3, ChevronDown, ChevronsLeft, ChevronsRight, FileText, Layers, MessageSquare, Pencil, Plus, Search, Shield, Trash2, LogOut } from "lucide-react";
import { useApp } from "../lib/store";
import { roleLabel } from "../lib/roles";
import { useEffect } from "react";
import { Logo } from "./common";

const pad = (n: number) => String(n).padStart(2, "0");
const stamp = (t: number) => { const d = new Date(t); return `${pad(d.getDate())}.${pad(d.getMonth() + 1)} ${pad(d.getHours())}:${pad(d.getMinutes())}`; };

export default function Sidebar() {
  const a = useApp();
  const [q, setQ] = useState("");
  const [menu, setMenu] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const list = useMemo(() => [...a.summaries].sort((x, y) => y.updatedAt - x.updatedAt)
    .filter((c) => !q || c.title.toLowerCase().includes(q.toLowerCase())), [a.summaries, q]);
  useEffect(() => { void a.refreshConversations(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const activeId = a.active?.id ?? null;
  const col = a.sidebarCollapsed;
  return (
    <aside className={`flex h-full shrink-0 flex-col bg-navy text-slate-200 transition-[width] ${col ? "w-[68px]" : "w-[272px]"}`} aria-label="Yan panel">
      <div className="flex items-center gap-3 p-4">
        <Logo size={36} />
        {!col && <div className="min-w-0"><p className="truncate text-lg font-bold text-white">{a.branding?.app_name}</p>
          <p className="truncate text-[11px] text-slate-300">{a.branding?.tagline}</p></div>}
      </div>
      <div className="px-3">
        <button onClick={a.newConversation} data-testid="new-chat" title="Yeni söhbət"
          className="flex w-full items-center justify-center gap-2 rounded-lg bg-teal px-3 py-2.5 text-sm font-medium text-white hover:bg-teal-600">
          <Plus className="h-4 w-4" />{!col && "Yeni söhbət"}</button>
      </div>
      <nav className="mt-3 space-y-1 px-3 text-sm">
        <NavBtn icon={MessageSquare} label="Söhbətlər" active={a.view === "chat"} col={col} onClick={() => a.setView("chat")} />
        <NavBtn icon={BarChart3} label="Hesabatlar" active={a.view === "reports"} col={col} onClick={() => a.setView("reports")} />
        <NavBtn icon={Layers} label="Məlumat mənbələri" active={a.view === "sources"} col={col} onClick={() => a.setView("sources")} />
        {a.role === "admin" && <NavBtn icon={Shield} label="İdarəetmə" active={a.view === "admin"} col={col} onClick={() => a.setView("admin")} />}
      </nav>
      {!col && (
        <>
          <div className="mx-3 mt-3 flex items-center gap-2 rounded-lg bg-white/10 px-3 py-2">
            <Search className="h-4 w-4 text-slate-400" />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Söhbətlərdə axtar…" aria-label="Söhbətlərdə axtar"
              className="w-full bg-transparent text-sm text-white placeholder:text-slate-400 focus:outline-none" />
          </div>
          <p className="mt-4 px-4 text-[11px] font-semibold uppercase tracking-wide text-slate-400">Son söhbətlər</p>
          <ul className="mt-1 min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-2" data-testid="conv-list">
            {list.length === 0 && <li className="px-3 py-2 text-xs text-slate-400">Hələ söhbət yoxdur</li>}
            {list.map((c) => (
              <li key={c.id} className={`group flex items-center rounded-lg ${activeId === c.id && a.view === "chat" ? "bg-white/15" : "hover:bg-white/10"}`}>
                {editing === c.id ? (
                  <input autoFocus value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Söhbətin adı"
                    onBlur={() => { void a.rename(c.id, draft); setEditing(null); }}
                    onKeyDown={(e) => { if (e.key === "Enter") { void a.rename(c.id, draft); setEditing(null); } if (e.key === "Escape") setEditing(null); }}
                    className="m-1 w-full rounded bg-white/90 px-2 py-1 text-sm text-ink" />
                ) : (
                  <>
                    <button onClick={() => { a.setView("chat"); void a.select(c.id); }} className="min-w-0 flex-1 px-3 py-2 text-left">
                      <p className="truncate text-sm text-white">{c.title}</p>
                      <p className="text-[11px] text-slate-400">{stamp(c.updatedAt)}</p>
                    </button>
                    <button aria-label="Adını dəyiş" onClick={() => { setEditing(c.id); setDraft(c.title); }} className="hidden p-1.5 text-slate-300 hover:text-white group-hover:block"><Pencil className="h-3.5 w-3.5" /></button>
                    <button aria-label="Söhbəti sil" onClick={() => { if (confirm("Bu söhbət silinsin?")) void a.remove(c.id); }} className="mr-1 hidden p-1.5 text-slate-300 hover:text-red-300 group-hover:block"><Trash2 className="h-3.5 w-3.5" /></button>
                  </>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
      {col && <div className="flex-1" />}
      <div className="relative border-t border-white/10 p-3">
        {menu && (
          <div className={`absolute bottom-16 left-3 z-50 rounded-lg bg-white p-1 text-ink shadow-pop ${col ? "w-40" : "right-3"}`}>
            <button onClick={() => void a.logout()} data-testid="logout" className="flex w-full items-center gap-2 rounded-md px-3 py-2 text-sm hover:bg-slate-50"><LogOut className="h-4 w-4" /> Çıxış</button>
          </div>
        )}
        <button onClick={() => setMenu((v) => !v)} aria-label="İstifadəçi menyusu" data-testid="user-menu"
          className="flex w-full items-center gap-3 rounded-lg p-1.5 text-left hover:bg-white/10">
          <span className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-white/15 text-sm font-semibold text-white">{(a.user?.display_name || a.user?.username || "?").charAt(0).toUpperCase()}</span>
          {!col && <><span className="min-w-0 flex-1"><span className="block truncate text-sm font-medium text-white" data-testid="user-name">{a.user?.display_name || a.user?.username}</span>
            <span className="block truncate text-[11px] text-slate-400" data-testid="user-role">{roleLabel(a.role ?? "")} · {a.user?.username}</span></span><ChevronDown className="h-4 w-4 text-slate-400" /></>}
        </button>
        <div className="mt-2 flex items-center justify-end text-slate-400">
          <button onClick={() => a.setSidebarCollapsed(!col)} aria-label={col ? "Paneli aç" : "Paneli yığ"} className="p-1 hover:text-white">
            {col ? <ChevronsRight className="h-4 w-4" /> : <ChevronsLeft className="h-4 w-4" />}</button>
        </div>
      </div>
    </aside>
  );
}

function NavBtn({ icon: Icon, label, active, col, onClick, disabled, hint, badge }: { icon: typeof FileText; label: string; active?: boolean; col: boolean; onClick?: () => void; disabled?: boolean; hint?: string; badge?: number }) {
  return (
    <button onClick={onClick} disabled={disabled} title={label}
      className={`flex w-full items-center gap-3 rounded-lg px-3 py-2 ${active ? "bg-white/15 text-white" : "text-slate-300 hover:bg-white/10"} ${disabled ? "cursor-not-allowed opacity-50" : ""}`}>
      <Icon className="h-[18px] w-[18px] shrink-0" />{!col && <span className="flex-1 text-left">{label}</span>}
      {!col && badge ? <span className="rounded-full bg-teal px-1.5 text-[11px] text-white">{badge}</span> : null}
      {!col && hint ? <span className="text-[10px] text-slate-400">{hint}</span> : null}
    </button>
  );
}
