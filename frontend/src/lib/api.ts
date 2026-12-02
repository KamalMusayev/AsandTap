import type { AccessInfo, AdminUser, AskResponse, Branding, Citation, Conversation, Health, Message, ReportRow, SourceDoc, User } from "./types";

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) { super(message); }
}

/** Identity is a server-side session (HttpOnly cookie). The browser only holds a CSRF token (not a credential on its own). */
let csrf: string | null = null;
let onUnauthorized: () => void = () => {};
export const setCsrf = (t: string | null) => { csrf = t; };
export const setUnauthorizedHandler = (f: () => void) => { onUnauthorized = f; };

async function parseError(r: Response): Promise<ApiError> {
  let code = "http_" + r.status, message = "Sorğu uğursuz oldu";
  try {
    const j = await r.json();
    const d = j?.detail;
    if (d && typeof d === "object" && !Array.isArray(d)) { code = d.code ?? code; message = d.message ?? message; }
  } catch { /* non-JSON error */ }
  return new ApiError(r.status, code, message);
}

async function req(method: string, url: string, body?: unknown, signal?: AbortSignal, opts: { raw?: boolean } = {}): Promise<Response> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET" && csrf) headers["X-CSRF-Token"] = csrf;
  const r = await fetch(url, { method, headers, signal, credentials: "same-origin", cache: "no-store", body: body !== undefined ? JSON.stringify(body) : undefined });
  if (!r.ok) {
    const e = await parseError(r);
    if (r.status === 401 && !url.startsWith("/api/auth/")) onUnauthorized();   // session expired / logged out elsewhere
    throw e;
  }
  return opts.raw ? r : r;
}
const json = async <T,>(m: string, u: string, b?: unknown, s?: AbortSignal): Promise<T> => (await req(m, u, b, s)).json();

// ---- auth
export async function login(login: string, password: string): Promise<{ user: User; csrf_token: string }> {
  const r = await json<{ user: User; csrf_token: string }>("POST", "/api/auth/login", { login, password });
  setCsrf(r.csrf_token); return r;
}
export interface DemoAccount { role: string; label: string }
export const getDemoAccounts = (s?: AbortSignal) => json<{ enabled: boolean; accounts: DemoAccount[] }>("GET", "/api/auth/demo", undefined, s);
/** Local hackathon demo only (backend flag + loopback): the BACKEND creates a normal session; no password exists in the browser. */
export async function demoLogin(username: string): Promise<{ user: User; csrf_token: string }> {
  const r = await json<{ user: User; csrf_token: string }>("POST", "/api/auth/demo-login", { username });
  setCsrf(r.csrf_token); return r;
}
export async function me(signal?: AbortSignal): Promise<{ user: User; csrf_token: string }> {
  const r = await json<{ user: User; csrf_token: string }>("GET", "/api/auth/me", undefined, signal);
  setCsrf(r.csrf_token); return r;
}
export async function logout(): Promise<void> { try { await req("POST", "/api/auth/logout"); } finally { setCsrf(null); clearPdfCache(); } }

// ---- public
export const getHealth = (s?: AbortSignal) => json<Health>("GET", "/api/health", undefined, s);
export const getBranding = (s?: AbortSignal) => json<Branding>("GET", "/api/branding", undefined, s);

// ---- conversations (server-side, owned by the signed-in user)
export const listConversations = () => json<Conversation[]>("GET", "/api/conversations");
export const createConversation = (title: string) => json<Conversation>("POST", "/api/conversations", { title });
export const getConversation = (id: string) => json<Conversation>("GET", `/api/conversations/${encodeURIComponent(id)}`);
export const renameConversation = (id: string, title: string) => json<{ ok: boolean }>("PATCH", `/api/conversations/${encodeURIComponent(id)}`, { title });
export const deleteConversation = (id: string) => json<{ ok: boolean }>("DELETE", `/api/conversations/${encodeURIComponent(id)}`);
export const ask = (question: string, conversationId: string, signal?: AbortSignal) => json<AskResponse>("POST", "/api/ask", { question, conversation_id: conversationId }, signal);
export type { Message };

export const getEvidence = (id: string, signal?: AbortSignal) => json<Citation>("GET", `/api/evidence/${encodeURIComponent(id)}`, undefined, signal);

// ---- reports
export const listReports = () => json<ReportRow[]>("GET", "/api/reports");
export const getReport = (id: string) => json<ReportRow>("GET", `/api/reports/${encodeURIComponent(id)}`);
export const deleteReport = (id: string) => json<{ ok: boolean }>("DELETE", `/api/reports/${encodeURIComponent(id)}`);
export async function downloadReportPdf(id: string, filename: string): Promise<void> {
  const r = await req("GET", `/api/reports/${encodeURIComponent(id)}/pdf`);
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a");
  a.href = url; a.download = filename; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

// ---- sources + admin
export const listSources = (q?: string) => json<SourceDoc[]>("GET", "/api/sources" + (q ? `?q=${encodeURIComponent(q)}` : ""));
export const adminUsers = () => json<AdminUser[]>("GET", "/api/admin/users");
export const adminCreate = (b: { username: string; role: string; email?: string; display_name?: string; password?: string }) =>
  json<{ user: AdminUser; generated_password: string | null }>("POST", "/api/admin/users", b);
export const adminPatch = (id: number, b: { role?: string; active?: boolean; display_name?: string }) => json<AdminUser>("PATCH", `/api/admin/users/${id}`, b);
export const adminReset = (id: number) => json<{ generated_password: string; note: string }>("POST", `/api/admin/users/${id}/reset-password`);
export const adminAccess = () => json<AccessInfo>("GET", "/api/admin/access");

/** PDF bytes are fetched with the session cookie, never cached by the browser (`no-store`), and kept in memory per USER; wiped on logout/switch. */
const pdfCache = new Map<string, Promise<ArrayBuffer>>();
let cacheOwner = "";
export function clearPdfCache() { pdfCache.clear(); cacheOwner = ""; }
export function bindPdfCache(owner: string) { if (owner !== cacheOwner) { pdfCache.clear(); cacheOwner = owner; } }
export function fetchPdf(file: string): Promise<ArrayBuffer> {
  const key = `${cacheOwner}\u0000${file}`;
  let p = pdfCache.get(key);
  if (!p) {
    p = req("GET", `/api/pdf/${encodeURIComponent(file)}`).then((r) => r.arrayBuffer());
    p.catch(() => pdfCache.delete(key));
    pdfCache.set(key, p);
  }
  return p;
}
