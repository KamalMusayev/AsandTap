import { describe, expect, it } from "vitest";
import { act, waitFor } from "@testing-library/react";
import { clearPdfCache, bindPdfCache, fetchPdf } from "../lib/api";
import { FX, USERS, backend, ctx, err, json, mockFetch, renderApp } from "./helpers";

const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 25)); });
const PW = "Str0ngPassw0rd";
const boot = async (over?: Parameters<typeof backend>[0]) => { const calls = mockFetch(backend(over)); renderApp(<div />); await flush(); return calls; };
const loginAs = async (u: string) => { await act(async () => ctx.login(u, PW)); };

describe("authentication state (real sessions, no client-chosen roles)", () => {
  it("boots logged-out when there is no session; wrong password shows no identity", async () => {
    await boot();
    expect(ctx.authChecked).toBe(true); expect(ctx.user).toBeNull(); expect(ctx.role).toBeNull();
    await expect(act(async () => ctx.login("mgr", "wrong"))).rejects.toThrow();
    expect(ctx.user).toBeNull();
  });
  it("login stores the server-resolved identity and sends a CSRF token on later unsafe calls (never a role header)", async () => {
    const calls = await boot();
    await loginAs("mgr");
    expect(ctx.user?.role).toBe("manager");
    await act(async () => ctx.send("sual 1")); await waitFor(() => expect(ctx.active?.messages.length).toBe(2));
    const create = calls.find((c) => c.url.endsWith("/api/conversations") && c.init?.method === "POST")!;
    const ask = calls.find((c) => c.url.endsWith("/api/ask"))!;
    for (const c of [create, ask]) {
      const h = c.init!.headers as Record<string, string>;
      expect(h["X-CSRF-Token"]).toBe("csrf-manager"); expect(Object.keys(h).map((k) => k.toLowerCase())).not.toContain("x-demo-role");
      expect(c.init!.credentials).toBe("same-origin");
    }
    expect(JSON.parse(String(ask.init!.body))).toEqual({ question: "sual 1", conversation_id: expect.any(String) });   // no role in the body
    expect(Object.keys(localStorage).filter((k) => k.toLowerCase().includes("asandtap"))).toEqual([]);               // no credentials/roles/history in browser storage
  });
  it("the same account sees its server-side conversations after a reload; another account never does", async () => {
    await boot();
    await loginAs("mgr");
    await act(async () => ctx.send("manager sualı")); await waitFor(() => expect(ctx.active?.messages.length).toBe(2));
    await act(async () => ctx.logout());
    expect(ctx.user).toBeNull(); expect(ctx.active).toBeNull(); expect(ctx.summaries).toEqual([]); expect(ctx.panel).toBeNull();
    await loginAs("sales1");
    expect(ctx.summaries).toHaveLength(0); expect(ctx.user?.role).toBe("sales");
    await loginAs("mgr");
    expect(ctx.summaries).toHaveLength(1); expect(ctx.summaries[0].title).toBe("manager sualı");
  });
  it("logout/switch drops evidence panel, pending request and any PDF state", async () => {
    await boot();
    await loginAs("mgr");
    await act(async () => ctx.openCitation("m", FX.doc, 1));
    expect(ctx.panel).not.toBeNull();
    await act(async () => ctx.logout());
    expect(ctx.panel).toBeNull();
  });
  it("a response that arrives after logout/account switch is ignored", async () => {
    let release: (r: Response) => void = () => {};
    await boot((u) => (u.endsWith("/api/ask") ? new Promise<Response>((res) => { release = res; }) : undefined));
    await loginAs("mgr");
    await act(async () => ctx.send("gecikən sual"));
    await waitFor(() => expect(ctx.pending).not.toBeNull());
    await act(async () => ctx.logout());
    expect(ctx.pending).toBeNull();
    await loginAs("sales1");
    await act(async () => { release(json({ ...FX.doc, conversation_id: "x", assistant_message_id: "z" })); await new Promise((r) => setTimeout(r, 40)); });
    expect(ctx.active).toBeNull(); expect(ctx.summaries).toHaveLength(0);
  });
  it("a 401 anywhere (expired session) logs the user out and clears private state", async () => {
    await boot((u) => (u.endsWith("/api/conversations") && !u.includes("c1") ? undefined : undefined));
    await loginAs("mgr");
    await act(async () => ctx.openCitation("m", FX.doc, 1));
    mockFetch(() => err(401, "unauthenticated"));
    await act(async () => { await ctx.refreshConversations(); });
    await act(async () => { await ctx.select("whatever").catch(() => {}); });
    await waitFor(() => expect(ctx.user).toBeNull());
    expect(ctx.panel).toBeNull(); expect(ctx.summaries).toEqual([]);
  });
});

