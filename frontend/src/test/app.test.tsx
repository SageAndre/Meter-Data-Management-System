import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { ApiError, api, call } from "../api/client";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { errorText, t } from "../i18n";
import { fakeApi, ME } from "./fakeApi";

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <SessionProvider><AppRoutes /></SessionProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  document.cookie = "mdms_csrf=tok123; path=/";
});

describe("messages", () => {
  it("fills placeholders and explains refusal codes in plain words", () => {
    expect(t("shell.signedInAs", { name: "Amy", organization: "Alpha" })).toBe("Signed in as Amy · Alpha");
    expect(errorText("not_invited")).toMatch(/not been invited/);
    expect(errorText("some_new_code")).toBe(t("error.generic"));
  });
});

describe("API client", () => {
  it("sends the CSRF token on state-changing requests only and keeps refusal codes", async () => {
    const calls = fakeApi({
      "GET /api/me": { body: ME },
      "POST /api/auth/logout": { status: 403, body: { error: "csrf_failed" } },
    });
    await call(api.GET("/api/me"));
    await expect(call(api.POST("/api/auth/logout"))).rejects.toMatchObject({ status: 403, code: "csrf_failed" });
    expect(calls[0].headers.get("X-CSRF-Token")).toBeNull();
    expect(calls[1].headers.get("X-CSRF-Token")).toBe("tok123");
    expect(new ApiError(409, "already_member")).toBeInstanceOf(Error);
  });
});

