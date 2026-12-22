import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, call } from "../api/client";
import type { IdentityProvider, Perspective, Role, RolePerspective, UserRow } from "../api/types";
import { useSession } from "../auth/session";
import { Button, ErrorNotice, Field, Loading, Notice, Page, Select } from "../components/ui";
import { t, type MessageKey } from "../i18n";

export function Users() {
  const { me, can } = useSession();
  const manage = can("user.manage");
  const [users, setUsers] = useState<UserRow[] | null>(null);
  const [roles, setRoles] = useState<Role[]>([]);
  const [providers, setProviders] = useState<IdentityProvider[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draftRoles, setDraftRoles] = useState<string[]>([]);
  const [invite, setInvite] = useState({ email: "", display_name: "", roles: [] as string[], identity_provider: "" });

  const load = useCallback(async () => {
    try {
      const [u, r, p] = await Promise.all([
        call<{ users: UserRow[] }>(api.GET("/api/users")),
        call<{ roles: Role[] }>(api.GET("/api/roles")),
        call<{ identity_providers: IdentityProvider[] }>(api.GET("/api/organization/identity-providers")),
      ]);
      setUsers(u.users);
      setRoles(r.roles);
      setProviders(p.identity_providers.filter((x) => x.status === "active"));
    } catch (e) {
      setError(e);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  async function run(action: () => Promise<unknown>, message: string) {
    setError(null);
    setDone(null);
    try {
      await action();
      setDone(message);
      await load();
      return true;
    } catch (e) {
      setError(e);
      return false;
    }
  }

  async function sendInvite(e: FormEvent) {
    e.preventDefault();
    const body = { email: invite.email, display_name: invite.display_name, roles: invite.roles,
      identity_provider: invite.identity_provider || undefined };
    if (await run(() => call(api.POST("/api/users", { body })), t("users.invite.done", { email: invite.email })))
      setInvite({ email: "", display_name: "", roles: [], identity_provider: "" });
  }

  async function saveRoles(id: string) {
    if (await run(() => call(api.PUT("/api/users/{user_id}/roles", { params: { path: { user_id: id } }, body: { roles: draftRoles } })),
      t("common.save"))) setEditing(null);
  }

  async function remove(u: UserRow) {
    const reason = window.prompt(t("users.remove.reason"));
    if (!reason) return;
    await run(() => call(api.POST("/api/users/{user_id}/end-membership", { params: { path: { user_id: u.id } }, body: { reason } })),
      t("users.remove.done", { name: u.display_name }));
  }

  const toggle = (list: string[], code: string) => (list.includes(code) ? list.filter((c) => c !== code) : [...list, code]);

  return (
    <Page title={t("users.title")}>
      <ErrorNotice error={error} />
      {done && <Notice kind="success">{done}</Notice>}
      {!manage && <Notice>{t("users.noManage")}</Notice>}
      {!users ? (!error && <Loading />) : (
        <table className="data">
          <thead>
            <tr><th>{t("users.name")}</th><th>{t("users.email")}</th><th>{t("users.status")}</th><th>{t("users.roles")}</th><th>{t("users.since")}</th>{manage && <th />}</tr>
          </thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id}>
                <td>{u.display_name}</td>
                <td>{u.email}</td>
                <td>{t(`users.status.${u.status}` as MessageKey)}</td>
                <td>
                  {editing === u.id ? (
                    <fieldset aria-label={t("users.editRoles")}>
                      {roles.map((r) => (
                        <label key={r.code} className="row">
                          <input type="checkbox" checked={draftRoles.includes(r.code)} onChange={() => setDraftRoles(toggle(draftRoles, r.code))} />
                          {r.name}
                        </label>
                      ))}
                      <span className="row">
                        <Button variant="primary" onClick={() => saveRoles(u.id)}>{t("users.saveRoles")}</Button>
                        <Button onClick={() => setEditing(null)}>{t("common.cancel")}</Button>
                      </span>
                    </fieldset>
                  ) : u.roles.map((r) => <span key={r} className="tag">{r}</span>)}
                </td>
                <td>{new Date(u.member_since).toLocaleDateString(undefined, { timeZone: me?.organization.time_zone })}</td>
                {manage && (
                  <td>
                    {editing !== u.id && (
                      <span className="row">
                        <Button onClick={() => { setEditing(u.id); setDraftRoles(u.roles); }}>{t("users.editRoles")}</Button>
                        {u.id !== me?.user.id && <Button variant="danger" onClick={() => remove(u)}>{t("users.remove")}</Button>}
                      </span>
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <RolePerspectives manage={manage} />

      {manage && (
        <form onSubmit={sendInvite} className="card" style={{ marginTop: "var(--space-6)", maxWidth: "32rem" }} aria-label={t("users.invite.title")}>
          <h2 style={{ marginTop: 0 }}>{t("users.invite.title")}</h2>
          <p className="muted">{t("users.invite.hint")}</p>
          <Field label={t("users.invite.email")} type="email" required value={invite.email} onChange={(e) => setInvite({ ...invite, email: e.target.value })} />
          <Field label={t("users.invite.name")} required value={invite.display_name} onChange={(e) => setInvite({ ...invite, display_name: e.target.value })} />
          {providers.length > 1 && (
            <Select label={t("users.invite.provider")} required value={invite.identity_provider}
              onChange={(e) => setInvite({ ...invite, identity_provider: e.target.value })}
              options={[{ value: "", label: "—" }, ...providers.map((p) => ({ value: p.provider_key, label: p.display_name }))]} />
          )}
          <fieldset className="field">
            <legend>{t("users.roles")}</legend>
            {roles.map((r) => (
              <label key={r.code} className="row">
                <input type="checkbox" checked={invite.roles.includes(r.code)} onChange={() => setInvite({ ...invite, roles: toggle(invite.roles, r.code) })} />
                {r.name}
              </label>
            ))}
          </fieldset>
          <Button type="submit" variant="primary">{t("users.invite.submit")}</Button>
        </form>
      )}
    </Page>
  );
}

/** W6: the default starting point per role in this organization. Not a permission. */
function RolePerspectives({ manage }: { manage: boolean }) {
  const [rows, setRows] = useState<RolePerspective[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      setRows((await call<{ roles: RolePerspective[] }>(api.GET("/api/role-perspectives"))).roles);
    } catch (e) {
      setError(e);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  async function change(r: RolePerspective, value: string) {
    setError(null);
    setDone(null);
    try {
      await call(api.PUT("/api/role-perspectives/{role_code}", { params: { path: { role_code: r.code } },
        body: { perspective: (value || null) as Perspective | null } }));
      setDone(t("perspectives.saved", { role: r.name }));
      await load();
    } catch (e) {
      setError(e);
    }
  }

  const options = [{ value: "", label: t("perspectives.none") },
    ...(["operations", "technical", "management"] as const).map((p) => ({ value: p, label: t(`home.perspective.${p}` as MessageKey) }))];
  return (
    <section aria-label={t("perspectives.title")} style={{ marginTop: "var(--space-6)" }}>
      <h2>{t("perspectives.title")}</h2>
      <p className="muted" style={{ maxWidth: "48rem" }}>{t("perspectives.hint")}</p>
      <ErrorNotice error={error} />
      {done && <Notice kind="success">{done}</Notice>}
      {!rows ? (!error && <Loading />) : (
        <table className="data" style={{ maxWidth: "40rem" }}>
          <thead><tr><th>{t("perspectives.role")}</th><th>{t("home.perspective")}</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.code}>
                <td>{r.name}</td>
                <td>{manage ? (
                  <select aria-label={`${t("home.perspective")}: ${r.name}`} value={r.perspective ?? ""}
                    onChange={(e) => change(r, e.target.value)}>
                    {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                  </select>
                ) : (r.perspective ? t(`home.perspective.${r.perspective}` as MessageKey) : t("perspectives.none"))}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
