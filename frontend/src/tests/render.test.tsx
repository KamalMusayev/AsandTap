import { describe, expect, it } from "vitest";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { AssistantMessage } from "../components/Messages";
import IncidentCard from "../components/Incident";
import ReportDocView from "../components/ReportDoc";
import ReportJobCard from "../components/ReportJob";
import Login from "../components/Login";
import AnalyticsChart, { toRows } from "../components/AnalyticsChart";
import { AnswerBlocks, RespCtx } from "../components/Cites";
import { friendlyWarnings } from "../lib/format";
import { FX, backend, ctx, json, mockFetch, msg, renderApp } from "./helpers";
import type { AnswerBlock, AskResponse } from "../lib/types";

const setup = () => mockFetch(backend());
const withResp = (r: AskResponse, ui: React.ReactNode) => renderApp(<RespCtx.Provider value={{ response: r, messageId: "m1" }}>{ui}</RespCtx.Provider>);

describe("assistant message rendering (real responses)", () => {
  it("ordinary Q&A: natural text with one clickable marker per cited claim; click opens the evidence panel in ONE action", async () => {
    setup(); renderApp(<AssistantMessage m={msg(FX.doc)} isLast />);
    const markers = document.querySelectorAll("[data-block] [data-citation]");
    expect(markers.length).toBe(FX.doc.answer_blocks.reduce((n, b) => n + b.citation_ids.length, 0));
    const first = markers[0] as HTMLElement;
    expect(first.getAttribute("aria-label")).toMatch(/^Mənbə 1: .+, səhifə 49/);
    expect(document.body.textContent).not.toMatch(/ev_[0-9a-f]{16}/);
    await act(async () => { fireEvent.click(first); });
    expect(ctx.panel?.kind).toBe("evidence");
    if (ctx.panel?.kind === "evidence") {
      const c = FX.doc.citations[0];
      expect(ctx.panel.citation.evidence_id).toBe(c.evidence_id); expect(ctx.panel.citation.page_number).toBe(c.page_number);
      expect(ctx.panel.citation.resolved_highlight_rects).toEqual(c.resolved_highlight_rects);
    }
  });
  it("clicking another citation REPLACES the active evidence (no stale highlight data)", async () => {
    setup(); renderApp(<AssistantMessage m={msg(FX.incident)} isLast />);
    const m = document.querySelectorAll("[data-block] [data-citation]");
    await act(async () => { fireEvent.click(m[0]); });
    const a = ctx.panel && ctx.panel.kind === "evidence" ? ctx.panel.citation.evidence_id : "";
    const other = Array.from(m).find((x) => x.getAttribute("data-evidence-id") !== a)!;
    await act(async () => { fireEvent.click(other); });
    expect(ctx.panel && ctx.panel.kind === "evidence" && ctx.panel.citation.evidence_id).toBe(other.getAttribute("data-evidence-id"));
  });
  it("sources list is compact: one line per cited PDF page with numbered chips that open the exact evidence", async () => {
    setup(); renderApp(<AssistantMessage m={msg(FX.incident)} isLast />);
    const s = within(screen.getByTestId("sources"));
    const pages = new Set(FX.incident.citations.map((c) => `${c.source_file}#${c.page_number}`));
    expect(document.querySelectorAll("[data-source-row]").length).toBe(pages.size);
    for (const c of FX.incident.citations) expect(s.getByLabelText(`Mənbə ${c.citation_id} aç`)).toBeInTheDocument();
    expect(screen.getByTestId("sources").querySelector("table")).toBeNull();                      // no table / badges / department columns
    await act(async () => { fireEvent.click(s.getByLabelText(`Mənbə ${FX.incident.citations[0].citation_id} aç`)); });
    expect(ctx.panel?.kind).toBe("evidence");
  });
  it("default answer view is minimal: short text + inline citations + at most one chart + sources; no incident card, KPI grid or table", () => {
    setup();
    for (const r of [FX.incident, FX.analytics, FX.combined, FX.doc]) {
      const { unmount } = renderApp(<AssistantMessage m={msg(r)} isLast />);
      expect(screen.queryByTestId("incident-card")).toBeNull();
      expect(screen.queryByTestId("timeline")).toBeNull();
      expect(screen.queryByTestId("kpis")).toBeNull();
      expect(screen.queryByTestId("data-table")).toBeNull();
      expect(screen.queryAllByTestId("chart").length).toBeLessThanOrEqual(1);
      unmount();
    }
  });
  it("the incident card appears only when the backend marked the answer as explicitly detailed", () => {
    setup(); const d = structuredClone(FX.incident); d.execution_metadata = { ...d.execution_metadata, answer_detail: "detailed" };
    renderApp(<AssistantMessage m={msg(d)} isLast />);
    expect(screen.getByTestId("incident-card")).toBeInTheDocument();
  });
  it("AI responses carry the official logo (image, original proportions) instead of a letter badge", () => {
    setup(); renderApp(<AssistantMessage m={msg(FX.doc)} isLast />);
    const img = within(screen.getByTestId("assistant-message")).getByTestId("logo") as HTMLImageElement;
    expect(img.tagName).toBe("IMG"); expect(img.alt).toBe("AsandTap"); expect(img.width).toBe(img.height);
    expect(screen.queryByText("A")).toBeNull();
  });
  it("unresolvable citation ids are not rendered as working markers", () => {
    setup();
    const blocks: AnswerBlock[] = [{ block_id: 0, group: 0, kind: "paragraph", text: "Test iddiası.", citation_ids: [1, 77], calc_refs: ["H9"], verified: true, flags: [] }];
    withResp(FX.doc, <AnswerBlocks blocks={blocks} />);
    expect(document.querySelectorAll("[data-citation]").length).toBe(1);
    expect(document.querySelectorAll("[data-calc]").length).toBe(0);
  });
  it("uncited/weak claims are visibly flagged, not shown as verified", () => {
    setup();
    const blocks: AnswerBlock[] = [{ block_id: 0, group: 0, kind: "paragraph", text: "Mənbəsiz iddia.", citation_ids: [], calc_refs: [], verified: false, flags: ["uncited"] },
                                   { block_id: 1, group: 1, kind: "paragraph", text: "Zəif iddia.", citation_ids: [1], calc_refs: [], verified: false, flags: ["weak_support"] }];
    withResp(FX.doc, <AnswerBlocks blocks={blocks} />);
    expect(screen.getByText("Mənbəsiz")).toBeInTheDocument(); expect(screen.getByText("Zəif dəstək")).toBeInTheDocument();
    expect(document.querySelectorAll('[data-verified="false"]').length).toBe(2);
  });
  it("markdown is safe: html, scripts, images and event handlers never reach the DOM", () => {
    setup();
    const evil = "**qalın** <script>window.__x=1</script> <img src=x onerror=\"window.__x=2\"> ![p](http://evil/x.png) <iframe src='//evil'></iframe>";
    const blocks: AnswerBlock[] = [{ block_id: 0, group: 0, kind: "paragraph", text: evil, citation_ids: [], calc_refs: [], verified: true, flags: [] }];
    withResp(FX.doc, <AnswerBlocks blocks={blocks} />);
    expect(document.querySelector("script,img,iframe,style")).toBeNull();
    expect((window as unknown as { __x?: number }).__x).toBeUndefined();
    expect(document.querySelector("strong")?.textContent).toBe("qalın");
  });
  it("incident card shows only real fields; timeline and cause keep their citations", () => {
    setup(); withResp(FX.incident, <IncidentCard ia={FX.incident.incident_analysis!} />);
    const ia = FX.incident.incident_analysis!;
    expect(screen.getByTestId("confirmed-cause").textContent).toContain(ia.confirmed_cause!.text);
    expect(within(screen.getByTestId("timeline")).getAllByRole("listitem").length).toBe(ia.timeline.length);
    expect(screen.getByTestId("confirmed-cause").querySelectorAll("[data-citation]").length).toBe(ia.confirmed_cause!.citation_ids.length);
  });
  it("incident card adapts to another incident and omits missing sections instead of inventing them", () => {
    setup();
    const empty = { title: "X hadisəsi", summary: null, confirmed_cause: null, first_symptoms: [], timeline: [], downtime: null, repair_actions: [], operational_impact: [], unverified_observations: [], evidence_gaps: ["Texniki akt tapılmadı"] };
    withResp(FX.bl03, <IncidentCard ia={empty} />);
    expect(screen.queryByTestId("confirmed-cause")).toBeNull(); expect(screen.queryByTestId("timeline")).toBeNull();
    expect(screen.getByText("Səbəb təsdiqlənməyib")).toBeInTheDocument(); expect(screen.getByText("Texniki akt tapılmadı")).toBeInTheDocument();
  });
  it("incident card renders nothing when the backend gave nothing", () => {
    setup(); const none = { ...FX.incident.incident_analysis!, title: null, summary: null, confirmed_cause: null, first_symptoms: [], timeline: [], downtime: null, repair_actions: [], operational_impact: [], unverified_observations: [], evidence_gaps: [] };
    const { container } = withResp(FX.incident, <IncidentCard ia={none} />);
    expect(container.querySelector('[data-testid="incident-card"]')).toBeNull();
  });
  it("analytics: ONE chart from the backend SQL result (frontend computes nothing); inline [H] marker; no PDF citation", () => {
    setup(); renderApp(<AssistantMessage m={msg(FX.analytics)} isLast />);
    const a = FX.analytics.analytics[0];
    const rows = toRows(a.chart!);
    for (const s of a.chart!.series) for (const p of s.data) expect(rows.find((r) => r.x === String(p.x))![s.name]).toBe(p.y);
    expect(screen.getAllByTestId("chart").length).toBe(1);
    expect(screen.getByTestId("chart")).toHaveAttribute("data-chart-type", a.chart!.type);
    expect(document.querySelectorAll("[data-citation]").length).toBe(0);                        // no PDF citation for an aggregate
    expect(document.querySelectorAll("[data-calc]").length).toBeGreaterThan(0);
    expect(screen.getByTestId("open-methodology")).toBeInTheDocument();                         // methodology stays reachable, quietly
  });
  it("analytics: no data -> no empty chart is drawn", () => {
    setup(); const a = structuredClone(FX.analytics); a.analytics[0].no_data = true;
    renderApp(<AssistantMessage m={msg(a)} isLast />);
    expect(screen.queryByTestId("chart")).toBeNull();
  });
  it("H-reference opens the methodology (not a PDF) with the real SQL and period", async () => {
    setup(); renderApp(<AssistantMessage m={msg(FX.analytics)} isLast />);
    await act(async () => { fireEvent.click(document.querySelector("[data-calc]")!); });
    expect(ctx.panel?.kind).toBe("calc");
    if (ctx.panel?.kind === "calc") { expect(ctx.panel.calc.calc_id).toBe(FX.analytics.analytics[0].calc_id); expect(Object.keys(ctx.panel.calc.sql.templates).length).toBeGreaterThan(0); }
  });
  it("combined response: narrative citations + chart + separate calculation marker in one message", () => {
    setup(); renderApp(<AssistantMessage m={msg(FX.combined)} isLast />);
    expect(document.querySelectorAll("[data-block] [data-citation]").length).toBeGreaterThan(0);
    expect(document.querySelectorAll("[data-calc]").length).toBeGreaterThan(0);
    expect(screen.getAllByTestId("chart").length).toBe(1);
    expect(screen.queryByTestId("incident-card")).toBeNull();
    const a = FX.combined.analytics[0];
    expect(a.period.date_from).toBe("2026-11-01"); expect(a.period.date_to).toBe("2026-11-30");
  });
  it("chart component renders bar and line specs from the backend", () => {
    setup();
    const line = FX.report.charts.map((c) => c.chart).find((c) => c.type === "line")!;
    const { container } = renderApp(<AnalyticsChart chart={line} />);
    expect(container.querySelector('[data-chart-type="line"]')).not.toBeNull();
  });
});

