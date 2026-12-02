import { describe, expect, it } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import Admin from "../components/Admin";
import SourceLibrary from "../components/SourceLibrary";
import App from "../App";
import { backend, ctx, json, mockFetch, renderApp } from "./helpers";

const PW = "Str0ngPassw0rd";
const ADMIN_USERS = [{ id: 1, username: "adm", email: null, display_name: "Administrator", role: "admin", active: true },
                     { id: 4, username: "sales1", email: "s@x.az", display_name: "Satış", role: "sales", active: true }];
const ACCESS = { roles: ["admin", "manager", "sales"], departments: { sales: ["admin", "manager", "sales"], management: ["admin", "manager"] }, tables: {}, documents: [] };
const SOURCES = [
  { file: "06_Sales_Dispatch_And_Orders.pdf", title: "Satış və göndəriş", department: "sales", pages: 50, date_from: "2026-10-12", date_to: "2026-11-30", chunks: 400, type: "PDF (orijinal)" },
  { file: "02_Maintenance_Repair_And_PM_Orders.pdf", title: "Texniki xidmət aktları", department: "maintenance", pages: 50, date_from: "2026-10-12", date_to: "2026-11-30", chunks: 400, type: "PDF (orijinal)" },
];
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 30)); });

describe("admin panel", () => {
  const setup = () => {
    const calls = mockFetch(backend((u, init) => {
      const m = init?.method ?? "GET";
      if (u.endsWith("/api/admin/users") && m === "GET") return json(ADMIN_USERS);
      if (u.endsWith("/api/admin/access")) return json(ACCESS);
      if (u.endsWith("/api/admin/users") && m === "POST") return json({ user: { id: 9, username: "yeni", email: null, display_name: "yeni", role: "sales", active: true }, generated_password: "Gen3ratedPw1x" });
      if (/\/api\/admin\/users\/\d+$/.test(u) && m === "PATCH") return json({ ...ADMIN_USERS[1], ...JSON.parse(String(init?.body)) });
      if (u.endsWith("/reset-password")) return json({ generated_password: "Reset3dPassw0rd", note: "bir dəfə" });
    }));
    return calls;
  };
  it("lists users without any password material and changes a role through the API (with CSRF)", async () => {
    const calls = setup(); renderApp(<Admin />);
    await act(async () => { await ctx.login("adm", PW); }); await flush();
    const row = await screen.findByText("sales1");
    expect(document.body.textContent).not.toMatch(/hash|\$argon2/i);
    const sel = screen.getByLabelText("sales1 rolu") as HTMLSelectElement;
    await act(async () => { fireEvent.change(sel, { target: { value: "manager" } }); });
    const patch = calls.find((c) => c.init?.method === "PATCH")!;
    expect(JSON.parse(String(patch.init!.body))).toEqual({ role: "manager" });
    expect((patch.init!.headers as Record<string, string>)["X-CSRF-Token"]).toBe("csrf-admin");
    expect(row).toBeInTheDocument();
  });
  it("a generated password is shown once and can be dismissed; reset flow shows the new password once", async () => {
    setup(); renderApp(<Admin />);
    await act(async () => { await ctx.login("adm", PW); }); await flush();
    fireEvent.change(screen.getByLabelText("username"), { target: { value: "yeni" } });
    await act(async () => { fireEvent.click(screen.getByTestId("admin-create")); }); await flush();
    expect(screen.getByTestId("admin-secret-pw")).toHaveTextContent("Gen3ratedPw1x");
    fireEvent.click(screen.getByText("Bağla")); expect(screen.queryByTestId("admin-secret")).toBeNull();
    await act(async () => { fireEvent.click(within(document.querySelector('[data-user="sales1"]') as HTMLElement).getByText(/Parolu sıfırla/)); }); await flush();
    expect(screen.getByTestId("admin-secret-pw")).toHaveTextContent("Reset3dPassw0rd");
  });
  it("shows the department access matrix from the backend", async () => {
    setup(); renderApp(<Admin />);
    await act(async () => { await ctx.login("adm", PW); }); await flush();
    expect(within(await screen.findByTestId("admin-access")).getAllByRole("row").length).toBe(3);
  });
});

describe("authorised source library", () => {
  const mk = () => mockFetch(backend((u) => (u.includes("/api/sources") ? json(SOURCES) : undefined)));
  it("lists the documents the backend returned and filters by title/file/department", async () => {
    mk(); renderApp(<SourceLibrary />);
    await act(async () => { await ctx.login("sales1", PW); }); await flush();
    expect(await screen.findAllByText(/\.pdf$/)).toHaveLength(2);
    fireEvent.change(screen.getByTestId("source-search"), { target: { value: "texniki" } });
    expect(screen.getAllByText(/\.pdf$/)).toHaveLength(1);
    fireEvent.change(screen.getByTestId("source-search"), { target: { value: "yoxdur-belə-sənəd" } });
    expect(screen.getByTestId("no-sources")).toBeInTheDocument();
  });
  it("opening a document shows it without any citation highlight", async () => {
    mk(); renderApp(<SourceLibrary />);
    await act(async () => { await ctx.login("sales1", PW); }); await flush();
    await act(async () => { fireEvent.click((await screen.findByText("06_Sales_Dispatch_And_Orders.pdf")).closest("button")!); });
    expect(ctx.panel?.kind).toBe("source");
    expect(ctx.panel && ctx.panel.kind === "source" && ctx.panel.doc.file).toBe("06_Sales_Dispatch_And_Orders.pdf");
  });
});

describe("app gate and navigation", () => {
  it("shows the login form when there is no session and the workspace after login", async () => {
    mockFetch(backend()); render(<App />); await flush();
    expect(screen.getByTestId("login-form")).toBeInTheDocument(); expect(screen.queryByTestId("workspace")).toBeNull();
    fireEvent.change(screen.getByTestId("login-user"), { target: { value: "mgr" } });
    fireEvent.change(screen.getByTestId("login-pass"), { target: { value: PW } });
    await act(async () => { fireEvent.click(screen.getByTestId("login-submit")); });
    await waitFor(() => expect(screen.getByTestId("workspace")).toBeInTheDocument());
    expect(screen.getByTestId("user-role")).toHaveTextContent("Menecer");
  });
  it("only administrators get the management navigation (the API enforces it independently)", async () => {
    mockFetch(backend((u) => (u.includes("/api/admin") ? json([]) : undefined)));
    render(<App />); await flush();
    for (const [u, expected] of [["sales1", false], ["adm", true]] as const) {
      fireEvent.change(screen.getByTestId("login-user"), { target: { value: u } });
      fireEvent.change(screen.getByTestId("login-pass"), { target: { value: PW } });
      await act(async () => { fireEvent.click(screen.getByTestId("login-submit")); });
      await waitFor(() => expect(screen.getByTestId("workspace")).toBeInTheDocument());
      expect(!!screen.queryByText("İdarəetmə")).toBe(expected);
      await act(async () => { fireEvent.click(screen.getByTestId("user-menu")); }); await act(async () => { fireEvent.click(screen.getByTestId("logout")); });
      await waitFor(() => expect(screen.getByTestId("login-form")).toBeInTheDocument());
    }
  });
});
