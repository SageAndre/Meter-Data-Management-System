// Client workspace: clients beside their detail. Monitoring follows installation, so a client's meters are
// the ones installed at its sites now; each opens the meter profile in the same pane.
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useLocation, useMatch, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { ClientCategory, ClientDetail as Detail, ClientMeter, ClientRow, CommState, UsageValue } from "../api/types";
import { useSession } from "../auth/session";
import { STATES, StateTag, TILE_TONE, profileRule } from "../components/CommState";
import { Button, ErrorNotice, Field, Loading, Select } from "../components/ui";
import { CloseDetail, SortHeader, SplitView, sortRows, useKeepQuery, useSort } from "../components/workspace";
import { formatAgo, formatDate, formatDecimal, formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";
import { MeterProfile } from "./MeterProfile";

export function Clients() {
  return <SplitView list={<ClientList />} />;
}

function useCategories() {
  const [cats, setCats] = useState<ClientCategory[]>([]);
  useEffect(() => {
    call<{ categories: ClientCategory[] }>(api.GET("/api/client-categories")).then((r) => setCats(r.categories), () => {});
  }, []);
  return cats;
}

function ClientList() {
  const { can } = useSession();
  const [params, setParams] = useSearchParams();
  const category = params.get("category") ?? "";
  const query = params.get("q") ?? "";
  const [q, setQ] = useState(query);
  const [rows, setRows] = useState<ClientRow[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [sort, onSort] = useSort("name");
  const keep = useKeepQuery();
  const cats = useCategories().filter((c) => c.active);
  const selected = useMatch("/clients/:id/*")?.params.id;
  const location = useLocation();

  const load = useCallback(() => {
    call<{ clients: ClientRow[] }>(api.GET("/api/clients", { params: { query: { category: category || undefined, q: query || undefined } } }))
      .then((r) => setRows(r.clients), setError);
  }, [category, query]);
  useEffect(load, [load, location.state]);

  function set(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value); else next.delete(key);
    setParams(next);
  }

  const sorted = rows && sortRows(rows, sort, (c, k) => ({
    name: c.name, category: c.category, meters: c.meters_installed, offline: c.meters_offline * 1000 + c.meters_delayed, alarms: c.meters_with_alarms,
  } as Record<string, string | number | null>)[k]);

  return (
    <>
      <div className="pane-head">
        <h1>{t("clients.title")}</h1>
        {can("client.manage") && <Link className="btn btn-primary" to={keep("/clients/new")}>{t("clients.add")}</Link>}
      </div>
      <div className="segmented" role="tablist" aria-label={t("clients.category")}>
        <button type="button" role="tab" aria-selected={!category} className={!category ? "on" : ""} onClick={() => set("category", "")}>{t("clients.all")}</button>
        {cats.map((c) => (
          <button key={c.id} type="button" role="tab" aria-selected={category === c.id} className={category === c.id ? "on" : ""}
            onClick={() => set("category", c.id)}>{c.name}</button>
        ))}
        <button type="button" role="tab" aria-selected={category === "none"} className={category === "none" ? "on" : ""} onClick={() => set("category", "none")}>{t("clients.uncategorized")}</button>
      </div>
      <form className="row" onSubmit={(e) => { e.preventDefault(); set("q", q.trim()); }} role="search">
        <input aria-label={t("clients.search")} placeholder={t("clients.search")} value={q} onChange={(e) => setQ(e.target.value)} className="search" />
        <Button type="submit">{t("common.search")}</Button>
      </form>
      <ErrorNotice error={error} />
      {!sorted ? (!error && <Loading />) : sorted.length === 0 ? <p className="muted">{t("clients.none")}</p> : (
        <table className="data">
          <thead><tr>
            <SortHeader label={t("clients.name")} k="name" sort={sort} onSort={onSort} />
            <SortHeader label={t("clients.category")} k="category" sort={sort} onSort={onSort} className="wide-only" />
            <SortHeader label={t("clients.meters")} k="meters" sort={sort} onSort={onSort} />
            <SortHeader label={t("clients.status")} k="offline" sort={sort} onSort={onSort} />
            <SortHeader label={t("clients.alarms")} k="alarms" sort={sort} onSort={onSort} className="wide-only" />
          </tr></thead>
          <tbody>{sorted.map((c) => (
            <tr key={c.id} className={c.id === selected ? "selected" : undefined} aria-selected={c.id === selected}>
              <td><Link to={keep(`/clients/${c.id}`)}>{c.name}</Link><div className="muted small">{c.customer_type}{c.reference && ` · ${c.reference}`}</div></td>
              <td className="wide-only">{c.category ?? <span className="muted">{t("common.none")}</span>}</td>
              <td>{c.meters_installed}</td>
              <td><StateCounts c={c} /></td>
              <td className="wide-only">{c.meters_with_alarms > 0 ? <span className="tag tag-danger">{c.meters_with_alarms}</span> : <span className="muted">0</span>}</td>
            </tr>))}</tbody>
        </table>
      )}
    </>
  );
}

function usageText(u: UsageValue): string {
  if (!u || u.value === null) return t("common.noData");
  return `${u.lower_bound ? "≥ " : ""}${formatDecimal(u.value)} ${u.unit}`;
}

function MeterRowGlance({ m, to }: { m: ClientMeter; to: string }) {
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  return (
    <tr>
      <td>
        <Link to={to}><strong>{m.meter_number}</strong></Link>
        {m.serial !== m.meter_number && <div className="muted small mono">{m.serial}</div>}
        <div className="small">{m.measurement_point_name}</div>
      </td>
      <td>
        <span title={m.communication.profile ? `${m.communication.profile.name}: ${profileRule(m.communication.profile)}` : t("state.noProfile")}>
          <StateTag state={m.communication.state} /></span>
        <div className="muted small">{m.last_uplink_at ? t("profile.lastHeard", { ago: formatAgo(m.last_uplink_at) }) : t("profile.neverHeard")}</div>
        {m.active_alarms.map((a) => <span key={a} className="tag tag-danger">{a}</span>)}
        {m.last_uplink_not_decoded && <span className="tag tag-danger">{t("clients.notDecoded")}</span>}
      </td>
      <td className="small">
        {m.rssi !== null ? <>{m.rssi} dBm · {m.snr} dB<div className="muted">{m.best_gateway}</div></> : <span className="muted">{t("common.noData")}</span>}
      </td>
      <td className="small">
        {m.last_readings.map((r) => <div key={r.register}><span className="muted">{r.register}</span> {formatDecimal(r.value)} {r.unit}</div>)}
        {m.latest_measurements.map((x) => <div key={x.type}><span className="muted">{x.type.replace(/_/g, " ")}</span> {formatDecimal(x.value)} {x.unit}</div>)}
        {m.last_readings.length + m.latest_measurements.length === 0 && <span className="muted">{t("common.noData")}</span>}
      </td>
      <td className="small">
        <div><span className="muted">{t("clients.today")}</span> {usageText(m.usage_today)}</div>
        <div><span className="muted">{t("clients.month")}</span> {usageText(m.usage_month_to_date)}</div>
        {m.last_uplink_at && <div className="muted">{formatInstant(m.last_uplink_at, tz)}</div>}
      </td>
    </tr>
  );
}

type States = Pick<ClientRow, "meters_offline" | "meters_delayed" | "meters_unknown" | "meters_online">;

function countStates(meters: ClientMeter[]): States {
  const n = (state: CommState) => meters.filter((m) => m.communication.state === state).length;
  return { meters_offline: n("offline"), meters_delayed: n("delayed"), meters_unknown: n("unknown"), meters_online: n("online") };
}

/** Non-zero counts per state, worst first, each with its word so colour is never the only signal. */
function StateCounts({ c }: { c: States }) {
  const counts: [CommState, number][] = [["offline", c.meters_offline], ["delayed", c.meters_delayed],
    ["unknown", c.meters_unknown], ["online", c.meters_online]];
  const shown = counts.filter(([, n]) => n > 0);
  if (shown.length === 0) return <span className="muted">{t("common.none")}</span>;
  return <span className="state-counts">{shown.map(([s, n]) => <span key={s} className="nowrap-inline"><StateTag state={s} /> {n}</span>)}</span>;
}

export function ClientDetail() {
  const { id } = useParams();
  const { can } = useSession();
  const keep = useKeepQuery();
  const navigate = useNavigate();
  const cats = useCategories();
  const [d, setD] = useState<Detail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let current = true;
    setD(null); setError(null);
    call<Detail>(api.GET("/api/clients/{client_id}", { params: { path: { client_id: id! } } }))
      .then((x) => current && setD(x), (e) => current && setError(e));
    return () => { current = false; };
  }, [id, version]);

  async function setCategory(value: string) {
    try {
      await call(api.PATCH("/api/clients/{client_id}", { params: { path: { client_id: id! } },
        body: value ? { category_id: value, clear_category: false } : { clear_category: true } }));
      setVersion((v) => v + 1);
      navigate(keep(`/clients/${id}`), { replace: true, state: { changed: Date.now() } });
    } catch (e) { setError(e); }
  }

  if (error) return <><div className="pane-head"><span /><CloseDetail to="/clients" /></div><ErrorNotice error={error} /></>;
  if (!d) return <Loading />;
  const c = d.client;
  const count = (state: CommState) => d.meters.filter((m) => m.communication.state === state).length;
  return (
    <article aria-label={c.name}>
      <div className="pane-head">
        <div>
          <h1>{c.name}</h1>
          <p className="muted">{c.category && <span className="tag">{c.category}</span>} {c.customer_type}{c.reference && ` · ${c.reference}`}
            {c.status !== "active" && <> · <span className="tag tag-danger">{c.status}</span></>}</p>
        </div>
        <CloseDetail to="/clients" />
      </div>
      <div className="tiles">
        <div className="tile"><div className="tile-label">{t("clients.meters")}</div><div className="tile-value">{d.meters.length}</div></div>
        {STATES.map((s) => (
          <div key={s} className={`tile tile-${TILE_TONE[s]}`}><div className="tile-label">{t(`state.${s}` as MessageKey)}</div><div className="tile-value">{count(s)}</div></div>
        ))}
        <div className="tile"><div className="tile-label">{t("clients.sites")}</div><div className="tile-value">{d.sites.length}</div></div>
      </div>

      <div className="pane-head">
        <h2>{t("clients.sites")}</h2>
        {can("client.manage") && can("meter.register") && can("installation.manage") &&
          <Link className="btn" to={keep(`/clients/${c.id}/load`)}>{t("siteList.open")}</Link>}
      </div>
      {d.sites.length === 0 ? <p className="muted">{t("clients.noSites")}</p> : <Sites d={d} />}
      {d.meters.length > 0 && <p className="muted small">{t("state.explain")}</p>}
      {can("client.manage") && <AddSite clientId={c.id} onAdded={(site) => navigate(keep(`/clients/${c.id}/sites/${site}`))} />}

      {can("client.manage") && (
        <div className="form-card">
          <Select label={t("clients.category")} value={c.category_id ?? ""} onChange={(e) => setCategory(e.target.value)}
            options={[{ value: "", label: t("clients.uncategorized") }, ...cats.map((k) => ({ value: k.id, label: k.name }))]} />
        </div>
      )}
    </article>
  );
}

