import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, call } from "../api/client";
import type { IdentityProvider } from "../api/types";
import { Button, ErrorNotice, Field, Loading, Page } from "../components/ui";
import { t, type MessageKey } from "../i18n";

export function IdentityProviders() {
  const [rows, setRows] = useState<IdentityProvider[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [tenant, setTenant] = useState("");
  const [name, setName] = useState("Microsoft 365");

  const load = useCallback(() => {
    call<{ identity_providers: IdentityProvider[] }>(api.GET("/api/organization/identity-providers"))
      .then((r) => setRows(r.identity_providers), setError);
  }, []);
  useEffect(load, [load]);

  async function add(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await call(api.POST("/api/organization/identity-providers", { body: { protocol: "entra", tenant_id: tenant, display_name: name } }));
      setTenant("");
      load();
    } catch (err) {
      setError(err);
    }
  }

  async function disable(p: IdentityProvider) {
    const reason = window.prompt(t("idp.disable.reason"));
    if (!reason) return;
    setError(null);
    try {
      await call(api.POST("/api/organization/identity-providers/{provider_id}/disable", { params: { path: { provider_id: p.id } }, body: { reason } }));
      load();
    } catch (err) {
      setError(err);
    }
  }

  return (
    <Page title={t("idp.title")}>
      <p className="muted">{t("idp.intro")}</p>
      <ErrorNotice error={error} />
      {!rows ? (!error && <Loading />) : (
        <table className="data">
          <thead><tr><th>{t("idp.name")}</th><th>{t("idp.key")}</th><th>{t("idp.issuer")}</th><th>{t("idp.status")}</th><th /></tr></thead>
          <tbody>
            {rows.map((p) => (
              <tr key={p.id}>
                <td>{p.display_name}</td>
                <td className="mono">{p.provider_key}</td>
                <td className="mono">{p.issuer}</td>
                <td>{t(`idp.status.${p.status}` as MessageKey)}</td>
                <td>{p.status === "active" && <Button variant="danger" onClick={() => disable(p)}>{t("idp.disable")}</Button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <form onSubmit={add} className="card" style={{ marginTop: "var(--space-6)", maxWidth: "32rem" }} aria-label={t("idp.add.title")}>
        <h2 style={{ marginTop: 0 }}>{t("idp.add.title")}</h2>
        <Field label={t("idp.add.tenant")} hint={t("idp.add.tenantHint")} required value={tenant} onChange={(e) => setTenant(e.target.value)} />
        <Field label={t("idp.add.name")} required value={name} onChange={(e) => setName(e.target.value)} />
        <Button type="submit" variant="primary">{t("idp.add.submit")}</Button>
      </form>
    </Page>
  );
}
