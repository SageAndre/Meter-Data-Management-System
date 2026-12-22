import { render, screen, waitFor } from "@testing-library/react";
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

  it("shows the shell with only the screens that exist and the user's organization", async () => {
    fakeApi({ "GET /api/me": { body: ME } });
    renderAt("/");
    expect(await screen.findByText("Signed in as Amy Admin · Alpha Water")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Users" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sign-in settings" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Meters" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Decoders" })).toHaveAttribute("href", "/decoders");
    expect(screen.queryByRole("link", { name: "Reconciliation" })).toBeNull();   // listed, not linked yet
  });

  it("hides sign-in settings without organization.manage", async () => {
    fakeApi({ "GET /api/me": { body: { ...ME, permissions: [] } } });
    renderAt("/");
    expect(await screen.findByText(/no permissions in this organization/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Sign-in settings" })).toBeNull();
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