/** The client's sites, each with the meters installed there. A long list starts folded, and can be searched. */
function Sites({ d }: { d: Detail }) {
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const keep = useKeepQuery();
  const [find, setFind] = useState("");
  const words = find.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const matches = (...text: string[]) => { const s = text.join(" ").toLowerCase(); return words.every((w) => s.includes(w)); };
  const shown = d.sites.map((site) => {
    const all = d.meters.filter((m) => m.site_id === site.id);
    const found = matches(site.name, site.address ?? "") ? all
      : all.filter((m) => matches(site.name, m.meter_number, m.serial, m.measurement_point_name));
    return { site, all, found };
  }).filter((x) => x.found.length > 0 || matches(x.site.name, x.site.address ?? ""));
  const few = d.sites.length <= 3;
  return (
    <>
      {!few && <input className="search" type="search" aria-label={t("clients.findSite")} placeholder={t("clients.findSite")}
        value={find} onChange={(e) => setFind(e.target.value)} />}
      {shown.length === 0 && <p className="muted">{t("clients.noSiteFound")}</p>}
      {shown.map(({ site, all, found }) => (
        <details key={`${site.id}${words.length > 0}`} className="site-block" open={few || words.length > 0}>
          <summary><strong>{site.name}</strong>
            <span className="muted">{t("clients.siteMeters", { n: all.length })}</span>
            {all.length > 0 && <StateCounts c={countStates(all)} />}</summary>
          <p className="small muted">{site.address && <>{site.address} · </>}
            {t("clients.siteSince", { at: formatDate(site.since, tz), n: site.measurement_points })}
            {" · "}<Link to={keep(`/clients/${d.client.id}/sites/${site.id}`)} aria-label={t("clients.openSiteOf", { site: site.name })}>{t("clients.openSite")}</Link></p>
          {found.length === 0 ? <p className="muted">{t("clients.noSiteMeters")}</p> : (
            <table className="data" aria-label={t("clients.metersAt", { site: site.name })}>
              <thead><tr><th>{t("clients.meter")}</th><th>{t("profile.status")}</th><th>{t("profile.signal")}</th>
                <th>{t("clients.latest")}</th><th>{t("clients.usage")}</th></tr></thead>
              <tbody>{found.map((m) => <MeterRowGlance key={m.meter_id} m={m} to={keep(`/clients/${d.client.id}/meters/${m.meter_id}`)} />)}</tbody>
            </table>
          )}
        </details>
      ))}
    </>
  );
}

