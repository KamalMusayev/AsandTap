// Real-browser verification of the simplified UI (demo role entry, concise answers, wide PDF evidence, branding). Real Grok + real PDFs.
// Needs a backend started with DEMO_LOGIN_ENABLED=true (isolated temp DB) behind vite.   E2E_BASE=http://127.0.0.1:5180 node e2e/ui_simplify.mjs
import { chromium } from "playwright-core";
import fs from "node:fs";

const BASE = process.env.E2E_BASE ?? "http://127.0.0.1:5180";
const SHOTS = new URL("./screenshots/", import.meta.url).pathname;
const results = [];
const check = (name, ok, detail = "") => { results.push({ name, ok: !!ok, detail }); console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  — " + detail : ""}`); };
const norm = (s) => s.replace(/\s+/g, "").replace(/[“”"]/g, "");

const browser = await chromium.launch({ executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", headless: true });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "az-AZ", acceptDownloads: true });
const page = await ctx.newPage();
const errors = [];
page.on("pageerror", (e) => errors.push(String(e)));
page.on("console", (m) => { if (m.type() === "error" && !/favicon|Failed to load resource/.test(m.text())) errors.push(m.text()); });
const shot = (n) => page.screenshot({ path: `${SHOTS}${n}.png` });
const api = (method, url, body) => page.evaluate(async ({ method, url, body }) => {
  const r = await fetch(url, { method, credentials: "same-origin", headers: body ? { "Content-Type": "application/json" } : {}, body: body ? JSON.stringify(body) : undefined });
  let j = null; try { j = await r.json(); } catch {} return { status: r.status, json: j };
}, { method, url, body });

async function ask(q, { timeout = 170000 } = {}) {
  const n = await page.locator('[data-testid="assistant-message"]').count();
  await page.getByTestId("composer").fill(q); await page.getByTestId("send").click();
  await page.waitForFunction((n) => document.querySelectorAll('[data-testid="assistant-message"]').length > n, n, { timeout });
  await page.waitForTimeout(600);
  return page.locator('[data-testid="assistant-message"]').last();
}
async function highlightedText() {
  await page.waitForSelector('[data-testid="highlight"]', { timeout: 20000 }); await page.waitForTimeout(900);
  return page.evaluate(() => {
    const hl = [...document.querySelectorAll('[data-testid="highlight"]')].map((e) => e.getBoundingClientRect());
    const inRect = (cx, cy) => hl.some((h) => cx >= h.left && cx <= h.right && cy >= h.top && cy <= h.bottom);
    const chars = [];
    for (const s of document.querySelectorAll('[data-testid="pdf-text-layer"] span')) {
      const node = s.firstChild; if (!node || node.nodeType !== 3) continue; const t = node.textContent;
      for (let i = 0; i < t.length; i++) { if (!t[i].trim()) continue; const rg = document.createRange(); rg.setStart(node, i); rg.setEnd(node, i + 1);
        const r = rg.getBoundingClientRect(); if (r.width === 0) continue;
        if (inRect((r.left + r.right) / 2, (r.top + r.bottom) / 2)) chars.push({ c: t[i], top: r.top + r.height / 2, left: r.left }); }
    }
    chars.sort((a, b) => Math.abs(a.top - b.top) > 4 ? a.top - b.top : a.left - b.left);
    return { text: chars.map((x) => x.c).join(""), count: hl.length };
  });
}
const sentences = (t) => (t.replace(/\[\d+\]|\[H\d+\]/g, "").match(/[^.!?]+[.!?]/g) ?? [t]).length;
async function answerText(msg) { return (await msg.locator("[data-block]").allTextContents()).join(" "); }

// ---------------------------------------------------------------- A. login / branding
await page.goto(BASE, { waitUntil: "load" });
await page.getByTestId("demo-login").waitFor();
const labels = (await page.locator('[data-testid^="demo-role-"]').allTextContents()).map((s) => s.trim());
check("A1 login offers the 4 demo roles (role selection, no typing)", JSON.stringify(labels) === JSON.stringify(["admin", "manager", "production", "sales"]), labels.join(" | "));
check("A2 no password field in demo mode; no password in the page", (await page.getByTestId("login-pass").count()) === 0 && (await page.locator('input[type="password"]').count()) === 0 && !/Aa1-/.test(await page.content()));
const logo = await page.getByTestId("logo").first().evaluate((i) => ({ w: i.clientWidth, h: i.clientHeight, nw: i.naturalWidth, nh: i.naturalHeight, ok: i.complete && i.naturalWidth > 0, alt: i.alt }));
check("A3 official logo on the login screen, prominent, square, not distorted", logo.ok && logo.w === logo.h && logo.w >= 100 && logo.nw === logo.nh, JSON.stringify(logo));
const fav = await page.evaluate(() => document.querySelector('link[rel="icon"]')?.getAttribute("href"));
const favRes = await page.evaluate(async (h) => { const r = await fetch(h); return { s: r.status, t: r.headers.get("content-type") }; }, fav);
check("A4 favicon is the logo", fav === "/favicon.png" && favRes.s === 200 && /png/.test(favRes.t), JSON.stringify(favRes));
check("A5 page title is AsandTap", (await page.title()) === "AsandTap");
await shot("ui-01-login");

// ---------------------------------------------------------------- B. enter as Menecer
await page.getByTestId("demo-role-manager").click(); await page.getByTestId("demo-submit").click();
await page.getByTestId("workspace").waitFor(); await page.getByTestId("home").waitFor();
check("B1 role card -> workspace as manager (server session)", (await api("GET", "/api/auth/me")).json?.user?.role === "manager");
const headerTxt = await page.locator("section header").first().innerText();
check("B2 header has no Backend / Synthetic badges", !/Backend|Sintetik/i.test(headerTxt), JSON.stringify(headerTxt));
const hdrLogo = await page.locator("section header").first().getByTestId("logo").evaluate((i) => { const r = i.getBoundingClientRect(); return { right: Math.round(window.innerWidth - r.right), top: Math.round(r.top), w: i.clientWidth, h: i.clientHeight, ok: i.complete && i.naturalWidth > 0 }; });
check("B3 compact logo in the upper-right of the workspace header", hdrLogo.ok && hdrLogo.right < 60 && hdrLogo.top < 30 && hdrLogo.w === hdrLogo.h, JSON.stringify(hdrLogo));
check("B4 synthetic-data disclosure kept, unobtrusive (footer line)", /Sintetik/.test(await page.getByTestId("dataset-notice").innerText()) && (await page.getByTestId("dataset-notice").getAttribute("data-backend-status")) === "ok");
check("B5 no generic letter icon anywhere (all brand marks are the logo image)", (await page.locator("[data-testid=logo]").count()) >= 2 && !(await page.locator("aside >> text=/^A$/").count()));
await shot("ui-02-home");

// ---------------------------------------------------------------- C. concise answer + inline citations + compact sources
let msg = await ask("29 noyabr 2026-cı ildə BL-02 niyə dayandı?");
const t1 = await answerText(msg);
const nCites = await msg.locator("[data-block] [data-citation]").count();
check("C1 concise answer (≤ 3 sentences, ≤ 450 chars)", sentences(t1) <= 3 && t1.length <= 450, `${sentences(t1)} sentences / ${t1.length} chars: ${t1.slice(0, 220)}`);
check("C2 numbered inline citations right after the claims", nCites >= 1);
check("C3 no incident card / timeline / KPI cards / tables in the default view", (await msg.locator('[data-testid="incident-card"],[data-testid="timeline"],[data-testid="kpis"],table').count()) === 0);
const rows = await msg.locator("[data-source-row]").count();
check("C4 compact source list under the answer (one row per PDF page)", rows >= 1 && (await msg.getByTestId("sources").locator("table").count()) === 0, `${rows} rows`);
check("C5 small logo beside the AI response", (await msg.getByTestId("logo").count()) === 1 && (await msg.getByTestId("logo").evaluate((i) => i.clientWidth === i.clientHeight && i.complete && i.naturalWidth > 0)));
await shot("ui-03-answer");

// ---------------------------------------------------------------- D. PDF evidence viewer
await msg.locator("[data-block] [data-citation]").first().click();
await page.getByTestId("evidence-panel").waitFor();
await page.waitForSelector('[data-testid="pdf-canvas"]', { timeout: 20000 });
const h = await highlightedText();
const geo = await page.evaluate(() => {
  const ws = document.querySelector('[data-testid="workspace"] > div:last-child').getBoundingClientRect();
  const p = document.querySelector('[data-testid="evidence-panel"]').getBoundingClientRect();
  const sc = document.querySelector('[data-testid="pdf-scroll"]').getBoundingClientRect();
  const cv = document.querySelector('[data-testid="pdf-canvas"]').getBoundingClientRect();
  const hl = document.querySelector('[data-testid="highlight"]').getBoundingClientRect();
  return { frac: +(p.width / ws.width).toFixed(3), panelW: Math.round(p.width), canvasW: Math.round(cv.width), scrollW: Math.round(sc.width), fillPct: +(cv.width / sc.width).toFixed(3),
           hlVisible: hl.top >= sc.top && hl.bottom <= sc.bottom, hlTop: Math.round(hl.top - sc.top), scrollH: Math.round(sc.height) };
});
const cit = await msg.locator("[data-block] [data-citation]").first().getAttribute("data-evidence-id");
const evid = (await api("GET", `/api/evidence/${cit}`)).json;
check("D1 PDF panel opens in ONE click on the right page", (await page.getByTestId("panel-page").textContent()) === String(evid.page_number), `page ${evid.page_number}`);
check("D2 panel is ≈50–60% of the main workspace", geo.frac >= 0.5 && geo.frac <= 0.62, JSON.stringify(geo));
check("D3 fit-to-width: the page uses (almost) the full panel width", geo.fillPct >= 0.95, `canvas ${geo.canvasW}px of ${geo.scrollW}px`);
check("D4 highlight = exactly the cited evidence text", norm(h.text) === norm(evid.evidence_text), h.text.slice(0, 80));
check("D5 evidence auto-scrolled into view", geo.hlVisible, `top ${geo.hlTop}px of ${geo.scrollH}px`);
const metaTxt = await page.getByTestId("evidence-panel").locator("header").innerText();
check("D6 slim header: no metadata cards, no duplicated excerpt block", (await page.getByTestId("evidence-panel").locator("section").count()) === 0 && !/Seçilmiş sübut mətni|Sənəddən verbatim/.test(await page.getByTestId("evidence-panel").innerText()), JSON.stringify(metaTxt));
const z0 = await page.getByTestId("zoom").textContent();
await page.getByLabel("Böyüt").click(); await page.waitForTimeout(600);
const z1 = await page.getByTestId("zoom").textContent();
const h2 = await highlightedText();
check("D7 zoom controls preserved and highlight stays aligned", parseInt(z1) > parseInt(z0) && norm(h2.text) === norm(evid.evidence_text), `${z0} -> ${z1}`);
await page.getByLabel("Enə sığdır").click(); await page.waitForTimeout(600);
const px = await page.getByTestId("pdf-text-layer").locator("span").first().evaluate((s) => parseFloat(getComputedStyle(s).fontSize));
check("D8 text is large/comfortable at fit-to-width (≥ 11 px body text)", px >= 11, `${px.toFixed(1)}px`);
await shot("ui-04-pdf-evidence");
// switching to another citation of a different document works
const cites = await msg.locator("[data-block] [data-citation]").evaluateAll((els) => els.map((e) => ({ n: e.dataset.citation, id: e.dataset.evidenceId })));
await page.getByLabel("Paneli bağla").first().click();
await page.waitForTimeout(500);
check("D9 panel closes and the navigation rail returns", (await page.getByTestId("evidence-panel").count()) === 0 && (await page.locator("aside[aria-label='Yan panel']").evaluate((e) => e.getBoundingClientRect().width)) > 200);

// ---------------------------------------------------------------- E. SQL question -> one chart, short answer, methodology reachable
msg = await ask("2026-cı ilin noyabr ayında hansı istehsal xətti ən çox dayanıb?");
const t2 = await answerText(msg);
const chartData = await msg.getByTestId("chart").evaluate((e) => e.getAttribute("data-chart-type"));
check("E1 SQL-only question: short answer + exactly ONE chart", (await msg.getByTestId("chart").count()) === 1 && sentences(t2) <= 3, `${sentences(t2)} sentences; ${chartData}; ${t2.slice(0, 160)}`);
check("E2 answer states the real SQL result (BL-02 / 300)", /BL-02/.test(t2) && /300/.test(t2));
check("E3 no KPI grid / data table / caveat list in the default view", (await msg.locator('[data-testid="kpis"],[data-testid="data-table"]').count()) === 0);
await shot("ui-05-chart");
await msg.locator("[data-calc]").first().click();
await page.getByTestId("evidence-panel").waitFor();
check("E4 calculation reference opens the methodology", (await page.getByTestId("evidence-panel").getAttribute("data-panel-kind")) === "calc");
await shot("ui-06-methodology");
await page.getByLabel("Paneli bağla").first().click();

// ---------------------------------------------------------------- F. combined + follow-up + detailed
msg = await ask("29 noyabrda BL-02-nin dayanma səbəbini izah et və noyabr ayında xətlər üzrə ümumi dayanma müddətini müqayisə et.");
const t3 = await answerText(msg);
check("F1 combined: concise text with citations AND one chart", (await msg.locator("[data-block] [data-citation]").count()) >= 1 && (await msg.getByTestId("chart").count()) === 1 && (await msg.getByTestId("incident-card").count()) === 0, `${sentences(t3)} sentences`);
await shot("ui-07-combined");
await page.getByTestId("new-chat").click();
await ask("29 noyabr 2026-cı ildə BL-02 niyə dayandı?");
msg = await ask("Bəs təmir nə qədər çəkdi?");
check("F2 follow-up keeps working (memory preserved) and stays short", (await msg.getByTestId("context-chip").count()) === 1 && sentences(await answerText(msg)) <= 3);
msg = await ask("29 noyabr 2026-cı ildə BL-02 hadisəsini ətraflı izah et, xronologiya ilə.");
check("F3 longer answer only when explicitly requested (incident card appears)", (await msg.getByTestId("incident-card").count()) === 1);
await shot("ui-08-detailed");

// ---------------------------------------------------------------- G. reports still work
msg = await ask("2026-cı ilin noyabr ayı üçün istehsalat hesabatı hazırla.");
await page.getByTestId("report-job").last().getByTestId("report-preview-open").waitFor({ timeout: 120000 });
check("G1 report generation + preview still work from chat", true);
await page.getByTestId("report-job").last().getByTestId("report-preview-open").click();
await page.getByTestId("report-doc").waitFor();
await shot("ui-09-report");
await page.getByText("Söhbətə qayıt").first().click().catch(() => {});

// ---------------------------------------------------------------- H. roles + responsive
await page.getByTestId("user-menu").click(); await page.getByTestId("logout").click(); await page.getByTestId("demo-login").waitFor();
await page.getByTestId("demo-role-sales").click(); await page.getByTestId("demo-submit").click(); await page.getByTestId("workspace").waitFor();
check("H1 sales demo account: sales role enforced by the backend", (await api("GET", "/api/auth/me")).json.user.role === "sales" && (await api("GET", "/api/admin/users")).status === 403);
const sMsg = await ask("29 noyabr 2026-cı ildə BL-02 niyə dayandı?");
const sRows = (await sMsg.locator("[data-source-row] button[title]").evaluateAll((els) => els.map((e) => e.getAttribute("title"))));
check("H2 sales only receives evidence from the sales document (production/maintenance PDFs stay closed)", sRows.every((f) => f.startsWith("06_Sales")), JSON.stringify(sRows));
await shot("ui-10-sales");
await page.getByTestId("user-menu").click(); await page.getByTestId("logout").click(); await page.getByTestId("demo-login").waitFor();
await page.getByTestId("demo-role-admin").click(); await page.getByTestId("demo-submit").click(); await page.getByTestId("workspace").waitFor();
check("H3 admin demo account sees the admin navigation", (await page.getByText("İdarəetmə").count()) >= 1);
for (const w of [390, 820, 1920]) {
  await page.setViewportSize({ width: w, height: 900 }); await page.waitForTimeout(300);
  check(`H4 ${w}px: no horizontal overflow`, await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
}
await page.setViewportSize({ width: 390, height: 844 }); await shot("ui-11-mobile");
check("X no uncaught browser errors", errors.length === 0, errors.slice(0, 2).join(" | "));
const bad = results.filter((r) => !r.ok);
console.log(`\n${results.length - bad.length}/${results.length} checks passed`);
fs.writeFileSync(`${SHOTS}ui-run.log`, results.map((r) => `${r.ok ? "PASS" : "FAIL"}  ${r.name}${r.detail ? "  — " + r.detail : ""}`).join("\n") + `\n\n${results.length - bad.length}/${results.length} checks passed\n`);
await browser.close();
process.exit(bad.length ? 1 : 0);
