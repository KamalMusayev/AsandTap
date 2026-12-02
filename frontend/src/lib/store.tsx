import { createContext, useCallback, useContext, useEffect, useMemo, useReducer, useRef, type ReactNode } from "react";
import * as api from "./api";
import type { AnalyticsResult, AskResponse, Branding, Citation, Conversation, Health, Message, ReportCalc, SourceDoc, User } from "./types";

export type Panel =
  | { kind: "evidence"; citation: Citation; messageId: string; nonce: number }
  | { kind: "calc"; calc: AnalyticsResult; messageId: string; refId: string }
  | { kind: "source"; doc: SourceDoc; nonce: number }
  | null;
export type View = "chat" | "reports" | "sources" | "admin";

interface State {
  user: User | null; authChecked: boolean;
  summaries: Conversation[];            // conversation list (no messages)
  active: Conversation | null;          // currently open conversation WITH messages (server-side, owned by the user)
  pending: { convId: string; startedAt: number; question: string } | null;
  panel: Panel; view: View; focusReport: string | null;
  branding: Branding | null; health: Health | null; healthError: boolean; sidebarCollapsed: boolean;
}

type Action =
  | { t: "branding"; v: Branding } | { t: "health"; v: Health | null }
  | { t: "auth"; user: User | null }
  | { t: "summaries"; v: Conversation[] } | { t: "active"; v: Conversation | null }
  | { t: "append"; convId: string; msgs: Message[] }
  | { t: "pending"; v: State["pending"] } | { t: "panel"; v: Panel } | { t: "view"; v: View } | { t: "focusReport"; v: string | null } | { t: "sidebar"; v: boolean };

const uid = () => Math.random().toString(36).slice(2, 10) + Date.now().toString(36);
const initial: State = { user: null, authChecked: false, summaries: [], active: null, pending: null, panel: null, view: "chat", focusReport: null,
  branding: null, health: null, healthError: false, sidebarCollapsed: false };

function reducer(s: State, a: Action): State {
  switch (a.t) {
    case "branding": return { ...s, branding: a.v };
    case "health": return { ...s, health: a.v, healthError: a.v === null };
    case "auth": // identity change: EVERYTHING that belonged to the previous identity is dropped atomically
      if (a.user === null && s.user === null) return { ...s, authChecked: true };   // logged-out boot confirmation: nothing to drop
      return { ...initial, branding: s.branding, health: s.health, healthError: s.healthError, user: a.user, authChecked: true };
    case "summaries": return { ...s, summaries: a.v };
    case "active": return { ...s, active: a.v, panel: null, view: "chat" };
    case "append": return s.active && s.active.id === a.convId ? { ...s, active: { ...s.active, messages: [...s.active.messages, ...a.msgs], updatedAt: Date.now() } } : s;
    case "pending": return { ...s, pending: a.v };
    case "panel": return { ...s, panel: a.v };
    case "view": return { ...s, view: a.v, panel: a.v === s.view ? s.panel : null };
    case "focusReport": return { ...s, focusReport: a.v, view: a.v ? "reports" : s.view };
    case "sidebar": return { ...s, sidebarCollapsed: a.v };
  }
}

interface Ctx extends State {
  role: string | null;
  login(login: string, password: string): Promise<void>;
  demoLogin(username: string): Promise<void>;
  logout(): Promise<void>;
  newConversation(): void;
  select(id: string): Promise<void>;
  rename(id: string, title: string): Promise<void>;
  remove(id: string): Promise<void>;
  send(question: string): void;
  cancel(): void;
  retry(question: string): void;
  openCitation(messageId: string, response: AskResponse, n: number): void;
  openCitationObject(messageId: string, c: Citation): void;
  openCalc(messageId: string, response: AskResponse, refId: string): void;
  openCalcObject(messageId: string, calc: AnalyticsResult | ReportCalc, refId: string): void;
  openSource(doc: SourceDoc): void;
  closePanel(): void;
  setView(v: View): void;
  openReport(id: string | null): void;
  openConversation(id: string): Promise<void>;
  refreshConversations(): Promise<void>;
  setSidebarCollapsed(v: boolean): void;
}
const AppCtx = createContext<Ctx | null>(null);
export const useApp = () => { const c = useContext(AppCtx); if (!c) throw new Error("AppProvider missing"); return c; };

