// Real-browser check of the username-only demo login (no Grok). Needs a backend with DEMO_LOGIN_ENABLED=true; E2E_BASE=http://127.0.0.1:5181
import { chromium } from "playwright-core";
const BASE = process.env.E2E_BASE ?? "http://127.0.0.1:5181";
const SHOTS = new URL("./screenshots/", import.meta.url).pathname;
const res = []; const check = (n, ok, d = "") => { res.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${n}${d ? " — " + d : ""}`); };
const browser = await chromium.launch({ executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", headless: true });
const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "az-AZ" })).newPage();
const me = () => page.evaluate(async () => (await (await fetch("/api/auth/me", { credentials: "same-origin" })).json()).user);
const logout = async () => { await page.getByTestId("user-menu").click(); await page.getByTestId("logout").click(); await page.getByTestId("demo-login").waitFor(); };
await page.goto(BASE); await page.getByTestId("demo-login").waitFor();
check("L1 single username input, no password/PIN/code fields", (await page.getByTestId("demo-username").count()) === 1 && (await page.locator('input[type="password"]').count()) === 0 && (await page.locator("input").count()) === 1);
const chips = (await page.locator('[data-testid^="demo-role-"]').allTextContents()).map((s) => s.trim());
check("L2 four suggestions", JSON.stringify(chips) === JSON.stringify(["admin", "manager", "production", "sales"]), chips.join(","));
check("L3 single Daxil ol button", (await page.getByTestId("demo-submit").innerText()).trim() === "Daxil ol" && (await page.getByTestId("demo-submit").isDisabled()));
await page.screenshot({ path: SHOTS + "demo-login-1-empty.png" });
const ROLE = { admin: "admin", manager: "manager", production: "production", sales: "sales" };
for (const u of Object.keys(ROLE)) {
  await page.getByTestId(`demo-role-${u}`).click();
  check(`${u}: chip fills input`, (await page.getByTestId("demo-username").inputValue()) === u);
  if (u === "admin") await page.screenshot({ path: SHOTS + "demo-login-2-filled.png" });
  await page.getByTestId("demo-submit").click(); await page.getByTestId("workspace").waitFor({ timeout: 20000 });
  const m = await me();
  check(`${u}: backend session for role ${u}`, m?.username === u && m?.role === ROLE[u], `${m?.username}/${m?.role}`);
  const admin = await page.evaluate(async () => (await fetch("/api/admin/users", { credentials: "same-origin" })).status);
  check(`${u}: admin API ${u === "admin" ? "200" : "403"}`, admin === (u === "admin" ? 200 : 403), String(admin));
  if (u === "admin") await page.screenshot({ path: SHOTS + "demo-login-3-workspace-admin.png" });
  await logout();
}
// typed manually (with case/space), Enter key submits
await page.getByTestId("demo-username").fill("  Sales "); await page.getByTestId("demo-username").press("Enter"); await page.getByTestId("workspace").waitFor({ timeout: 20000 });
check("typed ' Sales ' + Enter -> sales session", (await me())?.username === "sales"); await logout();
// unsupported
await page.getByTestId("demo-username").fill("root"); await page.getByTestId("demo-submit").click(); await page.getByTestId("login-error").waitFor();
const err = await page.getByTestId("login-error").innerText();
check("unsupported username -> clear error, still on login", /yoxdur/.test(err) && (await page.getByTestId("workspace").count()) === 0, err);
await page.screenshot({ path: SHOTS + "demo-login-4-error.png" });
check("no session after the error", (await page.evaluate(async () => (await fetch("/api/auth/me", { credentials: "same-origin" })).status)) === 401);
await browser.close();
console.log(res.every(Boolean) ? "ALL PASS" : "SOME FAILED"); process.exit(res.every(Boolean) ? 0 : 1);
