// Map (N3, D-84): installed meters at the coordinates of their installation records. The panel filters what the
// map shows and always says how many meters have no coordinates, so none is silently missing. Filters and the
// selected meter live in the address.
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { MapMeter, MapMeters } from "../api/types";
import { useSession } from "../auth/session";
import { STATES, StateTag } from "../components/CommState";
import { locationSource } from "../components/Location";
import { MeterMap, STATE_SYMBOL } from "../components/MeterMap";
import { ErrorNotice, Loading, Notice, Select } from "../components/ui";
import { formatAgo, formatDate, formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";

const FILTERS = ["q", "state", "client", "site", "model", "exceptions"] as const;

export function matches(m: MapMeter, f: Record<string, string>): boolean {
  if (f.state && m.communication_state !== f.state) return false;
  if (f.client && m.client_id !== f.client) return false;
  if (f.site && m.site_id !== f.site) return false;
  if (f.model && m.model_id !== f.model) return false;
  if (f.exceptions && !m.open_exceptions) return false;
  const text = [m.meter_number, m.serial, m.client, m.site, m.address, m.measurement_point].join(" ").toLowerCase();
  return (f.q ?? "").toLowerCase().split(/\s+/).every((word) => text.includes(word));
}

/** The distinct values of one field among the meters, as options sorted by name. */
function options(meters: MapMeter[], id: "client_id" | "site_id" | "model_id", name: "client" | "site" | "model", all: string) {
  const seen = new Map(meters.map((m) => [m[id], m[name]]));
  return [{ value: "", label: all }, ...[...seen].map(([value, label]) => ({ value, label })).sort((a, b) => a.label.localeCompare(b.label, "en", { numeric: true }))];
}

export default function MapScreen() {
  const [params, setParams] = useSearchParams();
  const [d, setD] = useState<MapMeters | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => { call<MapMeters>(api.GET("/api/map/meters")).then(setD, setError); }, []);

  const key = FILTERS.map((k) => params.get(k) ?? "").join("\u0000");
  const f = useMemo(() => Object.fromEntries(FILTERS.map((k, i) => [k, key.split("\u0000")[i]])), [key]);
  const found = useMemo(() => (d?.meters ?? []).filter((m) => matches(m, f)), [d, f]);
  const placed = useMemo(() => found.filter((m) => m.location), [found]);
  const missing = found.filter((m) => !m.location);
  const showMissing = params.get("list") === "missing";
  const selected = d?.meters.find((m) => m.meter_id === params.get("meter"));

  function set(changes: Record<string, string>) {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) if (v) next.set(k, v); else next.delete(k);
    setParams(next, { replace: true });
  }

  if (error) return <ErrorNotice error={error} />;
  if (!d) return <Loading />;
  const ofClient = f.client ? d.meters.filter((m) => m.client_id === f.client) : d.meters;
  const list = showMissing ? missing : placed;
  return (
    <div className="map-screen">
      <section className="map-panel" aria-label={t("map.find")}>
        <h1>{t("map.title")}</h1>
        <input type="search" className="search" aria-label={t("map.search")} placeholder={t("map.search")} value={f.q} onChange={(e) => set({ q: e.target.value })} />
        <div className="field-row">
          <Select label={t("clients.status")} value={f.state} onChange={(e) => set({ state: e.target.value })}
            options={[{ value: "", label: t("map.anyState") }, ...STATES.map((s) => ({ value: s, label: t(`state.${s}` as MessageKey) }))]} />
          <Select label={t("map.model")} value={f.model} onChange={(e) => set({ model: e.target.value })} options={options(d.meters, "model_id", "model", t("map.anyModel"))} />
          <Select label={t("map.customer")} value={f.client} onChange={(e) => set({ client: e.target.value, site: "" })} options={options(d.meters, "client_id", "client", t("map.anyCustomer"))} />
          <Select label={t("map.site")} value={f.site} onChange={(e) => set({ site: e.target.value })} options={options(ofClient, "site_id", "site", t("map.anySite"))} />
        </div>
        <label className="check"><input type="checkbox" checked={!!f.exceptions} onChange={(e) => set({ exceptions: e.target.checked ? "1" : "" })} /> {t("map.onlyExceptions")}</label>
        <div className="segmented" role="group" aria-label={t("map.lists")}>
          <button type="button" aria-pressed={!showMissing} className={showMissing ? "" : "on"} onClick={() => set({ list: "" })}>{t("map.placed", { n: placed.length })}</button>
          <button type="button" aria-pressed={showMissing} className={showMissing ? "on" : ""} onClick={() => set({ list: "missing" })}>{t("map.missing", { n: missing.length })}</button>
        </div>
        {showMissing && missing.length > 0 && <p className="muted small">{t("map.missingHint")}</p>}
        {list.length === 0 ? <p className="muted">{t(showMissing ? "map.noneMissing" : "map.nonePlaced")}</p> : (
          <ul className="map-list" aria-label={t(showMissing ? "map.missing" : "map.placed", { n: list.length })}>{list.map((m) => (
            <li key={m.meter_id}>
              <button type="button" aria-pressed={m === selected} className={m === selected ? "on" : ""} onClick={() => set({ meter: m.meter_id })}>
                <span><strong>{m.meter_number ?? m.serial}</strong><span className="muted small">{m.client} · {m.site} · {m.measurement_point}</span></span>
                <StateTag state={m.communication_state} />
              </button>
            </li>))}</ul>
        )}
      </section>
      <div className="map-area">
        <MeterMap meters={placed} selected={selected?.meter_id ?? null} onSelect={(meter) => set({ meter })} baseMap={d.base_map} />
        {!d.base_map && <div className="map-note"><Notice>{t("map.noBase")}</Notice></div>}
        <ul className="map-legend" aria-label={t("map.legend")}>
          {STATES.map((s) => <li key={s}><span className={`map-meter map-${s}`} aria-hidden="true"><span>{STATE_SYMBOL[s]}</span></span>{t(`state.${s}` as MessageKey)}</li>)}
          <li><span className="map-meter map-flagged map-ring" aria-hidden="true" />{t("map.flagged")}</li>
        </ul>
        {selected && <MeterCard m={selected} onClose={() => set({ meter: "" })} />}
      </div>
    </div>
  );
}

