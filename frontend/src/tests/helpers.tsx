import { render } from "@testing-library/react";
import { useEffect, type ReactNode } from "react";
import { AppProvider, useApp } from "../lib/store";
import type { AskResponse, Message, ReportDocument } from "../lib/types";
import b_doc from "./fixtures/b_doc.json";
import c_incident from "./fixtures/c_incident.json";
import d_bl03 from "./fixtures/d_incident_bl03.json";
import f_analytics from "./fixtures/f_analytics.json";
import g_combined from "./fixtures/g_combined.json";
import i_ids from "./fixtures/i_ids.json";
import report_doc from "./fixtures/report_doc.json";
import report_incident from "./fixtures/report_incident.json";

// REAL backend outputs (live stack: Grok + SQLite + PDFs). Used as test data only - never inside the application.
export const FX = {
  doc: b_doc as unknown as AskResponse, incident: c_incident as unknown as AskResponse, bl03: d_bl03 as unknown as AskResponse,
  analytics: f_analytics as unknown as AskResponse, combined: g_combined as unknown as AskResponse, repeated: i_ids as unknown as AskResponse,
  report: report_doc as unknown as ReportDocument, incidentReport: report_incident as unknown as ReportDocument,
};
export const msg = (r: AskResponse, id = "m1"): Message => ({ id, kind: "assistant", text: r.answer ?? "", response: r, createdAt: 1, elapsedMs: 1200, question: r.question });

type Ctx = ReturnType<typeof useApp>;
export let ctx: Ctx;
function Probe({ children }: { children: ReactNode }) { const c = useApp(); useEffect(() => { ctx = c; }); ctx = c; return <>{children}</>; }

export function mockFetch(handler: (url: string, init?: RequestInit) => Promise<Response> | Response) {
  const calls: { url: string; init?: RequestInit }[] = [];
  globalThis.fetch = (async (url: string, init?: RequestInit) => { calls.push({ url: String(url), init }); return handler(String(url), init); }) as typeof fetch;
  return calls;
}
export const json = (o: unknown, status = 200) => new Response(JSON.stringify(o), { status, headers: { "Content-Type": "application/json" } });
export const err = (status: number, code = "x", message = "xəta") => json({ detail: { code, message } }, status);

export const USERS: Record<string, { id: number; username: string; display_name: string; role: string }> = {
  manager: { id: 2, username: "mgr", display_name: "Menecer", role: "manager" },
  sales: { id: 4, username: "sales1", display_name: "Satış", role: "sales" },
  admin: { id: 1, username: "adm", display_name: "Administrator", role: "admin" },
};
/** Default backend double: logged-OUT until /api/auth/login succeeds; conversations kept per user. */
export function backend(over: (url: string, init?: RequestInit, state?: { user: string | null }) => Response | Promise<Response> | undefined = () => undefined) {
  const st: { user: string | null; convs: Record<string, { id: string; title: string; createdAt: number; updatedAt: number; messages: unknown[] }[]> } = { user: null, convs: {} };
  return (url: string, init?: RequestInit): Response | Promise<Response> => {
    const o = over(url, init, st); if (o) return o;
    const m = (init?.method ?? "GET").toUpperCase();
    if (url.endsWith("/api/branding")) return json({ app_name: "AsandTap", tagline: "t", description: "d" });
    if (url.endsWith("/api/health")) return json({ status: "ok", app_name: "AsandTap", tagline: "", dataset_notice: "Bu, sintetik demo məlumatdır.", llm: { configured: true }, authenticated: !!st.user, auth: "session" });
    if (url.endsWith("/api/auth/me")) return st.user ? json({ user: USERS[st.user], csrf_token: "csrf-" + st.user }) : err(401, "unauthenticated");
    if (url.endsWith("/api/auth/login")) {
      const b = JSON.parse(String(init?.body));
      const k = Object.keys(USERS).find((x) => USERS[x].username === b.login);
      if (!k || b.password !== "Str0ngPassw0rd") return err(401, "invalid_credentials", "İstifadəçi adı və ya parol yanlışdır");
      st.user = k; return json({ user: USERS[k], csrf_token: "csrf-" + k });
    }
    if (url.endsWith("/api/auth/logout")) { st.user = null; return json({ ok: true }); }
    if (!st.user) return err(401, "unauthenticated");
    const list = (st.convs[st.user] ??= []);
    if (url.endsWith("/api/conversations") && m === "GET") return json(list.map((c) => ({ ...c, messages: [] })));
    if (url.endsWith("/api/conversations") && m === "POST") { const c = { id: "c" + (list.length + 1) + st.user, title: JSON.parse(String(init?.body)).title, createdAt: 1, updatedAt: 1, messages: [] }; list.push(c); return json(c); }
    const cm = url.match(/\/api\/conversations\/([^/]+)$/);
    if (cm) { const c = list.find((x) => x.id === cm[1]); if (!c) return err(404, "not_found"); if (m === "DELETE") { list.splice(list.indexOf(c), 1); return json({ ok: true }); } if (m === "PATCH") { c.title = JSON.parse(String(init?.body)).title; return json({ ok: true }); } return json(c); }
    if (url.endsWith("/api/ask")) { const b = JSON.parse(String(init?.body)); return json({ ...FX.doc, question: b.question, conversation_id: b.conversation_id, assistant_message_id: "am" + Math.random() }); }
    return err(404, "not_found");
  };
}

export function renderApp(ui: ReactNode) { return render(<AppProvider><Probe>{ui}</Probe></AppProvider>); }
export const baseHandler = backend();

/** Answer-type fixtures only (ReportDocument fixtures live under FX.report / FX.incidentReport). */
export const ANSWERS = { doc: FX.doc, incident: FX.incident, bl03: FX.bl03, analytics: FX.analytics, combined: FX.combined, repeated: FX.repeated };
export const ALL_CITATIONS = [...Object.values(ANSWERS).flatMap((r) => r.citations), ...FX.report.citations, ...FX.incidentReport.citations];
