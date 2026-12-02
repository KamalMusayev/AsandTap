import { useEffect, useState } from "react";
import { ArrowRight, Loader2, LogIn, ShieldCheck, ShoppingCart, Factory, UserCog } from "lucide-react";
import { useApp } from "../lib/store";
import * as api from "../lib/api";
import { ApiError } from "../lib/api";
import { Logo } from "./common";

const ROLE_ICON: Record<string, typeof UserCog> = { admin: ShieldCheck, manager: UserCog, production: Factory, sales: ShoppingCart };

function errText(x: unknown): string {
  const a = x as ApiError;
  return a.status === 429 ? "Çox sayda uğursuz cəhd. Bir az sonra yenidən cəhd edin."
    : a.status === 401 ? "İstifadəçi adı və ya parol yanlışdır."
    : !a.status ? "Backend ilə əlaqə qurulmadı." : a.message;
}

export default function Login() {
  const { branding, health, login, demoLogin } = useApp();
  const [demo, setDemo] = useState<api.DemoAccount[]>([]);
  const [manual, setManual] = useState(false);
  const [u, setU] = useState("");
  const [p, setP] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  // Local hackathon demo mode is announced by the backend only when explicitly enabled (DEMO_LOGIN_ENABLED + loopback).
  useEffect(() => { const ac = new AbortController(); api.getDemoAccounts(ac.signal).then((r) => setDemo(r.enabled ? r.accounts : [])).catch(() => setDemo([])); return () => ac.abort(); }, []);
  const showDemo = demo.length > 0 && !manual;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy("form"); setErr(null);
    try { await login(u.trim(), p); } catch (x) { setErr(errText(x)); setP(""); } finally { setBusy(null); }
  };
  const enter = async (role: string) => {
    if (busy) return;
    setBusy(role); setErr(null);
    try { await demoLogin(role); } catch (x) { setErr(errText(x)); } finally { setBusy(null); }
  };

  return (
    <div className="grid h-full place-items-center overflow-auto bg-surface p-6">
      <main className="w-full max-w-sm py-8 text-center">
        <Logo size={128} large className="mx-auto" />
        <h1 className="mt-5 text-3xl font-bold tracking-tight text-navy">{branding?.app_name ?? "AsandTap"}</h1>
        <p className="mt-1 text-muted">{branding?.tagline}</p>

        {showDemo ? (
          <section className="mt-9 text-left" data-testid="demo-login">
            <p className="mb-3 text-center text-sm text-muted">Demo üçün rolu seçin</p>
            <div className="space-y-2">
              {demo.map((a) => {
                const Icon = ROLE_ICON[a.role] ?? UserCog;
                return (
                  <button key={a.role} onClick={() => void enter(a.role)} disabled={!!busy} data-testid={`demo-role-${a.role}`}
                    className="group flex w-full items-center gap-3 rounded-xl border border-line px-4 py-3 text-left transition hover:border-teal hover:bg-teal-50 disabled:cursor-not-allowed disabled:opacity-60">
                    <span className="grid h-9 w-9 place-items-center rounded-lg bg-teal-50 text-teal-600 group-hover:bg-white"><Icon className="h-[18px] w-[18px]" /></span>
                    <span className="flex-1 font-medium text-ink">{a.label}</span>
                    {busy === a.role ? <Loader2 className="h-4 w-4 animate-spin text-teal" /> : <ArrowRight className="h-4 w-4 text-slate-300 group-hover:text-teal" />}
                  </button>
                );
              })}
            </div>
            {err && <p role="alert" data-testid="login-error" className="mt-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800">{err}</p>}
            <button onClick={() => { setManual(true); setErr(null); }} data-testid="manual-login-link" className="mt-6 block w-full text-center text-xs text-muted underline-offset-2 hover:text-ink hover:underline">İstifadəçi adı və parolla daxil ol</button>
          </section>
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
            {demo.length > 0 && <button type="button" onClick={() => { setManual(false); setErr(null); }} className="mt-5 block w-full text-center text-xs text-muted hover:text-ink hover:underline">← Demo rol seçiminə qayıt</button>}
          </form>
        )}
        <p className="mt-10 text-center text-xs text-muted/80" data-testid="dataset-notice">{health?.dataset_notice ?? "Bu, sintetik demo məlumatdır."}</p>
        {health === null && <p className="mt-2 text-center text-xs text-red-700">Backend ilə əlaqə yoxdur. Serveri işə salın.</p>}
      </main>
    </div>
  );
}
