import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, call } from "../api/client";
import type { MeterModel, MeterRow, Namespace, RegisterOutcome } from "../api/types";
import { useSession } from "../auth/session";
import { Button, ErrorNotice, Field, Loading, Notice, Page, Select } from "../components/ui";
import { formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";

export function Meters() {
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const [q, setQ] = useState("");
  const [meters, setMeters] = useState<MeterRow[] | null>(null);
  const [error, setError] = useState<unknown>(null);

  const load = useCallback((query: string) => {
    call<{ meters: MeterRow[] }>(api.GET("/api/meters", { params: { query: { q: query || undefined } } }))
      .then((r) => setMeters(r.meters), setError);
  }, []);
  useEffect(() => load(""), [load]);

  return (
    <Page title={t("meters.title")}>
      <form className="row" onSubmit={(e) => { e.preventDefault(); load(q); }} role="search">
        <input aria-label={t("meters.search")} placeholder={t("meters.search")} value={q} onChange={(e) => setQ(e.target.value)}
          className="search" />
        <Button type="submit">{t("common.search")}</Button>
      </form>
      <ErrorNotice error={error} />
      {!meters ? (!error && <Loading />) : meters.length === 0 ? <p className="muted">{t("meters.none")}</p> : (
        <table className="data">
          <thead><tr><th>{t("meters.number")}</th><th>{t("meters.serial")}</th><th>{t("meters.model")}</th>
            <th>{t("meters.identities")}</th><th>{t("meters.lastUplink")}</th><th>{t("meters.signal")}</th></tr></thead>
          <tbody>
            {meters.map((m) => (
              <tr key={m.id}>
                <td><Link to={`/meters/${m.id}`}>{m.meter_number}</Link></td>
                <td className="mono">{m.serial}</td>
                <td>{m.manufacturer} {m.model}</td>
                <td>{m.identities.map((i) => <span key={i.namespace + i.value} className="tag mono" title={i.namespace}>{i.value}</span>)}</td>
                <td>{formatInstant(m.last_uplink_at, tz)}{m.last_uplink_basis && <span className="muted"> ({t(`meters.basis.${m.last_uplink_basis}` as MessageKey)})</span>}</td>
                <td>{m.rssi !== null ? `${m.rssi} dBm / ${m.snr} dB` : t("common.none")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {can("meter.register") && <RegisterMeter onDone={() => load(q)} />}
    </Page>
  );
}

function RegisterMeter({ onDone }: { onDone: () => void }) {
  const [models, setModels] = useState<MeterModel[]>([]);
  const [namespaces, setNamespaces] = useState<Namespace[]>([]);
  const [form, setForm] = useState({ model_id: "", serial: "", meter_number: "", custody_from: "", ident: "" });
  const [result, setResult] = useState<(RegisterOutcome & { number: string }) | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    Promise.all([call<{ meter_models: MeterModel[] }>(api.GET("/api/catalog/meter-models")),
                 call<{ identity_namespaces: Namespace[] }>(api.GET("/api/catalog/identity-namespaces"))])
      .then(([m, n]) => { setModels(m.meter_models); setNamespaces(n.identity_namespaces); }, setError);
  }, []);

  const model = models.find((m) => m.id === form.model_id);
  // A LoRaWAN radio is identified by its DevEUI; other technologies choose their namespace later (A4+).
  const ns = model?.technology === "lorawan" ? namespaces.find((n) => n.identity_type === "dev_eui") : undefined;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setResult(null);
    try {
      const r = await call<RegisterOutcome>(api.POST("/api/meters", { body: {
        model_id: form.model_id, serial: form.serial, meter_number: form.meter_number,
        custody_from: form.custody_from ? new Date(form.custody_from).toISOString() : undefined,
        identities: ns && form.ident ? [{ namespace: ns.code, value: form.ident }] : [],
      } }));
      setResult({ ...r, number: form.meter_number });
      if (r.outcome === "registered") { setForm({ ...form, serial: "", meter_number: "", ident: "" }); onDone(); }
    } catch (err) {
      setError(err);
    }
  }

  return (
    <form onSubmit={submit} className="card form-card" aria-label={t("meters.register.title")}>
      <h2>{t("meters.register.title")}</h2>
      <p className="muted">{t("meters.register.hint")}</p>
      <ErrorNotice error={error} />
      {result && (result.outcome === "registered"
        ? <Notice kind="success">{t("meters.outcome.registered", { number: result.number })}</Notice>
        : <Notice kind="warning">{result.outcome === "duplicate_own" ? t("meters.outcome.duplicate_own") : result.message}</Notice>)}
      <Select label={t("meters.register.model")} required value={form.model_id} onChange={(e) => setForm({ ...form, model_id: e.target.value })}
        options={[{ value: "", label: "—" }, ...models.map((m) => ({ value: m.id, label: `${m.manufacturer} ${m.model_code}` }))]} />
      <Field label={t("meters.register.serial")} required value={form.serial} onChange={(e) => setForm({ ...form, serial: e.target.value })}
        hint={model?.serial_format_pattern ?? undefined} />
      <Field label={t("meters.register.number")} required value={form.meter_number} onChange={(e) => setForm({ ...form, meter_number: e.target.value })} />
      <Field label={t("meters.register.from")} type="datetime-local" value={form.custody_from} onChange={(e) => setForm({ ...form, custody_from: e.target.value })} />
      {ns && <Field label={t("meters.register.identity", { namespace: ns.code })} className="mono" value={form.ident}
        onChange={(e) => setForm({ ...form, ident: e.target.value })} />}
      <Button type="submit" variant="primary">{t("meters.register.submit")}</Button>
    </form>
  );
}