function AddSite({ clientId, onAdded }: { clientId: string; onAdded: (siteId: string) => void }) {
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ name: "", address: "", since: "" });
  const [error, setError] = useState<unknown>(null);
  if (!open) return <p><Button onClick={() => setOpen(true)}>{t("clients.addSite")}</Button></p>;
  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const r = await call<{ id: string }>(api.POST("/api/clients/{client_id}/sites", { params: { path: { client_id: clientId } },
        body: { name: f.name, address: f.address || undefined, since: f.since ? new Date(f.since).toISOString() : undefined } }));
      onAdded(r.id);
    } catch (err) { setError(err); }
  }
  return (
    <form className="form-card" onSubmit={submit} aria-label={t("clients.addSite")}>
      <h3>{t("clients.addSite")}</h3>
      <ErrorNotice error={error} />
      <Field label={t("clients.siteName")} required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
      <Field label={t("clients.siteAddress")} value={f.address} onChange={(e) => setF({ ...f, address: e.target.value })} />
      <Field label={t("clients.siteFrom")} type="datetime-local" value={f.since} hint={t("layout.sinceHint")}
        onChange={(e) => setF({ ...f, since: e.target.value })} />
      <div className="row"><Button type="submit" variant="primary">{t("clients.addSite")}</Button>
        <Button onClick={() => setOpen(false)}>{t("common.cancel")}</Button></div>
    </form>
  );
}

