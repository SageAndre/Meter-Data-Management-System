// Gateway view (W5, OW-P9): every gateway that heard this organization's messages, and for one gateway the
// meters it hears, its daily receptions and signal, and its latest receptions linked to the messages.
// A gateway is known by its network-server reference, and by the name and place the organization records for it.
import { useCallback, useEffect, useState } from "react";
import { Link, useMatch, useParams, useSearchParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { GatewayDetail, GatewayRow } from "../api/types";
import { useSession } from "../auth/session";
import { GatewayPlace } from "../components/GatewayPlace";
import { DailyLine } from "../components/DailyLine";
import { Button, ErrorNotice, Loading } from "../components/ui";
import { CloseDetail, SortHeader, SplitView, sortRows, useKeepQuery, useSort } from "../components/workspace";
import { formatAgo, formatInstant, periodDays } from "../format";
import { t } from "../i18n";

const YEAR = 366;
const PERIODS = [1, 7, 30, 90, YEAR];
const periodLabel = (n: number) => n === 1 ? t("gateways.day1") : n === YEAR ? t("gateways.year") : t("gateways.days", { n });

export function Gateways() {
  return <SplitView list={<GatewayList />} />;
}

function usePeriod(): [number, (n: number) => void] {
  const [params, setParams] = useSearchParams();
  const days = PERIODS.includes(Number(params.get("days"))) ? Number(params.get("days")) : 30;
  return [days, (n) => { const next = new URLSearchParams(params); if (n === 30) next.delete("days"); else next.set("days", String(n)); setParams(next); }];
}

function GatewayList() {
  const [params, setParams] = useSearchParams();
  const [days, setDays] = usePeriod();
  const [rows, setRows] = useState<GatewayRow[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [q, setQ] = useState(params.get("q") ?? "");
  const [sort, onSort] = useSort("last");
  const keep = useKeepQuery();
  const selected = useMatch("/gateways/:ref")?.params.ref;
  const query = params.get("q") ?? "";

  const load = useCallback(async () => {
    setError(null);
    try { setRows((await call<{ gateways: GatewayRow[] }>(api.GET("/api/gateways", { params: { query: { days, q: query || undefined } } }))).gateways); }
    catch (e) { setError(e); }
  }, [days, query]);
  useEffect(() => { load(); }, [load]);

  const sorted = rows && sortRows(rows, sort, (r, k) => k === "ref" ? r.gateway_ref : k === "meters" ? r.meters : k === "receptions" ? r.receptions
    : k === "rssi" ? Number(r.avg_rssi) : r.last_received_at);
  return (
    <>
      <div className="pane-head"><h1>{t("gateways.title")}</h1></div>
      <p className="muted wide-only">{t("gateways.intro")}</p>
      <div className="row filters">
        <div className="segmented" role="tablist" aria-label={t("gateways.period")}>
          {PERIODS.map((n) => <button key={n} type="button" role="tab" aria-selected={days === n} className={days === n ? "on" : ""}
            onClick={() => setDays(n)}>{periodLabel(n)}</button>)}
        </div>
        <form className="field" role="search" onSubmit={(e) => { e.preventDefault(); const next = new URLSearchParams(params);
          if (q.trim()) next.set("q", q.trim()); else next.delete("q"); setParams(next); }}>
          <label htmlFor="gw-q">{t("gateways.filter")}</label>
          <input id="gw-q" className="mono" value={q} onChange={(e) => setQ(e.target.value)} />
        </form>
      </div>
      <ErrorNotice error={error} />
      {!sorted ? (!error && <Loading />) : sorted.length === 0 ? (
        <p className="muted">{t("gateways.none")}{" "}
          {days !== YEAR && <button type="button" className="linklike" onClick={() => setDays(YEAR)}>{t("gateways.lookFurther")}</button>}</p>
      ) : (
        <table className="data">
          <thead><tr>
            <SortHeader label={t("gateways.ref")} k="ref" sort={sort} onSort={onSort} />
            <SortHeader label={t("gateways.meters")} k="meters" sort={sort} onSort={onSort} />
            <SortHeader label={t("gateways.receptions")} k="receptions" sort={sort} onSort={onSort} />
            <SortHeader label={t("gateways.avgSignal")} k="rssi" sort={sort} onSort={onSort} className="wide-only" />
            <SortHeader label={t("gateways.last")} k="last" sort={sort} onSort={onSort} />
          </tr></thead>
          <tbody>{sorted.map((g) => (
            <tr key={g.gateway_ref} className={g.gateway_ref === selected ? "selected" : undefined} aria-selected={g.gateway_ref === selected}>
              <td className="mono"><Link to={keep(`/gateways/${encodeURIComponent(g.gateway_ref)}`)}>{g.gateway_ref}</Link>
                {g.place?.name && <div className="muted">{g.place.name}</div>}</td>
              <td>{g.meters}{g.unresolved_receptions > 0 && <div className="muted">{t("gateways.unresolved")}: {g.unresolved_receptions}</div>}</td>
              <td>{g.receptions}</td>
              <td className="wide-only">{g.avg_rssi ?? "?"} dBm · {g.avg_snr ?? "?"} dB</td>
              <td className="nowrap">{formatAgo(g.last_received_at)}</td>
            </tr>))}</tbody>
        </table>
      )}
    </>
  );
}

export function GatewayPane() {
  const { ref } = useParams();
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const [days, setDays] = usePeriod();
  const [g, setG] = useState<GatewayDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const load = useCallback(() => {
    setError(null);
    return call<GatewayDetail>(api.GET("/api/gateways/{gateway_ref}", { params: { path: { gateway_ref: ref! }, query: { days } } })).then(setG, setError);
  }, [ref, days]);
  useEffect(() => { setG(null); load(); }, [load]);

  if (error) return <><div className="pane-head"><span /><CloseDetail to="/gateways" /></div><ErrorNotice error={error} /></>;
  if (!g) return <Loading />;
  const meters = g.meters.filter((m) => m.meter_id).length;
  return (
    <article aria-label={t("gateways.ref")}>
      <div className="pane-head"><div><h1><span className="mono">{g.gateway_ref}</span></h1>{g.place?.name && <p className="muted">{g.place.name}</p>}</div><CloseDetail to="/gateways" /></div>
      <p className="muted">{t("gateways.summary", { receptions: g.receptions, meters, days: g.days })}</p>
      <GatewayPlace key={g.gateway_ref} gateway={g} onSaved={load} />
      <div className="row">
        {PERIODS.map((n) => <Button key={n} variant={n === days ? "primary" : "default"} onClick={() => setDays(n)}>{periodLabel(n)}</Button>)}
      </div>

      <h2>{t("gateways.metersTitle")}</h2>
      <table className="data">
        <thead><tr><th>{t("nav.meters")}</th><th>{t("gateways.receptions")}</th><th>{t("gateways.last")}</th>
          <th>{t("gateways.avgSignal")}</th><th className="wide-only">{t("gateways.latestSignal")}</th></tr></thead>
        <tbody>{g.meters.map((m) => (
          <tr key={m.meter_id ?? "none"}>
            <td>{m.meter_id ? <><Link to={`/meters/${m.meter_id}`}>{m.meter_number ?? m.meter_id.slice(0, 8)}</Link>
              {m.customer_name && <div className="muted">{m.customer_name}</div>}</> : <span className="muted">{t("gateways.noMeter")}</span>}</td>
            <td>{m.receptions}</td>
            <td className="nowrap">{formatInstant(m.last_received_at, tz)}</td>
            <td>{m.avg_rssi ?? "?"} dBm · {m.avg_snr ?? "?"} dB</td>
            <td className="wide-only">{m.latest_rssi ?? "?"} dBm · {m.latest_snr ?? "?"} dB</td>
          </tr>))}</tbody>
      </table>

      <h2>{t("gateways.daily")}</h2>
      <DailyLine title={t("chart.rssi")} unit="dBm" points={periodDays(days, tz).map((day) => {
        const d = g.daily.find((x) => x.day === day);
        return { day, value: d?.avg_rssi != null ? Number(d.avg_rssi) : null,
          note: d ? `${t("gateways.receptions")} ${d.receptions} · ${t("gateways.meters")} ${d.meters} · SNR ${d.avg_snr ?? "?"} dB` : undefined };
      })} />

      <h2>{t("gateways.recent")}</h2>
      <table className="data">
        <thead><tr><th>{t("messages.received")}</th><th>{t("messages.device")}</th><th>{t("messages.fport")}</th><th>{t("gateways.latestSignal")}</th></tr></thead>
        <tbody>{g.recent.map((r) => (
          <tr key={r.raw_message_id + r.received_at}>
            <td className="nowrap"><Link to={`/messages/${r.raw_message_id}`}>{formatInstant(r.received_at, tz)}</Link></td>
            <td>{r.meter_id ? <Link to={`/meters/${r.meter_id}`}>{r.meter_number}</Link> : <span className="mono">{r.external_device_ref}</span>}</td>
            <td>{r.fport ?? t("common.none")}</td>
            <td>{r.rssi ?? "?"} dBm · {r.snr ?? "?"} dB</td>
          </tr>))}</tbody>
      </table>
    </article>
  );
}