describe("loading / error / warning states", () => {
  it("error message with retry for the last message", async () => {
    setup(); const m = { id: "e", kind: "assistant" as const, text: "", createdAt: 1, error: { code: "network", message: "Backend ilə əlaqə qurulmadı." }, question: "sual?" };
    renderApp(<AssistantMessage m={m} isLast />);
    expect(screen.getByRole("alert")).toHaveTextContent("Backend ilə əlaqə qurulmadı.");
    expect(screen.getByRole("button", { name: /Yenidən cəhd et/ })).toBeInTheDocument();
  });
  it("backend warnings are translated into friendly Azerbaijani without technical noise", () => {
    const w = friendlyWarnings([{ code: "llm_unavailable", message: "LLM service is unreachable" }, { code: "citation_added", message: "x" },
      { code: "retrieval_not_exhaustive", message: "x" }, { code: "analytics_access_denied", message: "'sales' rolu … çıxış hüququna malik deyil" }]);
    expect(w[0].level).toBe("error"); expect(w[0].text).toMatch(/Süni intellekt/); expect(w.some((x) => x.code === "citation_added")).toBe(false);
    expect(w.find((x) => x.code === "analytics_access_denied")!.text).toContain("çıxış hüququna malik deyil");
  });
  it("no-answer response (LLM down) lists candidate sources instead of fabricating text", () => {
    setup(); const r = structuredClone(FX.doc); r.answer = null; r.answer_blocks = []; r.citations = []; r.candidate_sources = FX.doc.citations;
    r.warnings = [{ code: "llm_unavailable", message: "LLM service is unreachable" }];
    renderApp(<AssistantMessage m={msg(r)} isLast />);
    expect(screen.getByText("Cavab mətni yaradılmadı.")).toBeInTheDocument(); expect(screen.getAllByText(/Tapılmış mənbələr/).length).toBeGreaterThan(0);
    expect(screen.getByText(/Süni intellekt xidməti hazırda əlçatan deyil/)).toBeInTheDocument();
  });
  it("clarification suggestions send real follow-up questions", async () => {
    const calls = mockFetch(backend());
    const r = structuredClone(FX.doc); r.clarification = { question: "Hansı tarix?", suggested_events: [{ downtime_id: "DT-1", date: "2026-11-29", line_id: "BL-02", duration_min: 70 }], basis: "SQL" };
    renderApp(<AssistantMessage m={msg(r)} isLast />);
    await act(async () => { await ctx.login("mgr", "Str0ngPassw0rd"); });
    await act(async () => { fireEvent.click(screen.getByText(/2026-11-29 · BL-02 · 70 dəq/)); });
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/api/ask") && JSON.parse(String(c.init?.body)).question.includes("BL-02"))).toBe(true));
  });
});


