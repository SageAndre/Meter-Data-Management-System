// The meter portal (OW-P7..P9, MP-P1): one full page per meter, with its actions in the header and tabs. Status labels always sit next to the evidence
// they come from (the last received time, the rule used), and every message opens the full decoding chain.
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { ExceptionRow, HistoryEvent, MeterDetail, MeterOverview, NetworkView, TimelineMessage } from "../api/types";
import { useLoad } from "../api/useLoad";
import { useSession } from "../auth/session";
import { StateTag } from "../components/CommState";
import { Button, ErrorNotice, Loading } from "../components/ui";
import { DailyLine } from "../components/DailyLine";
import { MeterHistory } from "../components/MeterHistory";
import { MeterActions } from "./MeterActions";
import { EventLogTab, FilesTab, OverviewTab, UsageTab } from "./MeterPortal";
import { SeverityTag, StatusTag, typeLabel } from "./Exceptions";
import { CloseDetail, Crumbs } from "../components/workspace";
import { dayKey, formatDate, periodDays, formatDay, formatDecimal, formatInstant, formatTime } from "../format";
import { t, type MessageKey } from "../i18n";

const TABS = ["overview", "usage", "messages", "log", "network", "exceptions", "history", "files", "details"] as const;
export type MeterTab = (typeof TABS)[number];

/** A meter's page. Opened from the meter register, or (with `clientId`) from the customer it is installed at. */
export function MeterProfile({ clientId }: { clientId?: string }) {
  const back = clientId ? `/clients/${clientId}` : "/meters";
  const { id, meterId } = useParams();
  const mid = meterId ?? id!;
  const [params, setParams] = useSearchParams();
  const tab = (TABS as readonly string[]).includes(params.get("tab") ?? "") ? (params.get("tab") as MeterTab) : "overview";
  const [version, setVersion] = useState(0);
  const { data, error } = useLoad(() => call<MeterOverview>(api.GET("/api/meters/{meter_id}/overview", { params: { path: { meter_id: mid } } })), [mid, version]);

  function show(next: MeterTab) {
    const p = new URLSearchParams(params);
    if (next === "overview") p.delete("tab"); else p.set("tab", next);
    setParams(p, { replace: true });
  }

  if (error) return <div className="portal"><div className="pane-head"><span /><CloseDetail to={back} /></div><ErrorNotice error={error} /></div>;
  if (!data) return <Loading />;
  const m = data.meter;
  const inst = data.installation;
  const changed = () => setVersion((v) => v + 1);
  return (
    <article className="portal" aria-label={m.meter_number}>
      <header className="portal-head">
        <Crumbs path={clientId
          ? [{ label: t("nav.customers"), to: "/clients" }, { label: inst?.client_id === clientId ? inst.client : t("portal.customer"), to: back }, { label: m.meter_number }]
          : [{ label: t("nav.metering"), to: "/meters" }, { label: m.meter_number }]} />
        <div className="pane-head">
          <div>
            <div className="row"><h1>{m.meter_number}</h1><StateTag state={data.communication.state} /></div>
            <p className="muted">{m.manufacturer} {m.model} · {t("portal.serial")} <span className="mono">{m.serial}</span>{" "}
              {m.identities.map((i) => <span key={i.value} className="tag mono" title={i.namespace}>{i.value}</span>)}</p>
            <p>{inst ? <><Link to={`/clients/${inst.client_id}`}>{inst.client}</Link> · <Link to={`/clients/${inst.client_id}/sites/${inst.site_id}`}>{inst.site}</Link> · {inst.measurement_point}</>
              : <span className="muted">{t("profile.notInstalled")} {data.stock && data.stock.state !== "installed" && t(`stock.meter.${data.stock.state}` as MessageKey, { place: data.stock.location ?? "", reason: data.stock.note ?? "" })}</span>}</p>
          </div>
          <CloseDetail to={back} />
        </div>
        <MeterActions o={data} onChanged={changed} />
        <div className="tabs" role="tablist" aria-label={t("profile.tabs")}>
          {TABS.map((x) => (
            <button key={x} type="button" role="tab" aria-selected={tab === x} className={tab === x ? "on" : ""} onClick={() => show(x)}>
              {t(`profile.tab.${x}` as MessageKey)}
            </button>
          ))}
        </div>
      </header>
      <div role="tabpanel" aria-label={t(`profile.tab.${tab}` as MessageKey)} className={tab === "overview" ? undefined : "portal-panel"}>
        {tab === "overview" && <OverviewTab o={data} onChanged={changed} onOpen={show} />}
        {tab === "usage" && <UsageTab o={data} />}
        {tab === "messages" && <MessagesTab meterId={mid} />}
        {tab === "log" && <EventLogTab meterId={mid} />}
        {tab === "network" && <NetworkTab meterId={mid} />}
        {tab === "exceptions" && <ExceptionsTab meterId={mid} />}
        {tab === "history" && <HistoryTab meterId={mid} />}
        {tab === "files" && <FilesTab meterId={mid} />}
        {tab === "details" && <DetailsTab meterId={mid} />}
      </div>
    </article>
  );
}