function MeterCard({ m, onClose }: { m: MapMeter; onClose: () => void }) {
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const fact = (label: string, value: ReactNode) => <div className="fact"><dt>{label}</dt><dd>{value}</dd></div>;
  return (
    <aside className="map-card" aria-label={m.meter_number ?? m.serial}>
      <div className="pane-head">
        <div><h2>{m.meter_number ?? m.serial}</h2><p className="muted small">{m.model} · <span className="mono">{m.serial}</span></p></div>
        <button type="button" className="linklike close-link" aria-label={t("common.close")} onClick={onClose}>×</button>
      </div>
      <p><StateTag state={m.communication_state} /> <span className="muted small" title={formatInstant(m.last_uplink_at, tz)}>
        {m.last_uplink_at ? t("profile.lastHeard", { ago: formatAgo(m.last_uplink_at) }) : t("profile.neverHeard")}</span></p>
      <dl className="facts">
        {fact(t("map.customer"), <Link to={`/clients/${m.client_id}`}>{m.client}</Link>)}
        {fact(t("map.site"), <><Link to={`/clients/${m.client_id}/sites/${m.site_id}`}>{m.site}</Link>{m.address && <span className="muted"> · {m.address}</span>}</>)}
        {fact(t("map.point"), m.measurement_point)}
        {fact(t("map.installed"), m.installed_earliest === m.installed_latest ? formatDate(m.installed_latest, tz)
          : t("profile.history.between", { from: formatDate(m.installed_earliest, tz), to: formatDate(m.installed_latest, tz) }))}
        {fact(t("map.location"), m.location
          ? <>{m.location.latitude}, {m.location.longitude}<div className="muted small">{t("location.captured", { source: locationSource(m.location),
              who: m.location.captured_by, at: formatDate(m.location.captured_at, tz) })}</div></>
          : <><span className="tag tag-warning">{t("location.none")}</span> <Link to={`/clients/${m.client_id}/sites/${m.site_id}`}>{t("location.add")}</Link></>)}
        {m.open_exceptions > 0 && fact(t("map.exceptions"), <Link to={`/meters/${m.meter_id}?tab=exceptions`}>{t("map.openExceptions", { n: m.open_exceptions })}</Link>)}
      </dl>
      <Link className="btn btn-primary" to={`/meters/${m.meter_id}`}>{t("map.open")}</Link>
    </aside>
  );
}
