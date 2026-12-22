import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, call } from "../api/client";
import type { Integration, MeterDetail, MeterRow, Registration } from "../api/types";
import { useSession } from "../auth/session";
import { Button, ErrorNotice, Field, Loading, Page, Select } from "../components/ui";
import { formatDate, formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";

const TYPES = ["chirpstack_v4", "chirpstack_v3", "mqtt_generic", "http_webhook", "file_import", "manual"];

export function Integrations() {
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const manage = can("integration.manage");
  const [rows, setRows] = useState<Integration[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [form, setForm] = useState({ name: "", integration_type: "chirpstack_v4", config: "{}", delay: "120" });

  const load = useCallback(() => {
    call<{ integrations: Integration[] }>(api.GET("/api/integrations")).then((r) => setRows(r.integrations), setError);
  }, []);
  useEffect(load, [load]);

  async function add(e: FormEvent) {
    e.preventDefault();
    setError(null);
    let config: Record<string, unknown>;
    try { config = JSON.parse(form.config || "{}"); } catch { setError(new Error("config")); return; }
    try {
      await call(api.POST("/api/integrations", { body: { name: form.name, integration_type: form.integration_type, config,
        max_delivery_delay_seconds: Math.round(Number(form.delay) * 60) } }));
      setForm({ ...form, name: "" });
      load();
    } catch (err) { setError(err); }
  }

  return (
    <Page title={t("integrations.title")}>
      <p className="muted">{t("integrations.intro")}</p>
      <ErrorNotice error={error} />
      {!rows ? (!error && <Loading />) : (
        <table className="data">
          <thead><tr><th>{t("integrations.name")}</th><th>{t("integrations.type")}</th><th>{t("integrations.status")}</th>
            <th>{t("integrations.devices")}</th><th>{t("integrations.lastDelivery")}</th></tr></thead>
          <tbody>{rows.map((i) => (
            <tr key={i.id}>
              <td><button type="button" className="linklike" onClick={() => setOpen(open === i.id ? null : i.id)} aria-expanded={open === i.id}>{i.name}</button></td>
              <td className="mono">{i.integration_type}</td>
              <td>{t(`integrations.status.${i.status}` as MessageKey)}</td>
              <td>{i.open_registrations}</td>
              <td>{formatInstant(i.last_delivery_at, tz)}</td>
            </tr>))}</tbody>
        </table>
      )}
      {open && rows && <Registrations integration={rows.find((r) => r.id === open)!} manage={manage} onChange={load} />}
      {manage && (
        <form onSubmit={add} className="card form-card" aria-label={t("integrations.add.title")}>
          <h2>{t("integrations.add.title")}</h2>
          <Field label={t("integrations.name")} required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          <Select label={t("integrations.type")} value={form.integration_type} onChange={(e) => setForm({ ...form, integration_type: e.target.value })}
            options={TYPES.map((x) => ({ value: x, label: x }))} />
          <Field label={t("integrations.add.config")} className="mono" value={form.config} onChange={(e) => setForm({ ...form, config: e.target.value })} />
          <Field label={t("integrations.add.delay")} type="number" min={0} max={10080} value={form.delay} onChange={(e) => setForm({ ...form, delay: e.target.value })} />
          <Button type="submit" variant="primary">{t("integrations.add.submit")}</Button>
        </form>
      )}
    </Page>
  );
}

function Registrations({ integration, manage, onChange }: { integration: Integration; manage: boolean; onChange: () => void }) {
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const [rows, setRows] = useState<Registration[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [q, setQ] = useState("");
  const [found, setFound] = useState<MeterRow[]>([]);
  const [identities, setIdentities] = useState<{ id: string; label: string; value: string }[]>([]);
  const [identity, setIdentity] = useState("");
  const [ref, setRef] = useState("");

  const load = useCallback(() => {
    call<{ registrations: Registration[] }>(api.GET("/api/integrations/{integration_id}/registrations",
      { params: { path: { integration_id: integration.id } } })).then((r) => setRows(r.registrations), setError);
  }, [integration.id]);
  useEffect(load, [load]);

  async function search(e: FormEvent) {
    e.preventDefault();
    const r = await call<{ meters: MeterRow[] }>(api.GET("/api/meters", { params: { query: { q } } }));
    setFound(r.meters);
  }

  async function pick(meterId: string) {
    const d = await call<MeterDetail>(api.GET("/api/meters/{meter_id}", { params: { path: { meter_id: meterId } } }));
    const ids = d.devices.filter((x) => !x.valid_until).flatMap((x) => x.identities.filter((i) => !i.valid_until)
      .map((i) => ({ id: i.id, label: `${i.namespace}: ${i.value}`, value: i.value })));
    setIdentities(ids);
    setIdentity(ids[0]?.id ?? "");
    setRef(ids[0]?.value ?? "");
  }

  async function register(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await call(api.POST("/api/integrations/{integration_id}/registrations", { params: { path: { integration_id: integration.id } },
        body: { device_identity_id: identity, external_device_ref: ref } }));
      setFound([]); setIdentities([]); setQ("");
      load(); onChange();
    } catch (err) { setError(err); }
  }

  async function close(r: Registration) {
    const reason = window.prompt(t("integrations.close.reason"));
    if (!reason) return;
    try {
      await call(api.POST("/api/registrations/{registration_id}/close", { params: { path: { registration_id: r.id } }, body: { reason } }));
      load(); onChange();
    } catch (err) { setError(err); }
  }

  return (
    <section className="card" style={{ marginTop: "var(--space-6)" }} aria-label={t("integrations.registrations")}>
      <h2>{integration.name}: {t("integrations.registrations")}</h2>
      <ErrorNotice error={error} />
      {!rows ? <Loading /> : (
        <table className="data">
          <thead><tr><th>{t("integrations.ref")}</th><th>{t("integrations.identity")}</th><th>{t("integrations.meter")}</th><th>{t("integrations.since")}</th>{manage && <th />}</tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.id}>
              <td className="mono">{r.external_device_ref}</td>
              <td><span className="muted">{r.namespace}</span> <span className="mono">{r.identity_value}</span></td>
              <td>{r.meter_number ?? t("common.none")}</td>
              <td>{formatDate(r.valid_from, tz)}</td>
              {manage && <td><Button variant="danger" onClick={() => close(r)}>{t("integrations.close")}</Button></td>}
            </tr>))}</tbody>
        </table>
      )}
      {manage && integration.status !== "retired" && (
        <div className="form-card">
          <h2>{t("integrations.register.title")}</h2>
          <form className="row" onSubmit={search} role="search">
            <input aria-label={t("integrations.register.meter")} placeholder={t("integrations.register.meter")} value={q}
              onChange={(e) => setQ(e.target.value)} className="search" />
            <Button type="submit">{t("common.search")}</Button>
          </form>
          {found.length > 0 && (
            <ul>{found.map((m) => <li key={m.id}><button type="button" className="linklike" onClick={() => pick(m.id)}>{m.meter_number} · {m.serial}</button></li>)}</ul>
          )}
          {identities.length > 0 && (
            <form onSubmit={register} aria-label={t("integrations.register.title")}>
              <Select label={t("integrations.register.identity")} value={identity} onChange={(e) => {
                setIdentity(e.target.value); setRef(identities.find((i) => i.id === e.target.value)?.value ?? ""); }}
                options={identities.map((i) => ({ value: i.id, label: i.label }))} />
              <Field label={t("integrations.register.ref")} className="mono" required value={ref} onChange={(e) => setRef(e.target.value)} />
              <Button type="submit" variant="primary">{t("integrations.register.submit")}</Button>
            </form>
          )}
        </div>
      )}
    </section>
  );
}
