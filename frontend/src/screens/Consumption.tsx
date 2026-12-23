// Readings & Consumption (R1): consumption per measurement point over a chosen period beside the one before it,
// one point opened with how its figure was worked out, and the register readings behind everything.
import { useCallback, useEffect, useState } from "react";
import { Link, useMatch, useParams, useSearchParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { ClientRow, ConsumptionList, ConsumptionValue, PointConsumption, ReadingRow } from "../api/types";
import { useSession } from "../auth/session";
import { Button, ErrorNotice, Field, Loading, Select } from "../components/ui";
import { UsageChart } from "../components/UsageChart";
import { CloseDetail, SplitView, useKeepQuery } from "../components/workspace";
import { dayKey, formatDay, formatDecimal, formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";

const FILTERS = ["first", "last", "client_id", "q"] as const;

/** Filters kept in the address. Changing one returns to the first page. */
function useFilters(keys: readonly string[]) {
  const [params, setParams] = useSearchParams();
  const value = (k: string) => params.get(k) ?? "";
  const set = (changes: Record<string, string>) => {
    const next = new URLSearchParams(params);
    if (!("page" in changes)) next.delete("page");
    for (const [k, v] of Object.entries(changes)) if (v) next.set(k, v); else next.delete(k);
    setParams(next);
  };
  return { value, set, key: [...keys, "page"].map(value).join("|") };
}
type Filters = ReturnType<typeof useFilters>;

const shift = (day: string, days: number) => new Date(Date.parse(`${day}T00:00:00Z`) + days * 86400000).toISOString().slice(0, 10);
const monthStart = (day: string) => `${day.slice(0, 7)}-01`;

/** Common periods; the first one is what an empty address shows. */
function presets(today: string, readings: boolean) {
  const lastMonthEnd = shift(monthStart(today), -1);
  return [
    ...(readings ? [{ label: t("consumption.days", { n: 7 }), first: "", last: "" }] : [{ label: t("consumption.thisMonth"), first: "", last: "" }]),
    { label: t("consumption.lastMonth"), first: monthStart(lastMonthEnd), last: lastMonthEnd },
    { label: t("consumption.days", { n: 30 }), first: shift(today, -29), last: today },
    { label: t("consumption.days", { n: 90 }), first: shift(today, -89), last: today },
  ];
}

function PeriodFilters({ f, shown, readings = false }: { f: Filters; shown?: { first: string; last: string }; readings?: boolean }) {
  const { me } = useSession();
  const today = dayKey(new Date().toISOString(), me?.organization.time_zone);
  const [clients, setClients] = useState<ClientRow[]>([]);
  const [q, setQ] = useState(f.value("q"));
  useEffect(() => { call<{ clients: ClientRow[] }>(api.GET("/api/clients")).then((r) => setClients(r.clients), () => {}); }, []);
  const first = f.value("first") || shown?.first || "", last = f.value("last") || shown?.last || "";
  // A date typed on its own keeps the other end as shown, so the period is always the one on screen.
  const change = (k: "first" | "last", v: string) => { if (v) f.set({ first, last, [k]: v }); };
  return (
    <>
      <div className="segmented" role="group" aria-label={t("consumption.period")}>
        {presets(today, readings).map((p) => {
          const on = f.value("first") === p.first && f.value("last") === p.last;
          return <button key={p.label} type="button" aria-pressed={on} className={on ? "on" : ""} onClick={() => f.set({ first: p.first, last: p.last })}>{p.label}</button>;
        })}
      </div>
      <div className="row filters">
        <Field label={t("consumption.first")} type="date" value={first} max={today} onChange={(e) => change("first", e.target.value)} />
        <Field label={t("consumption.last")} type="date" value={last} max={today} onChange={(e) => change("last", e.target.value)} />
        <Select label={t("map.customer")} value={f.value("client_id")} onChange={(e) => f.set({ client_id: e.target.value })}
          options={[{ value: "", label: t("map.anyCustomer") }, ...clients.map((c) => ({ value: c.id, label: c.name }))]} />
        <form className="field" role="search" onSubmit={(e) => { e.preventDefault(); f.set({ q: q.trim() }); }}>
          <label htmlFor="use-q">{t("consumption.find")}</label>
          <input id="use-q" type="search" value={q} onChange={(e) => setQ(e.target.value)} />
        </form>
      </div>
    </>
  );
}

/** The exact figure, or a rounded one (marked ≈) when the exact one has no finite decimal. */
const amount = (u: ConsumptionValue) => u.value ?? u.approximate;
const isComplete = (u: ConsumptionValue) => amount(u) !== null && !u.lower_bound && (u.status === "complete" || u.status === "complete_with_flags");

function Amount({ u }: { u: ConsumptionValue }) {
  if (amount(u) === null) return <span className="muted">{t("consumption.noValue")}</span>;
  return <><span className="nowrap">{u.lower_bound && <>{t("consumption.atLeast")} </>}<strong>{u.value === null && "≈ "}{formatDecimal(amount(u))}</strong> {u.unit}</span>
    {!isComplete(u) && <div><span className="tag tag-warning">{t("profile.usage.s.partial")}</span></div>}</>;
}

/** The change against the period before, only where both are complete: anything else would compare unlike things. */
export function changeText(now: ConsumptionValue, before: ConsumptionValue): string | null {
  if (!isComplete(now) || !isComplete(before) || Number(amount(before)) === 0) return null;
  const pct = Math.round(((Number(amount(now)) - Number(amount(before))) / Number(amount(before))) * 100);
  return `${pct > 0 ? "+" : ""}${pct}%`;
}

export function Consumption() {
  return <SplitView list={<ConsumptionTable />} />;
}

function ConsumptionTable() {
  const f = useFilters(FILTERS);
  const [d, setD] = useState<ConsumptionList | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(true);
  const keep = useKeepQuery();
  const selected = useMatch("/consumption/:id")?.params.id;
  useEffect(() => {
    let current = true;
    setError(null); setBusy(true);
    call<ConsumptionList>(api.GET("/api/consumption", { params: { query: { first: f.value("first") || undefined, last: f.value("last") || undefined,
      client_id: f.value("client_id") || undefined, q: f.value("q") || undefined, page: Number(f.value("page")) || 1 } } }))
      .then((x) => { if (current) setD(x); }, (e) => { if (current) { setD(null); setError(e); } }).finally(() => current && setBusy(false));
    return () => { current = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [f.key]);
  const pages = d ? Math.ceil(d.total / d.page_size) : 0;

  return (
    <>
      <div className="pane-head"><h1>{t("consumption.title")}</h1></div>
      <p className="muted wide-only">{t("consumption.intro")}</p>
      <PeriodFilters f={f} shown={d ?? undefined} />
      <ErrorNotice error={error} />
      {busy && <Loading />}
      {d && !busy && <p>{t("consumption.shown", { first: formatDay(d.first), last: formatDay(d.last), n: d.total })}</p>}
      {d && !busy && (d.points.length === 0 ? <p className="muted">{t("consumption.none")}</p> : (
        <table className="data">
          <thead><tr><th>{t("consumption.point")}</th><th>{t("consumption.used")}</th><th className="wide-only">{t("consumption.before")}</th><th>{t("consumption.change")}</th></tr></thead>
          <tbody>{d.points.map((p) => (
            <tr key={p.id} className={p.id === selected ? "selected" : undefined} aria-selected={p.id === selected}>
              <td><Link to={keep(`/consumption/${p.id}`)}>{p.name}</Link>{p.is_third_party && <> <span className="tag">{t("layout.thirdParty")}</span></>}
                <div className="muted small">{p.client} · {p.site}</div></td>
              <td><Amount u={p.usage} /></td>
              <td className="wide-only"><Amount u={p.previous} /></td>
              <td className="nowrap">{changeText(p.usage, p.previous) ?? <span className="muted" title={t("consumption.noChange")}>{t("common.none")}</span>}</td>
            </tr>))}</tbody>
        </table>))}
      {d && pages > 1 && <div className="row">
        <Button disabled={d.page <= 1} onClick={() => f.set({ page: String(d.page - 1) })}>{t("consumption.previousPage")}</Button>
        <span>{t("consumption.page", { n: d.page, of: pages })}</span>
        <Button disabled={d.page >= pages} onClick={() => f.set({ page: String(d.page + 1) })}>{t("consumption.nextPage")}</Button></div>}
      <p className="muted small">{t("consumption.noTotal")}</p>
    </>
  );
}

export function ConsumptionPane() {
  const { id } = useParams();
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const f = useFilters(["first", "last"]);
  const first = f.value("first") || undefined, last = f.value("last") || undefined;
  const [d, setD] = useState<PointConsumption | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    let current = true;
    setD(null); setError(null);
    call<PointConsumption>(api.GET("/api/consumption/{point_id}", { params: { path: { point_id: id! }, query: { first, last } } }))
      .then((x) => current && setD(x), (e) => current && setError(e));
    return () => { current = false; };
  }, [id, first, last]);
  if (error) return <><div className="pane-head"><span /><CloseDetail to="/consumption" /></div><ErrorNotice error={error} /></>;
  if (!d) return <Loading />;
  const { point: p, usage: u } = d;
  const site = `/clients/${p.client_id}/sites/${p.site_id}`;
  return (
    <article aria-label={p.name}>
      <div className="pane-head"><div><h1>{p.name}</h1>
        <p className="muted"><Link to={`/clients/${p.client_id}`}>{p.client}</Link> · <Link to={site}>{p.site}</Link></p></div><CloseDetail to="/consumption" /></div>
      <p>{t("consumption.between", { first: formatDay(d.first), last: formatDay(d.last) })}</p>
      <p className="big"><Amount u={u} /></p>
      {u.flags.length > 0 && <ul className="plain">{u.flags.map((x) => <li key={x} className="muted small">{t(`consumption.flag.${x}` as MessageKey)}</li>)}</ul>}

      <h2>{t("consumption.daily")}</h2>
      {d.daily ? <UsageChart days={d.daily} /> : <p className="muted">{t("consumption.dailyTooLong")}</p>}

      <h2>{t("consumption.how")}</h2>
      {d.segments.length === 0 ? <p className="muted">{t("consumption.noMeter")}</p> : (
        <table className="data">
          <thead><tr><th>{t("clients.meter")}</th><th>{t("consumption.span")}</th><th>{t("consumption.used")}</th><th>{t("consumption.readingsUsed")}</th></tr></thead>
          <tbody>{d.segments.map((s) => (
            <tr key={s.installation_id}>
              <td><Link to={`/meters/${s.meter_id}`}>{s.meter_number ?? s.meter_id.slice(0, 8)}</Link></td>
              <td className="small">{formatInstant(s.start, tz)}<br />{formatInstant(s.end, tz)}</td>
              <td>{s.value ?? s.approximate ? <>{s.value === null && "≈ "}{formatDecimal(s.value ?? s.approximate)} {u.unit}</> : <span className="muted">{t("consumption.noValue")}</span>}</td>
              <td>{s.meter_number ? <Link to={`/readings?${new URLSearchParams({ q: s.meter_number, first: d.first, last: d.last })}`}>{s.readings_used}</Link> : s.readings_used}</td>
            </tr>))}</tbody>
        </table>)}
      <p className="muted small">{t("consumption.howHint")}</p>
      <p><Link to={`${site}/points/${p.id}`}>{t("layout.figures")}</Link></p>
    </article>
  );
}

const QUALITIES = ["accepted", "suspect", "rejected"];

export function Readings() {
  const f = useFilters([...FILTERS, "quality"]);
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const [rows, setRows] = useState<ReadingRow[] | null>(null);
  const [shown, setShown] = useState<{ first: string; last: string }>();
  const [cursor, setCursor] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const load = useCallback(async (before?: string) => {
    setError(null);
    if (!before) setRows(null);
    try {
      const r = await call<{ first: string; last: string; readings: ReadingRow[]; next_cursor: string | null }>(api.GET("/api/readings", { params: { query: {
        first: f.value("first") || undefined, last: f.value("last") || undefined, client_id: f.value("client_id") || undefined, q: f.value("q") || undefined,
        quality: f.value("quality") || undefined, before } } }));
      setRows((x) => (before && x ? [...x, ...r.readings] : r.readings));
      setShown({ first: r.first, last: r.last });
      setCursor(r.next_cursor);
    } catch (e) { setError(e); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [f.key]);
  useEffect(() => { load(); }, [load]);
  return (
    <section>
      <h1>{t("readings.title")}</h1>
      <p className="muted">{t("readings.intro")}</p>
      <PeriodFilters f={f} shown={shown} readings />
      <div className="row filters">
        <Select label={t("readings.quality")} value={f.value("quality")} onChange={(e) => f.set({ quality: e.target.value })}
          options={[{ value: "", label: t("readings.anyQuality") }, ...QUALITIES.map((x) => ({ value: x, label: t(`readings.q.${x}` as MessageKey) }))]} />
      </div>
      <ErrorNotice error={error} />
      {!rows ? (!error && <Loading />) : rows.length === 0 ? <p className="muted">{t("readings.none")}</p> : <>
        <table className="data">
          <thead><tr><th>{t("readings.measured")}</th><th>{t("clients.meter")}</th><th>{t("readings.value")}</th>
            <th className="wide-only">{t("readings.place")}</th><th>{t("readings.quality")}</th><th className="wide-only">{t("readings.source")}</th></tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.id}>
              <td>{formatInstant(r.measured_at, tz)}{r.measured_at_basis !== "meter_clock" && <div className="muted small">{t(`meters.basis.${r.measured_at_basis}` as MessageKey)}</div>}</td>
              <td><Link to={`/meters/${r.meter_id}`}>{r.meter_number ?? r.serial}</Link></td>
              <td><strong>{formatDecimal(r.value)}</strong> {r.unit}<div className="muted small">{r.register.replace(/_/g, " ")}</div></td>
              <td className="wide-only">{r.client_id ? <><Link to={`/clients/${r.client_id}`}>{r.client}</Link><div className="muted small">{r.site} · {r.point}</div></>
                : <span className="muted">{t("readings.notInstalled")}</span>}</td>
              <td><span className={`tag${r.quality_status === "accepted" ? " tag-muted" : " tag-warning"}`}>{t(`readings.q.${r.quality_status}` as MessageKey)}</span></td>
              <td className="wide-only"><Link to={`/messages/${r.raw_message_id}`}>{t("readings.message")}</Link></td>
            </tr>))}</tbody>
        </table>
        {cursor && <p><Button onClick={() => load(cursor)}>{t("common.next")}</Button></p>}
      </>}
    </section>
  );
}
