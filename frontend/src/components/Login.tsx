import { useEffect, useState } from "react";
import { Loader2, LogIn } from "lucide-react";
import { useApp } from "../lib/store";
import * as api from "../lib/api";
import { ApiError } from "../lib/api";
import { Logo } from "./common";

function errText(x: unknown): string {
  const a = x as ApiError;
  return a.status === 429 ? "Çox sayda uğursuz cəhd. Bir az sonra yenidən cəhd edin."
    : a.status === 401 ? "İstifadəçi adı və ya parol yanlışdır."
    : !a.status ? "Backend ilə əlaqə qurulmadı." : a.message;
}

export default function Login() {
  const { branding, health, login, demoLogin } = useApp();
  const [demo, setDemo] = useState<api.DemoAccount[]>([]);
  const [u, setU] = useState("");
  const [p, setP] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  // Local hackathon demo mode is announced by the backend only when explicitly enabled (DEMO_LOGIN_ENABLED + loopback).
  useEffect(() => { const ac = new AbortController(); api.getDemoAccounts(ac.signal).then((r) => setDemo(r.enabled ? r.accounts : [])).catch(() => setDemo([])); return () => ac.abort(); }, []);
  const showDemo = demo.length > 0;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy("form"); setErr(null);
    try { await login(u.trim(), p); } catch (x) { setErr(errText(x)); setP(""); } finally { setBusy(null); }
  };
  const enter = async (name: string) => {
    if (busy || !name.trim()) return;
    setBusy("demo"); setErr(null);
    try { await demoLogin(name.trim()); } catch (x) { setErr(errText(x)); } finally { setBusy(null); }
  };

  return (
    <div className="grid h-full place-items-center overflow-auto bg-surface p-6">
      <main className="w-full max-w-sm py-8 text-center">
        <Logo size={128} large className="mx-auto" />
        <h1 className="mt-5 text-3xl font-bold tracking-tight text-navy">{branding?.app_name ?? "AsandTap"}</h1>
        <p className="mt-1 text-muted">{branding?.tagline}</p>

        {showDemo ? (
          <form onSubmit={(e) => { e.preventDefault(); void enter(u); }} className="mt-9 text-left" data-testid="demo-login" noValidate>
            <label htmlFor="demo-user" className="block text-sm font-medium">İstifadəçi adı</label>
            <input id="demo-user" value={u} onChange={(e) => { setU(e.target.value); setErr(null); }} autoComplete="off" autoFocus placeholder="Username daxil edin" data-testid="demo-username"
              className="mt-1.5 w-full rounded-lg border border-line px-3 py-2.5 text-sm focus:border-teal focus:outline-none" />
            <p className="mt-4 text-sm text-muted">Tövsiyə olunan hesablar</p>
            <div className="mt-2 flex flex-wrap gap-2">
              {demo.map((a) => (
                <button type="button" key={a.role} onClick={() => { setU(a.role); setErr(null); }} data-testid={`demo-role-${a.role}`}
                  className={"rounded-full border px-3 py-1 text-sm text-teal-600 hover:border-teal hover:bg-teal-50 " + (u.trim().toLowerCase() === a.role ? "border-teal bg-teal-50" : "border-line bg-surface")}>{a.role}</button>
              ))}
            </div>
            {err && <p role="alert" data-testid="login-error" className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">{err}</p>}
            <button type="submit" disabled={!!busy || !u.trim()} data-testid="demo-submit"
              className="mt-5 flex w-full items-center justify-center gap-2 rounded-lg bg-teal px-4 py-2.5 font-medium text-white hover:bg-teal-600 disabled:cursor-not-allowed disabled:opacity-60">
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <LogIn className="h-4 w-4" />} Daxil ol</button>
          </form>
        ) : (
          <form onSubmit={submit} className="mt-9 text-left" data-testid="login-form" noValidate>
            <label htmlFor="login-user" className="block text-sm font-medium">İstifadəçi adı və ya e-poçt</label>
            <input id="login-user" value={u} onChange={(e) => setU(e.target.value)} autoComplete="username" autoFocus required data-testid="login-user"
              className="mt-1.5 w-full rounded-lg border border-line px-3 py-2.5 text-sm focus:border-teal focus:outline-none" />
            <label htmlFor="login-pass" className="mt-4 block text-sm font-medium">Parol</label>
            <input id="login-pass" type="password" value={p} onChange={(e) => setP(e.target.value)} autoComplete="current-password" required data-testid="login-pass"
              className="mt-1.5 w-full rounded-lg border border-line px-3 py-2.5 text-sm focus:border-teal focus:outline-none" />
            {err && <p role="alert" data-testid="login-error" className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">{err}</p>}
            <button type="submit" disabled={!!busy || !u || !p} data-testid="login-submit"
              className="mt-5 flex w-full items-center justify-center gap-2 rounded-lg bg-teal px-4 py-2.5 font-medium text-white hover:bg-teal-600 disabled:cursor-not-allowed disabled:opacity-60">
              {busy === "form" ? <Loader2 className="h-4 w-4 animate-spin" /> : <LogIn className="h-4 w-4" />} {busy === "form" ? "Yoxlanılır…" : "Daxil ol"}</button>
          </form>
        )}
        <p className="mt-10 text-center text-xs text-muted/80" data-testid="dataset-notice">{health?.dataset_notice ?? "Bu, sintetik demo məlumatdır."}</p>
        {health === null && <p className="mt-2 text-center text-xs text-red-700">Backend ilə əlaqə yoxdur. Serveri işə salın.</p>}
      </main>
    </div>
  );
}