function ExceptionsTab({ meterId }: { meterId: string }) {
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const { data, error } = useLoad(() => call<{ items: ExceptionRow[] }>(api.GET("/api/exceptions", { params: { query: { meter_id: meterId, status: "all", limit: 500 } } })), [meterId]);
  if (error) return <ErrorNotice error={error} />;
  if (!data) return <Loading />;
  if (data.items.length === 0) return <p className="muted">{t("profile.exceptions.none")}</p>;
  const rows = [...data.items].sort((a, b) => b.first_detected_at.localeCompare(a.first_detected_at));
  return (
    <>
      <p className="muted">{t("profile.exceptions.all")}</p>
      <table className="data">
        <thead><tr><th>{t("exceptions.severity")}</th><th>{t("exceptionTypes.type")}</th><th>{t("exceptions.detected")}</th><th>{t("exceptions.statusFilter")}</th></tr></thead>
        <tbody>{rows.map((e) => (
          <tr key={e.id}><td><SeverityTag severity={e.severity} /></td>
            <td><Link to={`/exceptions/${e.id}`}>{typeLabel(e.type_code)}</Link><div className="muted">{e.reason}</div></td>
            <td className="nowrap">{formatInstant(e.first_detected_at, tz)}</td><td><StatusTag status={e.status} /></td></tr>))}</tbody>
      </table>
    </>
  );
}

function HistoryTab({ meterId }: { meterId: string }) {
  const { data, error } = useLoad(() => call<{ events: HistoryEvent[] }>(api.GET("/api/meters/{meter_id}/history", { params: { path: { meter_id: meterId } } })), [meterId]);
  if (error) return <ErrorNotice error={error} />;
  if (!data) return <Loading />;
  return <MeterHistory events={data.events} />;
}

function MessagesTab({ meterId }: { meterId: string }) {
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const [rows, setRows] = useState<TimelineMessage[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);

  async function load(before?: string) {
    try {
      const r = await call<{ messages: TimelineMessage[]; next_cursor: string | null }>(
        api.GET("/api/meters/{meter_id}/timeline", { params: { path: { meter_id: meterId }, query: { before } } }));
      setRows((prev) => (before && prev ? [...prev, ...r.messages] : r.messages));
      setCursor(r.next_cursor);
    } catch (e) { setError(e); }
  }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { setRows(null); load(); }, [meterId]);

  if (error) return <ErrorNotice error={error} />;
  if (!rows) return <Loading />;
  if (rows.length === 0) return <p className="muted">{t("profile.messages.none")}</p>;
  const days: [string, TimelineMessage[]][] = [];
  for (const m of rows) {
    const k = dayKey(m.received_at, tz);
    if (!days.length || days[days.length - 1][0] !== k) days.push([k, []]);
    days[days.length - 1][1].push(m);
  }
  return (
    <>
      {days.map(([day, msgs]) => (
        <section key={day} className="day" aria-label={formatDay(day)}>
          <h3>{formatDay(day)} <span className="muted">· {t("profile.messages.count", { n: msgs.length })}</span></h3>
          <ul className="timeline">
            {msgs.map((m) => (
              <li key={m.id}>
                <Link to={`/messages/${m.id}`} className="tl-time">{formatTime(m.received_at, tz)}</Link>
                <span className="tag">{t("messages.fport")} {m.fport ?? t("common.none")}</span>
                {m.correlation && m.correlation !== "rejected" && !m.is_representative && <span className="tag">{t("messages.detail.duplicate")}</span>}
                {m.decoding && !m.decoding.startsWith("decoded") && <span className="tag tag-danger">{m.decoding}</span>}
                <span className="tl-values">
                  {m.values.length === 0 ? <span className="muted">{m.decoding ? t("profile.messages.noValues") : t("profile.messages.notDecoded")}</span>
                    : m.values.map((v) => (
                      <span key={v.kind + v.name} className="tl-value"><span className="muted">{v.name}</span> {v.kind === "event" ? v.value : <>{formatDecimal(v.value)}{v.unit && ` ${v.unit}`}</>}</span>))}
                </span>
                <span className="muted small">{t("profile.messages.gateways", { n: m.gateways })}</span>
              </li>
            ))}
          </ul>
        </section>
      ))}
      {cursor && <p><Button onClick={() => load(cursor)}>{t("common.next")}</Button></p>}
    </>
  );
}

