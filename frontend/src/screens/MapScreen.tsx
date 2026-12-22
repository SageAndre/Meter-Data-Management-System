// Map (N3, D-84): installed meters at the coordinates of their installation records. The panel filters what the
// map shows and always says how many meters have no coordinates, so none is silently missing. Filters and the
// selection live in the address. Gateways and site boundaries are layers of their own (N4), loaded when shown.
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { MapInfrastructure, MapMeter, MapMeters } from "../api/types";
import { useSession } from "../auth/session";
import { STATES, StateTag } from "../components/CommState";
import { locationSource } from "../components/Location";
import { GatewayCard, SiteCard, cornerLine, parseCorners } from "../components/MapCards";
import { GATEWAY_ICON, MeterMap, STATE_SYMBOL, type Picked } from "../components/MeterMap";
import { ErrorNotice, Loading, Notice, Select } from "../components/ui";
import { formatAgo, formatDate, formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";

const LAYERS = ["meters", "gateways", "sites"] as const;
type Layer = (typeof LAYERS)[number];
const FILTERS = ["q", "state", "client", "site", "model", "exceptions"] as const;

export function matches(m: MapMeter, f: Record<string, string>): boolean {
  if (f.state && m.communication_state !== f.state) return false;
  if (f.client && m.client_id !== f.client) return false;
  if (f.site && m.site_id !== f.site) return false;
  if (f.model && m.model_id !== f.model) return false;
  if (f.exceptions && !m.open_exceptions) return false;
  return mentions([m.meter_number, m.serial, m.client, m.site, m.address, m.measurement_point], f.q);
}

function mentions(texts: (string | null | undefined)[], q = ""): boolean {
  const text = texts.join(" ").toLowerCase();
  return q.toLowerCase().split(/\s+/).every((word) => text.includes(word));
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
  const [infra, setInfra] = useState<MapInfrastructure | null>(null);
  const [draft, setDraft] = useState<string | null>(null);
  useEffect(() => { call<MapMeters>(api.GET("/api/map/meters")).then(setD, setError); }, []);
  const layers = (params.get("layers") ?? "meters").split(",");
  const on = (l: Layer) => layers.includes(l);
  const wanted = on("gateways") || on("sites");
  const loadInfra = useCallback(() => call<MapInfrastructure>(api.GET("/api/map/infrastructure")).then(setInfra, setError), []);
  useEffect(() => { if (wanted && !infra) loadInfra(); }, [wanted, infra, loadInfra]);

  const key = FILTERS.map((k) => params.get(k) ?? "").join("\u0000");
  const f = useMemo(() => Object.fromEntries(FILTERS.map((k, i) => [k, key.split("\u0000")[i]])), [key]);
  const found = useMemo(() => (d?.meters ?? []).filter((m) => matches(m, f)), [d, f]);
  const placed = useMemo(() => found.filter((m) => m.location), [found]);
  const missing = found.filter((m) => !m.location);
  const gateways = useMemo(() => on("gateways") ? (infra?.gateways ?? []).filter((g) => mentions([g.gateway_ref, g.place?.name], f.q)) : [], [infra, f, on("gateways")]);
  const sites = useMemo(() => on("sites") ? (infra?.sites ?? []).filter((s) => (!f.client || s.client_id === f.client) && (!f.site || s.id === f.site)
    && mentions([s.name, s.address, s.client], f.q)) : [], [infra, f, on("sites")]);
  const placedGateways = useMemo(() => gateways.filter((g) => g.place), [gateways]);
  const drawnSites = useMemo(() => sites.filter((s) => s.boundary), [sites]);
  const lists = [...(on("meters") ? ["placed", "missing"] : []), ...(on("gateways") ? ["gateways"] : []), ...(on("sites") ? ["sites"] : [])];
  const shown = lists.includes(params.get("list") ?? "") ? params.get("list")! : lists[0];
  const showMissing = shown === "missing";
  const selected = on("meters") ? d?.meters.find((m) => m.meter_id === params.get("meter")) : undefined;
  const gateway = gateways.find((g) => g.gateway_ref === params.get("gateway"));
  const place = sites.find((s) => s.id === params.get("place"));
  const picked: Picked | null = selected ? { kind: "meter", id: selected.meter_id } : gateway ? { kind: "gateway", id: gateway.gateway_ref }
    : place ? { kind: "site", id: place.id } : null;
  const corners = useMemo(() => draft === null ? null : parseCorners(draft) ?? [], [draft]);
  const visibleMeters = useMemo(() => on("meters") ? placed : [], [placed, on("meters")]);

  function set(changes: Record<string, string>) {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) if (v) next.set(k, v); else next.delete(k);
    setParams(next, { replace: true });
  }

  function select(p: Picked | null) {
    setDraft(null);
    set({ meter: "", gateway: "", place: "", ...(p && { [p.kind === "site" ? "place" : p.kind]: p.id }) });
  }
  function toggle(l: Layer) {
    const next = LAYERS.filter((x) => (x === l ? !on(x) : on(x)));
    setDraft(null);
    set({ layers: next.length === 0 ? "none" : next.join() === "meters" ? "" : next.join(), list: !on(l) && l !== "meters" ? l : "" });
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
        <fieldset className="map-layers"><legend>{t("map.layers")}</legend>
          {LAYERS.map((l) => <label key={l} className="check"><input type="checkbox" checked={on(l)} onChange={() => toggle(l)} /> {t(`map.layer.${l}` as MessageKey)}</label>)}
        </fieldset>
        <div className="field-row">
          <Select label={t("clients.status")} value={f.state} onChange={(e) => set({ state: e.target.value })}
            options={[{ value: "", label: t("map.anyState") }, ...STATES.map((s) => ({ value: s, label: t(`state.${s}` as MessageKey) }))]} />
          <Select label={t("map.model")} value={f.model} onChange={(e) => set({ model: e.target.value })} options={options(d.meters, "model_id", "model", t("map.anyModel"))} />
          <Select label={t("map.customer")} value={f.client} onChange={(e) => set({ client: e.target.value, site: "" })} options={options(d.meters, "client_id", "client", t("map.anyCustomer"))} />
          <Select label={t("map.site")} value={f.site} onChange={(e) => set({ site: e.target.value })} options={options(ofClient, "site_id", "site", t("map.anySite"))} />
        </div>
        <label className="check"><input type="checkbox" checked={!!f.exceptions} onChange={(e) => set({ exceptions: e.target.checked ? "1" : "" })} /> {t("map.onlyExceptions")}</label>
        <div className="segmented" role="group" aria-label={t("map.lists")}>
          {lists.map((l) => <button key={l} type="button" aria-pressed={shown === l} className={shown === l ? "on" : ""} onClick={() => set({ list: l === "placed" ? "" : l })}>
            {l === "placed" ? t("map.placed", { n: placed.length }) : l === "missing" ? t("map.missing", { n: missing.length })
              : l === "gateways" ? t("map.gatewaysListed", { n: gateways.length }) : t("map.sitesListed", { n: sites.length })}</button>)}
        </div>
        {wanted && !infra && <Loading />}
        {shown === "gateways" && infra && (gateways.length === 0 ? <p className="muted">{t("map.noGateways")}</p> : (
          <ul className="map-list" aria-label={t("map.gatewaysListed", { n: gateways.length })}>{gateways.map((g) => (
            <li key={g.gateway_ref}><button type="button" aria-pressed={g === gateway} className={g === gateway ? "on" : ""} onClick={() => select({ kind: "gateway", id: g.gateway_ref })}>
              <span><strong>{g.place?.name ?? g.gateway_ref}</strong><span className="muted small">{g.last_received_at ? `${t("gateways.last")} ${formatAgo(g.last_received_at)}` : t("map.gatewaySilent")}</span></span>
              {!g.place && <span className="tag tag-warning">{t("location.none")}</span>}
            </button></li>))}</ul>))}
        {shown === "sites" && infra && (sites.length === 0 ? <p className="muted">{t("map.noSites")}</p> : (
          <ul className="map-list" aria-label={t("map.sitesListed", { n: sites.length })}>{sites.map((s) => (
            <li key={s.id}><button type="button" aria-pressed={s === place} className={s === place ? "on" : ""} onClick={() => select({ kind: "site", id: s.id })}>
              <span><strong>{s.name}</strong><span className="muted small">{s.client}</span></span>
              {!s.boundary && <span className="tag tag-muted">{t("map.noBoundary")}</span>}
            </button></li>))}</ul>))}
        {showMissing && missing.length > 0 && <p className="muted small">{t("map.missingHint")}</p>}
        {(shown === "placed" || showMissing) && (list.length === 0 ? <p className="muted">{t(showMissing ? "map.noneMissing" : "map.nonePlaced")}</p> : (
          <ul className="map-list" aria-label={t(showMissing ? "map.missing" : "map.placed", { n: list.length })}>{list.map((m) => (
            <li key={m.meter_id}>
              <button type="button" aria-pressed={m === selected} className={m === selected ? "on" : ""} onClick={() => select({ kind: "meter", id: m.meter_id })}>
                <span><strong>{m.meter_number ?? m.serial}</strong><span className="muted small">{m.client} · {m.site} · {m.measurement_point}</span></span>
                <StateTag state={m.communication_state} />
              </button>
            </li>))}</ul>
        ))}
      </section>
      <div className="map-area">
        <MeterMap meters={visibleMeters} gateways={placedGateways} sites={drawnSites} picked={picked} onSelect={select} baseMap={d.base_map}
          draft={corners} onCorner={(c) => setDraft((x) => [...(x ?? "").split("\n").filter((l) => l.trim()), cornerLine(c)].join("\n"))} />
        {!d.base_map && <div className="map-note"><Notice>{t("map.noBase")}</Notice></div>}
        <ul className="map-legend" aria-label={t("map.legend")}>
          {on("meters") && STATES.map((s) => <li key={s}><span className={`map-meter map-${s}`} aria-hidden="true"><span>{STATE_SYMBOL[s]}</span></span>{t(`state.${s}` as MessageKey)}</li>)}
          {on("meters") && <li><span className="map-meter map-flagged map-ring" aria-hidden="true" />{t("map.flagged")}</li>}
          {on("gateways") && <li><span className="map-gateway" aria-hidden="true" dangerouslySetInnerHTML={{ __html: GATEWAY_ICON }} />{t("map.layer.gateways")}</li>}
          {on("sites") && <li><span className="map-boundary-key" aria-hidden="true" />{t("map.layer.sites")}</li>}
        </ul>
        {selected && <MeterCard m={selected} onClose={() => select(null)} />}
        {!selected && gateway && <GatewayCard g={gateway} onClose={() => select(null)} />}
        {!selected && !gateway && place && <SiteCard key={place.id} s={place} draft={draft} setDraft={setDraft} onClose={() => select(null)}
          onSaved={() => { setDraft(null); loadInfra(); }} />}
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