describe("sign-in", () => {
  it("sends a signed-out visitor to sign in with Microsoft, keeping where they were going", async () => {
    fakeApi({
      "GET /api/me": { status: 401, body: { error: "not_signed_in" } },
      "GET /api/auth/config": { body: { oidc: true, provider: "entra", multi_tenant: true, dev_login: false } },
    });
    renderAt("/users");
    const link = await screen.findByRole("link", { name: "Sign in with Microsoft" });
    expect(link).toHaveAttribute("href", "/api/auth/login?return_to=%2Fusers");
    expect(screen.queryByRole("form", { name: "Development sign-in" })).toBeNull();
  });

  it("explains why sign-in was refused", async () => {
    fakeApi({
      "GET /api/me": { status: 401, body: { error: "not_signed_in" } },
      "GET /api/auth/config": { body: { oidc: true, provider: "entra", multi_tenant: true, dev_login: false } },
    });
    renderAt("/signin?error=provider_not_registered");
    expect(await screen.findByRole("alert")).toHaveTextContent("sign-in provider is not connected");
  });

  it("lets a user in several organizations choose one", async () => {
    let signedIn = false;
    const calls = fakeApi({
      "GET /api/me": () => (signedIn ? { body: ME } : { status: 401, body: { error: "not_signed_in" } }),
      "GET /api/auth/organizations": { body: { organizations: [{ id: "o1", name: "Alpha Water" }, { id: "o2", name: "Beta Estates" }] } },
      "POST /api/auth/session": () => { signedIn = true; return { body: { signed_in: true, organization_id: "o1" } }; },
    });
    renderAt("/choose-organization?return_to=%2Fusers");
    await userEvent.click(await screen.findByRole("button", { name: "Alpha Water" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/api/auth/session")).toBe(true));
    expect(calls.find((c) => c.path === "/api/auth/session")!.body).toEqual({ organization_id: "o1" });
  });
});

describe("signed in", () => {
  const users = [
    { id: "u1", display_name: "Amy Admin", email: "amy@example.test", status: "active", member_since: "2026-12-01T00:00:00Z", roles: ["admin"] },
    { id: "u2", display_name: "Ben", email: "ben@example.test", status: "invited", member_since: "2026-12-18T00:00:00Z", roles: [] },
  ];
  const roles = [{ code: "admin", name: "Administrator", platform: true, permissions: ["user.manage"] },
                 { code: "decoder_author", name: "Decoder author", platform: true, permissions: ["decoder.author"] }];
  const providers = [{ id: "p1", provider_key: "entra:1111", protocol: "entra", issuer: "https://login.microsoftonline.com/1111/v2.0",
                       display_name: "Microsoft 365", status: "active", created_at: "2026-12-19T00:00:00Z" }];

  it("groups the menu by responsibility, lists only what is built and counts active exceptions", async () => {
    fakeApi({ "GET /api/me": { body: ME }, "GET /api/exceptions/summary": { body: { active: 7 } } });
    renderAt("/");
    const menu = await screen.findByRole("navigation", { name: "Main" });
    expect(within(menu).getByRole("link", { name: "Dashboard" })).toHaveAttribute("aria-current", "page");
    const business = within(menu).getByRole("group", { name: "Business operations" });
    expect(within(business).getByRole("link", { name: "Customers & Accounts" })).toHaveAttribute("href", "/clients");
    expect(within(business).getByRole("link", { name: "Inventory & Supplies" })).toHaveAttribute("href", "/stock/meters");
    expect(within(business).getByRole("link", { name: "Metering Operations" })).toHaveAttribute("href", "/meters");
    expect(await within(menu).findByRole("link", { name: "Exceptions & Investigations (7 active)" })).toHaveAttribute("href", "/exceptions");
    expect(within(menu).getByRole("link", { name: "User & Access Management" })).toHaveAttribute("href", "/users");
    expect(within(menu).queryByText(/Reconciliation/)).toBeNull();
    // No technical permission: the section is left out of the menu, not refused.
    expect(within(menu).queryByRole("link", { name: "Technical Management" })).toBeNull();
  });

  it("shows technical management to those who work on it, with its screens as tabs", async () => {
    fakeApi({ "GET /api/me": { body: { ...ME, permissions: ["decoder.author"] } }, "GET /api/decoders": { body: { definitions: [] } } });
    renderAt("/decoders");
    const menu = await screen.findByRole("navigation", { name: "Main" });
    expect(within(menu).getByRole("link", { name: "Technical Management" })).toHaveAttribute("aria-current", "page");
    expect(within(menu).queryByRole("group", { name: "System" })).toBeNull();
    const tabs = screen.getByRole("navigation", { name: "Technical Management" });
    expect(within(tabs).getByRole("link", { name: "Decoders" })).toHaveClass("active");
    expect(within(tabs).getByRole("link", { name: "Integrations" })).toHaveAttribute("href", "/integrations");
  });

  it("collapses the menu to icons that keep their names, and remembers it", async () => {
    fakeApi({ "GET /api/me": { body: ME } });
    renderAt("/");
    await userEvent.click(await screen.findByRole("button", { name: "Collapse menu" }));
    expect(screen.getByRole("button", { name: "Expand menu" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Metering Operations" })).toHaveAttribute("title", "Metering Operations");
    expect(localStorage.getItem("mdms.nav.collapsed")).toBe("yes");
    localStorage.clear();
  });

  it("keeps organization and sign-out in one account menu", async () => {
    const calls = fakeApi({ "GET /api/me": { body: ME }, "POST /api/auth/logout": { body: {} },
      "GET /api/auth/config": { body: { oidc: true, provider: "entra", multi_tenant: true, dev_login: false } } });
    renderAt("/");
    await userEvent.click(await screen.findByRole("button", { name: "Your account" }));
    expect(screen.getByText("Signed in as Amy Admin · Alpha Water")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Switch organization" })).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Your account" }));
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/auth/logout")).toBe(true));
  });

  it("opens a record from anywhere on its row", async () => {
    fakeApi({ "GET /api/me": { body: ME }, "GET /api/client-categories": { body: { categories: [] } },
      "GET /api/clients": { body: { clients: [{ id: "c1", name: "Hill School", customer_type: "school", reference: null, status: "active",
        category_id: null, category: null, sites: 1, meters_installed: 3, meters_online: 3, meters_delayed: 0, meters_offline: 0,
        meters_unknown: 0, meters_with_alarms: 0 }] } } });
    renderAt("/clients");
    await userEvent.click(await screen.findByRole("cell", { name: "3" }));
    expect(await screen.findByRole("region", { name: "Selected record" })).toBeInTheDocument();
  });

  it("hides system screens from people who don't administer them", async () => {
    fakeApi({ "GET /api/me": { body: { ...ME, permissions: [] } } });
    renderAt("/");
    expect(await screen.findByText(/no permissions in this organization/)).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "System" })).toBeNull();
  });

  it("lists users and invites one with roles", async () => {
    const calls = fakeApi({
      "GET /api/me": { body: ME },
      "GET /api/users": { body: { users } },
      "GET /api/roles": { body: { roles } },
      "GET /api/organization/identity-providers": { body: { identity_providers: providers } },
      "POST /api/users": { status: 201, body: { id: "u3", status: "invited" } },
    });
    renderAt("/users");
    expect(await screen.findByText("ben@example.test")).toBeInTheDocument();
    expect(screen.getByText("Invited")).toBeInTheDocument();
    const form = screen.getByRole("form", { name: "Invite a user" });
    await userEvent.type(form.querySelector("input[type=email]")!, "cara@example.test");
    await userEvent.type(screen.getByLabelText("Display name"), "Cara");
    await userEvent.click(screen.getAllByLabelText("Decoder author").at(-1)!);
    await userEvent.click(screen.getByRole("button", { name: "Send invitation" }));
    expect(await screen.findByText("cara@example.test has been invited.")).toBeInTheDocument();
    const post = calls.find((c) => c.method === "POST" && c.path === "/api/users")!;
    expect(post.body).toEqual({ email: "cara@example.test", display_name: "Cara", roles: ["decoder_author"] });
    expect(post.headers.get("X-CSRF-Token")).toBe("tok123");
  });

  it("shows a database refusal in plain words", async () => {
    fakeApi({
      "GET /api/me": { body: ME },
      "GET /api/users": { body: { users } },
      "GET /api/roles": { body: { roles } },
      "GET /api/organization/identity-providers": { body: { identity_providers: providers } },
      "GET /api/role-perspectives": { body: { roles: [], perspectives: [] } },
      "PUT /api/users/u1/roles": { status: 422, body: { error: "cannot_remove_own_user_manage" } },
    });
    renderAt("/users");
    await userEvent.click((await screen.findAllByRole("button", { name: "Edit roles" }))[0]);
    await userEvent.click(screen.getAllByLabelText("Administrator")[0]);
    await userEvent.click(screen.getByRole("button", { name: "Save roles" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("cannot remove your own user administration permission");
  });

  it("connects a Microsoft 365 tenant", async () => {
    const calls = fakeApi({
      "GET /api/me": { body: ME },
      "GET /api/organization/identity-providers": { body: { identity_providers: providers } },
      "POST /api/organization/identity-providers": { status: 201, body: { id: "p2", status: "active" } },
    });
    renderAt("/settings/sign-in");
    await userEvent.type(await screen.findByLabelText("Directory (tenant) ID"), "22222222-bbbb-4bbb-8bbb-222222222222");
    await userEvent.click(screen.getByRole("button", { name: "Connect tenant" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual(
      { protocol: "entra", tenant_id: "22222222-bbbb-4bbb-8bbb-222222222222", display_name: "Microsoft 365" });
  });
});