describe("login screen", () => {
  it("has no role selector; shows a clear error on wrong credentials, clears the password and never reveals which part was wrong", async () => {
    mockFetch(backend());
    renderApp(<Login />);
    expect(document.querySelector("select")).toBeNull();
    expect(screen.queryByText(/Demo rol/)).toBeNull();
    fireEvent.change(screen.getByTestId("login-user"), { target: { value: "mgr" } });
    fireEvent.change(screen.getByTestId("login-pass"), { target: { value: "bad" } });
    await act(async () => { fireEvent.click(screen.getByTestId("login-submit")); });
    await waitFor(() => expect(screen.getByTestId("login-error")).toHaveTextContent("İstifadəçi adı və ya parol yanlışdır"));
    expect((screen.getByTestId("login-pass") as HTMLInputElement).value).toBe("");
    expect(ctx.user).toBeNull();
  });
  it("demo mode (only when the backend announces it): role cards, no password field, backend creates the session", async () => {
    const calls = mockFetch(backend((u, init, st) => {
      if (u.endsWith("/api/auth/demo")) return json({ enabled: true, accounts: [{ role: "admin", label: "Administrator" }, { role: "manager", label: "Menecer" }, { role: "production", label: "İstehsalat əməkdaşı" }, { role: "sales", label: "Satış əməkdaşı" }] });
      if (u.endsWith("/api/auth/demo-login")) { const role = JSON.parse(String(init?.body)).username; if (!["admin","manager","production","sales"].includes(role)) return json({ detail: { code: "demo_unknown_user", message: "Belə demo istifadəçi yoxdur." } }, 404); st!.user = role === "sales" ? "sales1" : "mgr"; return json({ user: { id: 1, username: st!.user, display_name: role, role }, csrf_token: "csrf-x" }); }
      return undefined;
    }));
    renderApp(<Login />);
    await screen.findByTestId("demo-login");
    for (const r of ["admin", "manager", "production", "sales"]) expect(screen.getByTestId(`demo-role-${r}`)).toBeInTheDocument();
    expect(screen.queryByTestId("login-pass")).toBeNull();
    expect(document.body.innerHTML).not.toMatch(/Str0ngPassw0rd|password":/);
    await act(async () => { fireEvent.click(screen.getByTestId("demo-role-sales")); });
    expect((screen.getByTestId("demo-username") as HTMLInputElement).value).toBe("sales");   // suggestion fills the input
    await act(async () => { fireEvent.click(screen.getByTestId("demo-submit")); });
    await waitFor(() => expect(ctx.user?.role).toBe("sales"));
    const body = JSON.parse(String(calls.find((c) => c.url.endsWith("/api/auth/demo-login"))!.init!.body));
    expect(body).toEqual({ username: "sales" });                                                    // only a role name is sent - never a credential
  });
  it("demo mode off (default): normal username/password form, no role cards", async () => {
    mockFetch(backend()); renderApp(<Login />);
    await waitFor(() => expect(screen.getByTestId("login-form")).toBeInTheDocument());
    expect(screen.queryByTestId("demo-login")).toBeNull();
  });
  it("demo mode: typed unsupported username shows a clear error and no session", async () => {
    mockFetch(backend((u, init) => {
      if (u.endsWith("/api/auth/demo")) return json({ enabled: true, accounts: [{ role: "admin", label: "Administrator" }] });
      if (u.endsWith("/api/auth/demo-login")) return json({ detail: { code: "demo_unknown_user", message: "Belə demo istifadəçi yoxdur." } }, 404);
      return undefined;
    }));
    renderApp(<Login />);
    await screen.findByTestId("demo-login");
    fireEvent.change(screen.getByTestId("demo-username"), { target: { value: "root" } });
    await act(async () => { fireEvent.click(screen.getByTestId("demo-submit")); });
    expect(await screen.findByTestId("login-error")).toHaveTextContent("Belə demo istifadəçi yoxdur");
    expect(ctx.user).toBeNull();
  });
  it("successful login opens the identity resolved by the server", async () => {
    mockFetch(backend());
    renderApp(<Login />);
    fireEvent.change(screen.getByTestId("login-user"), { target: { value: "sales1" } });
    fireEvent.change(screen.getByTestId("login-pass"), { target: { value: "Str0ngPassw0rd" } });
    await act(async () => { fireEvent.click(screen.getByTestId("login-submit")); });
    await waitFor(() => expect(ctx.user?.role).toBe("sales"));
  });
  it("submit is disabled while the request is running (no double submit)", async () => {
    mockFetch(backend((u) => (u.endsWith("/api/auth/login") ? new Promise<Response>(() => {}) : undefined)));
    renderApp(<Login />);
    fireEvent.change(screen.getByTestId("login-user"), { target: { value: "mgr" } });
    fireEvent.change(screen.getByTestId("login-pass"), { target: { value: "Str0ngPassw0rd" } });
    await act(async () => { fireEvent.click(screen.getByTestId("login-submit")); });
    expect(screen.getByTestId("login-submit")).toBeDisabled();
  });
});

describe("report workspace (real report documents)", () => {
  const rep = FX.report;
  it("renders the stored report: KPIs, charts, sections, recommendations (flagged), limitations and references", () => {
    mockFetch(backend()); renderApp(<ReportDocView doc={rep} />);
    expect(screen.getByTestId("report-title")).toHaveTextContent(rep.title);
    const kpis = screen.getByTestId("report-kpis");
    const digits = kpis.textContent!.replace(/[^\d]/g, "");
    for (const k of rep.kpis.slice(0, 4)) expect(digits).toContain(String(k.value).replace(/\D/g, ""));
    expect(screen.getAllByTestId("chart").length).toBe(rep.charts.length);
    expect(document.querySelectorAll("[data-section]").length).toBe(rep.sections.length);
    expect(screen.getAllByText("fakt deyil").length).toBeGreaterThan(0);
    expect(screen.getByTestId("report-limitations").children.length).toBe(rep.limitations.length);
    expect(within(screen.getByTestId("report-citations")).getAllByRole("row").length).toBe(rep.citations.length + 1);
    expect(screen.getByText(/AI şərhi \(/)).toBeInTheDocument();
  });
  it("narrative citation markers in the report resolve to the report's own citations; clicking opens the evidence panel", async () => {
    mockFetch(backend()); renderApp(<ReportDocView doc={rep} />);
    const markers = document.querySelectorAll("[data-block] [data-citation]");
    expect(markers.length).toBeGreaterThan(0);
    const nums = new Set(rep.citations.map((c) => c.citation_id));
    markers.forEach((m) => expect(nums.has(Number(m.getAttribute("data-citation")))).toBe(true));
    await act(async () => { fireEvent.click(markers[0]); });
    expect(ctx.panel?.kind).toBe("evidence");
    if (ctx.panel?.kind === "evidence") expect(ctx.panel.citation.evidence_id).toBe(rep.citations.find((c) => c.citation_id === Number(markers[0].getAttribute("data-citation")))!.evidence_id);
    await act(async () => { fireEvent.click(document.querySelector("[data-calc]")!); });
    expect(ctx.panel?.kind).toBe("calc");
  });
  it("chart data in the report equals the calculation's SQL figures (KPI = chart = table)", () => {
    const h1 = rep.calculations.find((c) => c.metric === "downtime_by_line")!;
    const tbl = rep.tables.find((t) => t.calc_ref === h1.ref_id)!;
    const ch = rep.charts.find((c) => c.calc_ref === h1.ref_id)!.chart;
    const unplanned = Object.fromEntries(ch.series.find((s) => s.name === "Plansız")!.data.map((p) => [p.x, p.y]));
    for (const row of tbl.rows) expect(unplanned[String(row[0])]).toBe(row[2]);
    for (const k of rep.kpis.filter((k) => k.calc_ref === h1.ref_id && k.label === "Plansız dayanma")) expect(unplanned[k.group!]).toBe(k.value);
  });
  it("tables are collapsible and show the stored rows", () => {
    mockFetch(backend()); renderApp(<ReportDocView doc={rep} />);
    const t = rep.tables[0];
    fireEvent.click(screen.getAllByText(new RegExp("Cədvəl: "))[0]);
    expect(within(document.querySelector(".max-h-72")!).getAllByRole("row").length).toBe(t.rows.length + 1);
  });
  it("without AI narrative the report says so and invents no prose", () => {
    mockFetch(backend());
    const d = structuredClone(rep); d.generation.narrative_available = false; d.generation.llm = null; d.sections.forEach((s) => (s.blocks = [])); d.executive_summary = [];
    renderApp(<ReportDocView doc={d} />);
    expect(screen.getByText("AI şərhi mövcud deyil")).toBeInTheDocument();
    expect(screen.getByText("Xülasə mətni yaradılmayıb.")).toBeInTheDocument();
  });
  it("incident report document renders from another real report (not hardcoded to the monthly one)", () => {
    mockFetch(backend()); renderApp(<ReportDocView doc={FX.incidentReport} />);
    expect(screen.getByTestId("report-title")).toHaveTextContent("Hadisə hesabatı");
    expect(document.querySelector('[data-section="incidents"]')).not.toBeNull();
  });
  it("job card follows the REAL job states and enables PDF only when completed", async () => {
    const seq = ["queued", "collecting", "narrating", "rendering", "completed"]; let i = 0;
    mockFetch(backend((u) => {
      if (u.includes("/api/reports/r1")) { const st = seq[Math.min(i++, seq.length - 1)]; return json({ id: "r1", title: "Hesabat", status: st, stage: st, error: null, request: "q", conversationId: null, createdAt: 1, finishedAt: null, pdfAvailable: st === "completed", timings: null }); }
    }));
    renderApp(<ReportJobCard job={{ id: "r1", status: "queued", title: "Hesabat", duplicate: false, scope: {} }} />);
    await act(async () => { await ctx.login("mgr", "Str0ngPassw0rd"); });
    await waitFor(() => expect(screen.getByTestId("report-status")).toHaveTextContent("Məlumat toplanır"), { timeout: 4000 });
    expect(screen.queryByTestId("pdf-download")).toBeNull();
    await waitFor(() => expect(screen.getByTestId("report-status")).toHaveTextContent("Hazırdır"), { timeout: 8000 });
    expect(screen.getByTestId("pdf-download")).toBeEnabled();
  }, 15000);
  it("failed job shows the reason and offers no PDF", async () => {
    mockFetch(backend((u) => (u.includes("/api/reports/r2") ? json({ id: "r2", title: "", status: "failed", stage: "failed", error: "Bu hesabat üçün sizin rola açıq məlumat yoxdur.", request: "q", conversationId: null, createdAt: 1, finishedAt: 2, pdfAvailable: false, timings: null }) : undefined)));
    renderApp(<ReportJobCard job={{ id: "r2", status: "queued", title: "Hesabat", duplicate: false, scope: {} }} />);
    await act(async () => { await ctx.login("sales1", "Str0ngPassw0rd"); });
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("açıq məlumat yoxdur"));
    expect(screen.queryByTestId("pdf-download")).toBeNull();
  });
});