/** ReportCalc (stored report) -> the shape the methodology panel renders. */
export function calcToAnalytics(c: AnalyticsResult | ReportCalc): AnalyticsResult {
  if ("table" in c) return c;
  return { calc_id: c.calc_id, kind: "sql_aggregation", metric: c.metric, title: c.title, definition: c.definition, period: c.period, filters: c.filters, metrics: [],
    summary: {}, table: { columns: [], rows: [] }, chart: null, source: c.source, sql: { templates: c.sql_templates, parameters: c.sql_parameters, read_only: true },
    row_count: c.row_count, record_refs: c.record_refs, record_refs_truncated: false, evidence_links: [], caveats: c.caveats, assumptions: c.assumptions, no_data: false };
}

export function AppProvider({ children }: { children: ReactNode }) {
  const [s, d] = useReducer(reducer, initial);
  const ctl = useRef<AbortController | null>(null);
  const token = useRef(0);          // bumps on every send/cancel/identity change: stale responses are ignored
  const epoch = useRef(0);          // bumps on every login/logout/401
  const userRef = useRef<User | null>(null);
  const activeRef = useRef<Conversation | null>(null);
  userRef.current = s.user; activeRef.current = s.active;

  const abortPending = useCallback(() => { token.current++; ctl.current?.abort(); ctl.current = null; d({ t: "pending", v: null }); }, []);
  const dropIdentity = useCallback((user: User | null) => {
    epoch.current++; abortPending(); api.clearPdfCache();
    if (user) api.bindPdfCache(String(user.id ?? user.username));
    userRef.current = user; d({ t: "auth", user });
  }, [abortPending]);

  const refreshConversations = useCallback(async () => {
    const ep = epoch.current;
    try { const v = await api.listConversations(); if (ep === epoch.current) d({ t: "summaries", v }); } catch { /* handled globally on 401 */ }
  }, []);

  // boot: public services + existing session
  useEffect(() => {
    api.setUnauthorizedHandler(() => { if (userRef.current) { api.setCsrf(null); dropIdentity(null); } });
    const ac = new AbortController();
    api.getBranding(ac.signal).then((b) => { d({ t: "branding", v: b }); document.title = b.app_name; }).catch(() => {});
    const poll = () => api.getHealth(ac.signal).then((h) => d({ t: "health", v: h })).catch(() => { if (!ac.signal.aborted) d({ t: "health", v: null }); });
    poll();
    const ep0 = epoch.current;      // a boot-time /me answer must never override a login/logout that happened meanwhile
    api.me(ac.signal).then((r) => { if (ep0 !== epoch.current) return; dropIdentity(r.user); void refreshConversations(); })
      .catch(() => { if (!ac.signal.aborted && ep0 === epoch.current) d({ t: "auth", user: null }); });
    const iv = setInterval(poll, 30000);
    return () => { ac.abort(); clearInterval(iv); };
  }, [dropIdentity, refreshConversations]);

  const login = useCallback(async (l: string, p: string) => {
    const r = await api.login(l, p);
    dropIdentity(r.user); await refreshConversations();
  }, [dropIdentity, refreshConversations]);
  const demoLogin = useCallback(async (username: string) => {
    const r = await api.demoLogin(username);
    dropIdentity(r.user); await refreshConversations();
  }, [dropIdentity, refreshConversations]);
  const logout = useCallback(async () => { try { await api.logout(); } finally { dropIdentity(null); } }, [dropIdentity]);

  const openConversation = useCallback(async (id: string) => {
    const ep = epoch.current;
    const c = await api.getConversation(id);
    if (ep === epoch.current) d({ t: "active", v: c });
  }, []);

  const send = useCallback((question: string) => {
    const q = question.trim();
    const user = userRef.current;
    if (!q || !user || ctl.current) return;              // duplicate-request prevention
    const my = ++token.current, ep = epoch.current;
    const ac = new AbortController();
    ctl.current = ac;
    const t0 = Date.now();
    d({ t: "pending", v: { convId: activeRef.current?.id ?? "new", startedAt: t0, question: q } });
    const stale = () => my !== token.current || ep !== epoch.current;
    (async () => {
      let conv = activeRef.current;
      const userMsg: Message = { id: uid(), kind: "user", text: q, createdAt: t0 };
      try {
        if (!conv) {
          conv = await api.createConversation(q.length > 60 ? q.slice(0, 57) + "…" : q);
          if (stale()) return;
          d({ t: "active", v: { ...conv, messages: [userMsg] } });
        } else d({ t: "append", convId: conv.id, msgs: [userMsg] });
        const resp = await api.ask(q, conv.id, ac.signal);
        if (stale()) return;
        d({ t: "append", convId: conv.id, msgs: [{ id: resp.assistant_message_id ?? uid(), kind: "assistant", text: resp.answer ?? "", response: resp, createdAt: Date.now(), elapsedMs: Date.now() - t0, question: q }] });
        void refreshConversations();
      } catch (e) {
        if (stale() || (e as Error)?.name === "AbortError") return;
        const err = e as api.ApiError;
        const message = err.status === 401 ? "Sessiyanın vaxtı bitib. Yenidən daxil olun."
          : err.status === 403 ? "Bu əməliyyat üçün icazəniz yoxdur."
          : err.status === 429 ? "Çox sayda sorğu. Bir az gözləyin."
          : err.status === 504 || err.status === 502 ? "Server cavab vermədi (vaxt aşımı). Yenidən cəhd edin."
          : !err.status ? "Backend ilə əlaqə qurulmadı. Serverin işlədiyini yoxlayın."
          : err.message || "Sorğu uğursuz oldu.";
        const c = conv ?? activeRef.current;
        if (c) d({ t: "append", convId: c.id, msgs: [{ id: uid(), kind: "assistant", text: "", error: { code: err.code ?? "network", message }, createdAt: Date.now(), elapsedMs: Date.now() - t0, question: q }] });
      } finally { if (my === token.current) { ctl.current = null; d({ t: "pending", v: null }); } }
    })();
  }, [refreshConversations]);

  const value = useMemo<Ctx>(() => ({
    ...s, role: s.user?.role ?? null,
    login, demoLogin, logout, send, cancel: abortPending, retry: (q) => send(q), refreshConversations, openConversation,
    newConversation: () => { if (!ctl.current) d({ t: "active", v: null }); },
    select: async (id) => { if (!ctl.current) await openConversation(id); },
    rename: async (id, title) => { await api.renameConversation(id, title); await refreshConversations(); if (activeRef.current?.id === id) d({ t: "active", v: { ...activeRef.current, title } }); },
    remove: async (id) => { await api.deleteConversation(id); if (activeRef.current?.id === id) d({ t: "active", v: null }); await refreshConversations(); },
    openCitation: (messageId, response, n) => { const c = response.citations.find((x) => x.citation_id === n); if (c) d({ t: "panel", v: { kind: "evidence", citation: c, messageId, nonce: Date.now() } }); },
    openCitationObject: (messageId, c) => d({ t: "panel", v: { kind: "evidence", citation: c, messageId, nonce: Date.now() } }),
    openCalc: (messageId, response, refId) => {
      const cr = response.calculations.find((x) => x.ref_id === refId);
      const calc = cr && response.analytics.find((a) => a.calc_id === cr.calc_id);
      if (calc) d({ t: "panel", v: { kind: "calc", calc, messageId, refId } });
    },
    openCalcObject: (messageId, calc, refId) => d({ t: "panel", v: { kind: "calc", calc: calcToAnalytics(calc), messageId, refId } }),
    openSource: (doc) => d({ t: "panel", v: { kind: "source", doc, nonce: Date.now() } }),
    closePanel: () => d({ t: "panel", v: null }),
    setView: (v) => d({ t: "view", v }),
    openReport: (id) => d({ t: "focusReport", v: id }),
    setSidebarCollapsed: (v) => d({ t: "sidebar", v }),
  }), [s, login, demoLogin, logout, send, abortPending, refreshConversations, openConversation]);
  return <AppCtx.Provider value={value}>{children}</AppCtx.Provider>;
}