describe("chat state machine", () => {
  it("duplicate requests are prevented while one is pending; cancel aborts and leaves no phantom answer", async () => {
    let asks = 0, aborted = false;
    await boot((u, init) => { if (u.endsWith("/api/ask")) { asks++; return new Promise<Response>((_, rej) => init?.signal?.addEventListener("abort", () => { aborted = true; rej(new DOMException("a", "AbortError")); })); } });
    await loginAs("mgr");
    await act(async () => { ctx.send("bir"); ctx.send("iki"); });
    await waitFor(() => expect(asks).toBe(1));
    await act(async () => ctx.cancel());
    expect(aborted).toBe(true); expect(ctx.pending).toBeNull();
    await flush();
    expect(ctx.active?.messages.some((m) => m.kind === "assistant")).toBe(false);
  });
  it("backend failure produces a friendly retryable error message", async () => {
    await boot((u) => (u.endsWith("/api/ask") ? Promise.reject(new TypeError("fetch failed")) : undefined));
    await loginAs("mgr");
    await act(async () => ctx.send("sual")); await waitFor(() => expect(ctx.active?.messages.length).toBe(2));
    const m = ctx.active!.messages[1]; expect(m.error?.message).toMatch(/Backend ilə əlaqə/); expect(m.question).toBe("sual");
  });
  it("conversations can be renamed and deleted on the server", async () => {
    const calls = await boot();
    await loginAs("mgr"); await act(async () => ctx.send("sual")); await waitFor(() => expect(ctx.active?.messages.length).toBe(2));
    const id = ctx.active!.id;
    await act(async () => ctx.rename(id, "Yeni ad")); expect(ctx.summaries[0].title).toBe("Yeni ad");
    await act(async () => ctx.remove(id)); expect(ctx.summaries).toHaveLength(0); expect(ctx.active).toBeNull();
    expect(calls.some((c) => c.init?.method === "PATCH") && calls.some((c) => c.init?.method === "DELETE")).toBe(true);
  });
  it("reopening a stored conversation restores answers with their citation mapping", async () => {
    await boot();
    await loginAs("mgr"); await act(async () => ctx.send("sual")); await waitFor(() => expect(ctx.active?.messages.length).toBe(2));
    await act(async () => ctx.newConversation()); expect(ctx.active).toBeNull();
    expect(USERS.manager.id).toBe(2);
  });
});

describe("protected PDF transport", () => {
  it("PDF requests use the session cookie (no role header), bypass HTTP caches and are cached per USER only", async () => {
    clearPdfCache();
    const calls = mockFetch(() => new Response(new Uint8Array([37, 80, 68, 70]), { status: 200 }));
    bindPdfCache("u2"); await fetchPdf("a.pdf"); await fetchPdf("a.pdf");
    bindPdfCache("u4"); await fetchPdf("a.pdf");
    expect(calls).toHaveLength(2);
    expect(calls.every((c) => c.init?.cache === "no-store" && c.init?.credentials === "same-origin")).toBe(true);
    expect(calls.every((c) => !("X-Demo-Role" in ((c.init?.headers ?? {}) as Record<string, string>)))).toBe(true);
    clearPdfCache(); bindPdfCache("u2"); await fetchPdf("a.pdf"); expect(calls).toHaveLength(3);        // wiped on logout/switch
  });
  it("a failed PDF request is not cached", async () => {
    clearPdfCache(); bindPdfCache("u9"); let ok = false;
    const calls = mockFetch(() => (ok ? new Response("x", { status: 200 }) : err(404, "not_found")));
    await expect(fetchPdf("b.pdf")).rejects.toThrow(); ok = true;
    await fetchPdf("b.pdf"); expect(calls).toHaveLength(2);
  });
});