function NetworkTab({ meterId }: { meterId: string }) {
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const [days, setDays] = useState(30);
  const { data, error } = useLoad(() => call<NetworkView>(api.GET("/api/meters/{meter_id}/network",
    { params: { path: { meter_id: meterId }, query: { days } } })), [meterId, days]);
  return (
    <>
      <div className="row">
        <span className="muted">{t("profile.network.period")}</span>
        {[1, 7, 30, 90].map((d) => <Button key={d} variant={d === days ? "primary" : "default"} onClick={() => setDays(d)}>{t("profile.network.days", { n: d })}</Button>)}
      </div>
      <ErrorNotice error={error} />
      {!data ? (!error && <Loading />) : (
        <>
          <h2>{t("profile.network.gateways")}</h2>
          {data.gateways.length === 0 ? <p className="muted">{t("profile.network.none")}</p> : (
            <table className="data">
              <thead><tr><th>{t("profile.network.gateway")}</th><th>{t("profile.network.receptions")}</th><th>{t("profile.network.last")}</th>
                <th>{t("profile.network.avg")}</th><th>{t("profile.network.latest")}</th><th>{t("profile.network.range")}</th></tr></thead>
              <tbody>{data.gateways.map((g) => (
                <tr key={g.gateway_ref}>
                  <td className="mono"><Link to={`/gateways/${encodeURIComponent(g.gateway_ref)}`}>{g.gateway_ref}</Link></td><td>{g.receptions}</td><td>{formatInstant(g.last_received_at, tz)}</td>
                  <td>{g.avg_rssi} dBm · {g.avg_snr ?? t("common.none")} dB</td>
                  <td>{g.latest_rssi ?? t("common.none")} dBm · {g.latest_snr ?? t("common.none")} dB</td>
                  <td className="muted">{g.min_rssi} … {g.max_rssi} dBm</td>
                </tr>))}</tbody>
            </table>
          )}
          {data.daily && data.daily.length > 0 && (
            <>
              <h2>{t("network.history")}</h2>
              <DailyLine title={t("chart.bestRssi")} unit="dBm" points={periodDays(days, tz).map((day) => {
                const d = data.daily!.find((x) => x.day === day);
                return { day, value: d?.avg_best_rssi != null ? Number(d.avg_best_rssi) : null,
                  note: d ? `${t("network.uplinks")} ${d.uplinks} · ${t("network.gateways")} ${d.gateways} · SNR ${d.avg_best_snr ?? "?"} dB` : undefined };
              })} />
            </>
          )}
          <h2>{t("profile.network.uplinks")}</h2>
          <table className="data">
            <thead><tr><th>{t("messages.received")}</th><th>fCnt</th><th>{t("profile.network.heardBy")}</th></tr></thead>
            <tbody>{data.uplinks.map((u) => (
              <tr key={u.id}>
                <td className="nowrap"><Link to={`/messages/${u.id}`}>{formatInstant(u.received_at, tz)}</Link>
                  {u.correlation && u.correlation !== "rejected" && !u.is_representative && <div><span className="tag">{t(`profile.network.corr.${u.correlation}` as MessageKey)}</span></div>}</td>
                <td>{u.frame_counter ?? t("common.none")}</td>
                <td>{u.receptions.length === 0 ? <span className="muted">{t("common.none")}</span> : u.receptions.map((r, i) => (
                  <div key={i}><Link className="mono" to={`/gateways/${encodeURIComponent(r.gateway_ref)}`}>{r.gateway_ref}</Link> <span className="muted">{r.rssi ?? "?"} dBm · {r.snr ?? "?"} dB
                    {r.frequency_hz && ` · ${(r.frequency_hz / 1e6).toFixed(1)} MHz`}</span></div>))}</td>
              </tr>))}</tbody>
          </table>
        </>
      )}
    </>
  );
}

