import { useCallback, useEffect, useState } from "react";
import { Copy, KeyRound, ShieldCheck, UserPlus } from "lucide-react";
import * as api from "../lib/api";
import type { AccessInfo, AdminUser } from "../lib/types";
import { DEPARTMENT_AZ } from "../lib/citations";
import { roleLabel } from "../lib/roles";
import { useApp } from "../lib/store";
import { Badge, Card } from "./common";

/** Lightweight administrator workspace. Every call is re-checked on the server (hidden buttons are not security). */
export default function Admin() {
  const { user } = useApp();
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [access, setAccess] = useState<AccessInfo | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [secret, setSecret] = useState<{ who: string; pw: string } | null>(null);
  const [form, setForm] = useState({ username: "", display_name: "", email: "", role: "sales", password: "" });
  const load = useCallback(async () => { try { setUsers(await api.adminUsers()); setAccess(await api.adminAccess()); } catch { setMsg({ ok: false, text: "İdarəetmə məlumatları yüklənmədi (icazə yoxdur?)." }); } }, []);
  useEffect(() => { void load(); }, [load]);
  const act = async (fn: () => Promise<void>, okText: string) => { setMsg(null); try { await fn(); setMsg({ ok: true, text: okText }); await load(); } catch (e) { setMsg({ ok: false, text: (e as Error).message }); } };
  const roles = access?.roles ?? [];
  return (
    <section className="flex min-w-0 flex-1 flex-col" aria-label="İdarəetmə">
      <header className="border-b border-line bg-surface px-5 py-3"><h1 className="flex items-center gap-2 text-lg font-semibold"><ShieldCheck className="h-5 w-5 text-teal" /> İdarəetmə</h1></header>
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-5">
        {msg && <p role={msg.ok ? "status" : "alert"} data-testid="admin-msg" className={`rounded-lg px-3 py-2 text-sm ${msg.ok ? "bg-emerald-50 text-emerald-800" : "bg-red-50 text-red-800"}`}>{msg.text}</p>}
        {secret && (
          <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm" data-testid="admin-secret">
            <p className="font-medium">{secret.who} üçün parol (yalnız indi göstərilir, saxlanılmır):</p>
            <p className="mt-1 flex items-center gap-2"><code className="rounded bg-white px-2 py-1 font-mono" data-testid="admin-secret-pw">{secret.pw}</code>
              <button onClick={() => navigator.clipboard?.writeText(secret.pw)} aria-label="Parolu kopyala" className="rounded p-1 hover:bg-amber-100"><Copy className="h-4 w-4" /></button>
              <button onClick={() => setSecret(null)} className="ml-auto text-xs underline">Bağla</button></p>
          </div>
        )}
        <Card className="p-4">
          <h2 className="mb-3 flex items-center gap-2 font-semibold"><UserPlus className="h-4 w-4" /> Yeni istifadəçi</h2>
          <form className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5" onSubmit={(e) => { e.preventDefault(); void act(async () => {
            const r = await api.adminCreate({ username: form.username, role: form.role, display_name: form.display_name || undefined, email: form.email || undefined, password: form.password || undefined });
            if (r.generated_password) setSecret({ who: r.user.username, pw: r.generated_password });
            setForm({ username: "", display_name: "", email: "", role: "sales", password: "" });
          }, "İstifadəçi yaradıldı."); }}>
            {(["username", "display_name", "email"] as const).map((k) => <input key={k} value={form[k]} onChange={(e) => setForm({ ...form, [k]: e.target.value })} placeholder={{ username: "İstifadəçi adı", display_name: "Ad (ixtiyari)", email: "E-poçt (ixtiyari)" }[k]} aria-label={k} required={k === "username"} className="rounded-lg border border-line px-3 py-2 text-sm" />)}
            <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })} aria-label="Rol" className="rounded-lg border border-line px-3 py-2 text-sm">{roles.map((r) => <option key={r} value={r}>{roleLabel(r)} ({r})</option>)}</select>
            <input type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} placeholder="Parol (boş = avtomatik)" aria-label="Parol" autoComplete="new-password" className="rounded-lg border border-line px-3 py-2 text-sm" />
            <button className="rounded-lg bg-teal px-4 py-2 text-sm font-medium text-white hover:bg-teal-600 sm:col-span-2 lg:col-span-5" data-testid="admin-create">Yarat</button>
          </form>
        </Card>
        <Card className="overflow-x-auto">
          <table className="w-full min-w-[640px] text-left text-sm" data-testid="admin-users"><thead className="bg-slate-50 text-xs text-muted"><tr><th className="px-4 py-2">İstifadəçi</th><th>Rol</th><th>Status</th><th className="pr-4 text-right">Əməliyyat</th></tr></thead>
            <tbody>{users.map((u) => (
              <tr key={u.id} className="border-t border-line" data-user={u.username}>
                <td className="px-4 py-2"><p className="font-medium">{u.username}{u.id === user?.id && <span className="ml-2 text-xs text-muted">(siz)</span>}</p><p className="text-xs text-muted">{u.display_name}{u.email ? ` · ${u.email}` : ""}</p></td>
                <td><select value={u.role} aria-label={`${u.username} rolu`} onChange={(e) => void act(async () => { await api.adminPatch(u.id, { role: e.target.value }); }, `${u.username}: rol dəyişdi (sessiyaları bağlandı).`)} className="rounded border border-line px-2 py-1 text-sm">{roles.map((r) => <option key={r} value={r}>{roleLabel(r)}</option>)}</select></td>
                <td>{u.active ? <Badge tone="green">aktiv</Badge> : <Badge tone="amber">deaktiv</Badge>}</td>
                <td className="space-x-2 pr-4 text-right">
                  <button onClick={() => void act(async () => { await api.adminPatch(u.id, { active: !u.active }); }, u.active ? "Hesab deaktiv edildi." : "Hesab aktivləşdirildi.")} className="rounded border border-line px-2 py-1 text-xs hover:bg-slate-50">{u.active ? "Deaktiv et" : "Aktivləşdir"}</button>
                  <button onClick={() => void act(async () => { const r = await api.adminReset(u.id); setSecret({ who: u.username, pw: r.generated_password }); }, "Parol sıfırlandı; istifadəçinin sessiyaları bağlandı.")} className="inline-flex items-center gap-1 rounded border border-line px-2 py-1 text-xs hover:bg-slate-50"><KeyRound className="h-3 w-3" /> Parolu sıfırla</button></td>
              </tr>))}</tbody></table>
        </Card>
        {access && (
          <Card className="p-4"><h2 className="mb-3 font-semibold">Şöbə üzrə giriş hüquqları</h2>
            <div className="overflow-x-auto"><table className="w-full min-w-[560px] text-left text-sm" data-testid="admin-access"><thead className="text-xs text-muted"><tr><th className="py-1">Şöbə</th>{access.roles.map((r) => <th key={r} className="px-1 text-center">{r}</th>)}</tr></thead>
              <tbody>{Object.entries(access.departments).map(([dep, rs]) => <tr key={dep} className="border-t border-line"><td className="py-1.5">{DEPARTMENT_AZ[dep] ?? dep}</td>{access.roles.map((r) => <td key={r} className="px-1 text-center">{rs.includes(r) ? "●" : ""}</td>)}</tr>)}</tbody></table></div>
            <p className="mt-2 text-xs text-muted">Eyni siyasət sənədlərə, SQL analitikaya, sübutlara, PDF-lərə və hesabatlara tətbiq olunur.</p></Card>
        )}
      </div>
    </section>
  );
}
