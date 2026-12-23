import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, Route, Routes, useMatch, useNavigate, useParams } from "react-router-dom";
import { ApiError, api, call } from "../api/client";
import type { Integration, MeterDetail, MeterRow, Registration } from "../api/types";
import { useSession } from "../auth/session";
import { Button, ErrorNotice, Field, Loading, Select } from "../components/ui";
import { CloseDetail, SortHeader, sortRows, useKeepQuery, useSort } from "../components/workspace";
import { formatDate, formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";

const TYPES = ["chirpstack_v4", "chirpstack_v3", "mqtt_generic", "http_webhook", "file_import", "manual"];

type Ctx = { rows: Integration[] | null; reload: () => void };

export function Integrations() {
  const [rows, setRows] = useState<Integration[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const load = useCallback(() => {
    call<{ integrations: Integration[] }>(api.GET("/api/integrations")).then((r) => setRows(r.integrations), setError);
  }, []);
  useEffect(load, [load]);
  const ctx: Ctx = { rows, reload: load };
  return (
    <div className={`split${useMatch("/integrations/*")?.params["*"] ? " has-detail" : ""}`}>
      <div className="pane"><IntegrationList rows={rows} error={error} /></div>
      <Routes>
        <Route path="new" element={<div className="pane" role="region" aria-label={t("workspace.detail")}><AddIntegration onDone={load} /></div>} />
        <Route path=":id" element={<div className="pane" role="region" aria-label={t("workspace.detail")}><IntegrationDetail ctx={ctx} /></div>} />
      </Routes>
    </div>
  );
}

function IntegrationList({ rows, error }: { rows: Integration[] | null; error: unknown }) {
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const keep = useKeepQuery();
  const [sort, onSort] = useSort("name");
  const selected = useMatch("/integrations/:id")?.params.id;
  const sorted = rows && sortRows(rows, sort, (i, k) => ({
    name: i.name, type: i.integration_type, status: i.status, devices: i.open_registrations, last: i.last_delivery_at,
  } as Record<string, string | number | null>)[k]);
  return (
    <>
      <div className="pane-head">
        <h1>{t("integrations.title")}</h1>
        <span className="row">
          {can("import.run") && <Link className="btn" to="/integrations/imports">{t("imports.title")}</Link>}
          {can("integration.manage") && <Link className="btn btn-primary" to={keep("/integrations/new")}>{t("integrations.add.title")}</Link>}
        </span>
      </div>
      <p className="muted wide-only">{t("integrations.intro")}</p>
      <ErrorNotice error={error} />
      {!sorted ? (!error && <Loading />) : (
        <table className="data">
          <thead><tr>
            <SortHeader label={t("integrations.name")} k="name" sort={sort} onSort={onSort} />
            <SortHeader label={t("integrations.type")} k="type" sort={sort} onSort={onSort} className="wide-only" />
            <SortHeader label={t("integrations.status")} k="status" sort={sort} onSort={onSort} />
            <SortHeader label={t("integrations.devices")} k="devices" sort={sort} onSort={onSort} />
            <SortHeader label={t("integrations.lastDelivery")} k="last" sort={sort} onSort={onSort} className="wide-only" />
          </tr></thead>
          <tbody>{sorted.map((i) => (
            <tr key={i.id} className={i.id === selected ? "selected" : undefined} aria-selected={i.id === selected}>
              <td><Link to={keep(`/integrations/${i.id}`)}>{i.name}</Link></td>
              <td className="mono wide-only">{i.integration_type}</td>
              <td>{t(`integrations.status.${i.status}` as MessageKey)}</td>
              <td>{i.open_registrations}</td>
              <td className="wide-only">{formatInstant(i.last_delivery_at, tz)}</td>
            </tr>))}</tbody>
        </table>
      )}
    </>
  );
}

function AddIntegration({ onDone }: { onDone: () => void }) {
  const navigate = useNavigate();
  const keep = useKeepQuery();
  const [error, setError] = useState<unknown>(null);
  const [form, setForm] = useState({ name: "", integration_type: "chirpstack_v4", config: "{}", delay: "120" });

  async function add(e: FormEvent) {
    e.preventDefault();
    setError(null);
    let config: Record<string, unknown>;
    try { config = JSON.parse(form.config || "{}"); } catch { setError(new Error("config")); return; }
    try {
      const r = await call<{ id: string }>(api.POST("/api/integrations", { body: { name: form.name, integration_type: form.integration_type, config,
        max_delivery_delay_seconds: Math.round(Number(form.delay) * 60) } }));
      onDone();
      navigate(keep(`/integrations/${r.id}`));
    } catch (err) { setError(err); }
  }

  return (
    <form onSubmit={add} aria-label={t("integrations.add.title")}>
      <div className="pane-head"><h2>{t("integrations.add.title")}</h2><CloseDetail to="/integrations" /></div>
      <ErrorNotice error={error} />
      <Field label={t("integrations.name")} required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
      <Select label={t("integrations.type")} value={form.integration_type} onChange={(e) => setForm({ ...form, integration_type: e.target.value })}
        options={TYPES.map((x) => ({ value: x, label: x }))} />
      <Field label={t("integrations.add.config")} className="mono" value={form.config} onChange={(e) => setForm({ ...form, config: e.target.value })} />
      <Field label={t("integrations.add.delay")} type="number" min={0} max={10080} value={form.delay} onChange={(e) => setForm({ ...form, delay: e.target.value })} />
      <Button type="submit" variant="primary">{t("integrations.add.submit")}</Button>
    </form>
  );
}

function IntegrationDetail({ ctx }: { ctx: Ctx }) {
  const { id } = useParams();
  const { can } = useSession();
  if (!ctx.rows) return <Loading />;
  const integration = ctx.rows.find((r) => r.id === id);
  if (!integration) return <><div className="pane-head"><span /><CloseDetail to="/integrations" /></div><ErrorNotice error={new ApiError(404, "not_found")} /></>;
  return <Registrations key={integration.id} integration={integration} manage={can("integration.manage")}
    importHistory={can("import.run") && integration.status === "active"} onChange={ctx.reload} />;
}

function Registrations({ integration, manage, importHistory, onChange }:
  { integration: Integration; manage: boolean; importHistory: boolean; onChange: () => void }) {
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
    <section aria-label={t("integrations.registrations")}>
      <div className="pane-head"><h1>{integration.name}</h1><CloseDetail to="/integrations" /></div>
      <p className="muted"><span className="mono">{integration.integration_type}</span> · {t(`integrations.status.${integration.status}` as MessageKey)}</p>
      {importHistory && <p><Link to={`/integrations/imports/new?integration=${integration.id}`}>{t("imports.fromIntegration")}</Link></p>}
      <h2>{t("integrations.registrations")}</h2>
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