export function ClientMeterProfile() {
  const { id } = useParams();
  return <MeterProfile clientId={id} />;
}

export function NewClient() {
  const navigate = useNavigate();
  const keep = useKeepQuery();
  const cats = useCategories().filter((c) => c.active);
  const [form, setForm] = useState({ name: "", customer_type: "", category_id: "", reference: "" });
  const [error, setError] = useState<unknown>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const r = await call<{ id: string }>(api.POST("/api/clients", { body: {
        name: form.name, customer_type: form.customer_type.trim().toLowerCase().replace(/\s+/g, "-"),
        category_id: form.category_id || undefined, reference: form.reference || undefined } }));
      navigate(keep(`/clients/${r.id}`), { state: { created: r.id } });
    } catch (err) { setError(err); }
  }

  return (
    <form onSubmit={submit} aria-label={t("clients.add")}>
      <div className="pane-head"><h2>{t("clients.add")}</h2><CloseDetail to="/clients" /></div>
      <ErrorNotice error={error} />
      <Field label={t("clients.name")} required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
      <Select label={t("clients.category")} value={form.category_id} onChange={(e) => setForm({ ...form, category_id: e.target.value })}
        options={[{ value: "", label: t("clients.uncategorized") }, ...cats.map((k) => ({ value: k.id, label: k.name }))]} />
      <Field label={t("clients.type")} required value={form.customer_type} hint={t("clients.typeHint")}
        onChange={(e) => setForm({ ...form, customer_type: e.target.value })} />
      <Field label={t("clients.reference")} value={form.reference} onChange={(e) => setForm({ ...form, reference: e.target.value })} />
      <p className="muted small">{t("clients.installLater")}</p>
      <Button type="submit" variant="primary">{t("clients.create")}</Button>
    </form>
  );
}