function DetailsTab({ meterId }: { meterId: string }) {
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const { data: d, error } = useLoad(() => call<MeterDetail>(api.GET("/api/meters/{meter_id}", { params: { path: { meter_id: meterId } } })), [meterId]);
  if (error) return <ErrorNotice error={error} />;
  if (!d) return <Loading />;
  return (
    <>
      <h2>{t("meters.detail.readings")}</h2>
      {d.recent_readings.length === 0 ? <p className="muted">{t("meters.detail.noReadings")}</p> : (
        <table className="data">
          <thead><tr><th>{t("messages.detail.time")}</th><th>{t("meters.detail.register")}</th><th>{t("messages.detail.value")}</th><th>{t("meters.detail.quality")}</th><th /></tr></thead>
          <tbody>{d.recent_readings.map((r) => (
            <tr key={r.raw_message_id + r.register}>
              <td>{formatInstant(r.measured_at, tz)} <span className="muted">({t(`meters.basis.${r.measured_at_basis}` as MessageKey)})</span></td>
              <td>{r.register}</td>
              <td className="mono">{r.value} {r.unit}</td>
              <td>{r.quality_status}{r.clock_quality !== "ok" && <span className="tag">{r.clock_quality}</span>}</td>
              <td><Link to={`/messages/${r.raw_message_id}`}>{t("messages.detail.title")}</Link></td>
            </tr>))}</tbody>
        </table>
      )}
      <h2>{t("meters.detail.devices")}</h2>
      <table className="data">
        <thead><tr><th>{t("meters.model")}</th><th>{t("meters.identities")}</th><th>{t("meters.detail.basis")}</th><th>{t("integrations.since")}</th></tr></thead>
        <tbody>{d.devices.map((x) => (
          <tr key={x.link_id}>
            <td>{x.comm_model} <span className="muted">({x.technology})</span></td>
            <td>{x.identities.map((i) => <div key={i.id}><span className="muted">{i.namespace}</span> <span className="mono">{i.value}</span></div>)}</td>
            <td>{x.link_basis}</td>
            <td>{formatDate(x.valid_from, tz)}{x.valid_until && ` – ${formatDate(x.valid_until, tz)}`}</td>
          </tr>))}</tbody>
      </table>
      <h2>{t("meters.detail.registers")}</h2>
      <table className="data">
        <thead><tr><th>{t("meters.detail.register")}</th><th>{t("meters.detail.type")}</th><th>{t("meters.detail.unit")}</th><th>{t("meters.detail.multiplier")}</th></tr></thead>
        <tbody>{d.registers.map((r) => (
          <tr key={r.id}><td>{r.code}</td><td>{r.measurement_type}</td><td>{t("meters.detail.decimals", { unit: r.unit, n: r.decimals })}</td><td className="mono">{r.multiplier}</td></tr>))}</tbody>
      </table>
      <h2>{t("meters.detail.custody")}</h2>
      <ul>{d.custody.map((c) => <li key={c.valid_from}>{c.meter_number}: {formatDate(c.valid_from, tz)} – {c.valid_until ? formatDate(c.valid_until, tz) : t("meters.detail.now")}</li>)}</ul>
      <p><Link to={`/messages?meter_id=${d.meter.id}`}>{t("meters.detail.messages")}</Link></p>
    </>
  );
}

