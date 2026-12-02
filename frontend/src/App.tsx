import { useState } from "react";
import { Menu } from "lucide-react";
import { AppProvider, useApp } from "./lib/store";
import Login from "./components/Login";
import Sidebar from "./components/Sidebar";
import Chat from "./components/Chat";
import ReportsView from "./components/ReportsView";
import SourceLibrary from "./components/SourceLibrary";
import Admin from "./components/Admin";
import EvidencePanel from "./components/EvidencePanel";

function Workspace() {
  const { view, panel, role } = useApp();
  const [nav, setNav] = useState(false);   // mobile drawer
  return (
    <div className="flex h-full" data-testid="workspace" onClick={() => nav && setNav(false)}>
      <div className={nav ? "fixed inset-y-0 left-0 z-50 h-full shadow-pop md:static md:shadow-none" : "h-full max-md:hidden"}
        onClick={(e) => { if ((e.target as HTMLElement).closest("button")) setNav(false); e.stopPropagation(); }}><Sidebar /></div>
      {nav && <div className="fixed inset-0 z-40 bg-black/30 md:hidden" aria-hidden />}
      <div className="relative flex min-w-0 flex-1">
        <button onClick={(e) => { e.stopPropagation(); setNav(true); }} aria-label="Menyunu aç"
          className={`absolute left-2 top-2.5 z-10 rounded-lg bg-surface p-2 shadow-card md:hidden ${panel ? "hidden" : ""}`}><Menu className="h-5 w-5" /></button>
        {view === "chat" ? <Chat /> : view === "reports" ? <ReportsView /> : view === "sources" ? <SourceLibrary /> : role === "admin" ? <Admin /> : <Chat />}
        <EvidencePanel />
      </div>
    </div>
  );
}

function Gate() {
  const { user, authChecked } = useApp();
  if (!authChecked) return <div className="grid h-full place-items-center text-sm text-muted" role="status">Yüklənir…</div>;
  return user ? <Workspace /> : <Login />;
}
export default function App() { return <AppProvider><Gate /></AppProvider>; }
