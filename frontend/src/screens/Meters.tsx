import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useLocation, useMatch, useNavigate, useSearchParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { CommState, MeterModel, MeterRow, Namespace, RegisterOutcome } from "../api/types";
import { useSession } from "../auth/session";
import { STATES, StateTag, profileRule } from "../components/CommState";
import { Button, ErrorNotice, Field, Loading, Notice, Select } from "../components/ui";
import { CloseDetail, SortHeader, SplitView, sortRows, useKeepQuery, useSort } from "../components/workspace";
import { formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";

export function Meters() {
  return <SplitView list={<MeterList />} />;
}

function MeterList() {
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const [params, setParams] = useSearchParams();
  const query = params.get("q") ?? "";
  const state = (params.get("state") ?? "") as CommState | "";
  const [q, setQ] = useState(query);
  const [meters, setMeters] = useState<MeterRow[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [sort, onSort] = useSort("number");
  const keep = useKeepQuery();
  const selected = useMatch("/meters/:id")?.params.id;
  const location = useLocation();

  const load = useCallback(() => {
    call<{ meters: MeterRow[] }>(api.GET("/api/meters", { params: { query: { q: query || undefined, state: state || undefined } } }))
      .then((r) => setMeters(r.meters), setError);
  }, [query, state]);
  // Reload when the query changes, and after a registration (the form passes { registered } in its navigation state).
  useEffect(load, [load, location.state]);

  const rows = meters && sortRows(meters, sort, (m, k) => ({
    number: m.meter_number, serial: m.serial, model: `${m.manufacturer} ${m.model}`,
    last_uplink: m.last_uplink_at, rssi: m.rssi, state: STATES.indexOf(m.communication_state),
  } as Record<string, string | number | null>)[k]);

  function setState(next: string) {
    const p = new URLSearchParams(params);
    if (next) p.set("state", next); else p.delete("state");
    setParams(p);
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    const next = new URLSearchParams(params);
    if (q.trim()) next.set("q", q.trim()); else next.delete("q");
    setParams(next);
  }

  return (
    <>
      <div className="pane-head">
        <h1>{t("meters.title")}</h1>
        {can("meter.register") && <Link className="btn btn-primary" to={keep("/meters/new")}>{t("meters.register.title")}</Link>}
      </div>
      <div className="segmented" role="tablist" aria-label={t("state.filter")}>
        <button type="button" role="tab" aria-selected={!state} className={!state ? "on" : ""} onClick={() => setState("")}>{t("state.all")}</button>
        {STATES.map((s) => (
          <button key={s} type="button" role="tab" aria-selected={state === s} className={state === s ? "on" : ""}
            onClick={() => setState(s)}>{t(`state.${s}` as MessageKey)}</button>
        ))}
      </div>
      <form className="row" onSubmit={submit} role="search">
        <input aria-label={t("meters.search")} placeholder={t("meters.search")} value={q} onChange={(e) => setQ(e.target.value)}
          className="search" />
        <Button type="submit">{t("common.search")}</Button>
      </form>
      <ErrorNotice error={error} />
      {!rows ? (!error && <Loading />) : rows.length === 0 ? <p className="muted">{t("meters.none")}</p> : (
        <table className="data">
          <thead><tr>
            <SortHeader label={t("meters.number")} k="number" sort={sort} onSort={onSort} />
            <SortHeader label={t("meters.serial")} k="serial" sort={sort} onSort={onSort} className="wide-only" />
            <SortHeader label={t("meters.model")} k="model" sort={sort} onSort={onSort} className="wide-only" />
            <th>{t("meters.identities")}</th>
            <SortHeader label={t("profile.status")} k="state" sort={sort} onSort={onSort} />
            <SortHeader label={t("meters.lastUplink")} k="last_uplink" sort={sort} onSort={onSort} />
            <SortHeader label={t("meters.signal")} k="rssi" sort={sort} onSort={onSort} className="wide-only" />
          </tr></thead>
          <tbody>
            {rows.map((m) => (
              <tr key={m.id} className={m.id === selected ? "selected" : undefined} aria-selected={m.id === selected}>
                <td className="nowrap"><Link to={keep(`/meters/${m.id}`)}>{m.meter_number}</Link></td>
                <td className="mono wide-only">{m.serial}</td>
                <td className="wide-only">{m.manufacturer} {m.model}</td>
                <td>{m.identities.map((i) => <span key={i.namespace + i.value} className="tag mono" title={i.namespace}>{i.value}</span>)}</td>
                <td className="nowrap" title={m.expected_seconds && m.offline_after_seconds ? `${m.reporting_profile_name}: ${profileRule({ expected_seconds: m.expected_seconds, offline_after_seconds: m.offline_after_seconds })}` : t("state.noProfile")}>
                  <StateTag state={m.communication_state} /></td>
                <td><span className="nowrap-inline">{formatInstant(m.last_uplink_at, tz)}</span>{m.last_uplink_basis && <span className="muted"> ({t(`meters.basis.${m.last_uplink_basis}` as MessageKey)})</span>}</td>
                <td className="wide-only">{m.rssi !== null ? `${m.rssi} dBm / ${m.snr} dB` : t("common.none")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

export function RegisterMeter() {
  const navigate = useNavigate();
  const keep = useKeepQuery();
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
      if (r.outcome === "registered") {
        setForm({ ...form, serial: "", meter_number: "", ident: "" });
        navigate(keep("/meters/new"), { replace: true, state: { registered: r.meter_id } });
      }
    } catch (err) {
      setError(err);
    }
  }

  return (
    <form onSubmit={submit} aria-label={t("meters.register.title")}>
      <div className="pane-head"><h2>{t("meters.register.title")}</h2><CloseDetail to="/meters" /></div>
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
