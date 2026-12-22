// The map itself (N3): Leaflet draws it, supercluster groups meters that are close together. A marker shows the
// communication state by symbol as well as colour, and a ring when the meter has open exceptions. The list
// beside the map offers the same meters to keyboards and screen readers.
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { useEffect, useMemo, useRef } from "react";
import Supercluster from "supercluster";
import type { BaseMap, CommState, MapMeter } from "../api/types";
import { t, type MessageKey } from "../i18n";

export const STATE_SYMBOL: Record<CommState, string> = { online: "✓", delayed: "◷", offline: "✕", unknown: "?" };
const WORST: CommState[] = ["offline", "delayed", "unknown", "online"];
const CLUSTER_MAX_ZOOM = 17;

type Props = { meterId: string };
type Totals = { exceptions: number } & Record<CommState, number>;

const position = (m: MapMeter): [number, number] => [Number(m.location!.latitude), Number(m.location!.longitude)];
const stateText = (s: CommState) => t(`state.${s}` as MessageKey);

/** Meters recorded at exactly the same place (a bank of meters) are fanned out, so each can be picked. */
function fanOffsets(meters: MapMeter[]): Map<string, [number, number]> {
  const groups = new Map<string, MapMeter[]>();
  for (const m of meters) groups.set(position(m).join(), [...(groups.get(position(m).join()) ?? []), m]);
  const out = new Map<string, [number, number]>();
  for (const g of groups.values()) {
    if (g.length < 2) continue;
    const radius = Math.max(20, (g.length * 30) / (2 * Math.PI));
    g.forEach((m, i) => { const a = (2 * Math.PI * i) / g.length; out.set(m.meter_id, [Math.cos(a) * radius, Math.sin(a) * radius]); });
  }
  return out;
}

export function MeterMap({ meters, selected, onSelect, baseMap }: {
  meters: MapMeter[]; selected: string | null; onSelect: (meterId: string) => void; baseMap: BaseMap | null }) {
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const markers = useRef<L.LayerGroup | null>(null);
  const pick = useRef(onSelect);
  pick.current = onSelect;
  const byId = useMemo(() => new Map(meters.map((m) => [m.meter_id, m])), [meters]);
  const fan = useMemo(() => fanOffsets(meters), [meters]);
  const index = useMemo(() => {
    const zero = (): Totals => ({ exceptions: 0, online: 0, delayed: 0, offline: 0, unknown: 0 });
    return new Supercluster<Props, Totals>({ radius: 50, maxZoom: CLUSTER_MAX_ZOOM,
      map: ({ meterId }) => { const m = byId.get(meterId)!; const x = zero(); x[m.communication_state] = 1; x.exceptions = m.open_exceptions ? 1 : 0; return x; },
      reduce: (a, b) => { for (const k of Object.keys(b) as (keyof Totals)[]) a[k] += b[k]; },
    }).load(meters.map((m) => { const [lat, lon] = position(m);
      return { type: "Feature", properties: { meterId: m.meter_id }, geometry: { type: "Point", coordinates: [lon, lat] } }; }));
  }, [meters, byId]);

  useEffect(() => {
    const m = L.map(box.current!, { center: [0, 0], zoom: 2, maxZoom: baseMap?.max_zoom ?? 19, worldCopyJump: true });
    m.attributionControl.setPrefix(false);
    if (baseMap) L.tileLayer(baseMap.tile_url, { attribution: baseMap.attribution, maxZoom: baseMap.max_zoom,
      referrerPolicy: "strict-origin-when-cross-origin" }).addTo(m);    // providers ask to know the site, not the page
    L.control.scale({ imperial: false }).addTo(m);
    markers.current = L.layerGroup().addTo(m);
    map.current = m;
    const resized = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => m.invalidateSize());
    resized?.observe(box.current!);
    return () => { resized?.disconnect(); m.remove(); map.current = null; };
  }, [baseMap]);

  // Show all the meters that match whenever the matching set changes.
  useEffect(() => {
    if (map.current && meters.length) map.current.fitBounds(L.latLngBounds(meters.map(position)), { paddingTopLeft: [40, 40], paddingBottomRight: [40, 110], maxZoom: 16, animate: false });
  }, [meters, baseMap]);

  // Bring a meter picked in the list into view.
  useEffect(() => {
    const m = selected ? byId.get(selected) : undefined;
    if (!map.current || !m) return;
    const at = position(m);
    if (map.current.getZoom() <= CLUSTER_MAX_ZOOM || !map.current.getBounds().contains(at))
      map.current.setView(at, Math.max(map.current.getZoom(), CLUSTER_MAX_ZOOM + 1), { animate: false });
  }, [selected, byId, baseMap]);

  useEffect(() => {
    const m = map.current, layer = markers.current;
    if (!m || !layer) return;
    const draw = () => {
      layer.clearLayers();
      const b = m.getBounds().pad(0.2);
      for (const f of index.getClusters([b.getWest(), b.getSouth(), b.getEast(), b.getNorth()], Math.round(m.getZoom()))) {
        const [lon, lat] = f.geometry.coordinates;
        const p = f.properties;
        if ("cluster" in p && p.cluster) {
          const worst = WORST.find((s) => p[s] > 0) ?? "unknown";
          const name = [t("map.cluster", { n: p.point_count }), ...WORST.filter((s) => p[s] > 0).map((s) => `${p[s]} ${stateText(s).toLowerCase()}`)].join(", ");
          const size = p.point_count < 10 ? 36 : p.point_count < 100 ? 44 : 52;
          L.marker([lat, lon], { title: name, alt: name, icon: L.divIcon({ className: `map-cluster map-${worst}${p.exceptions ? " map-flagged" : ""}`,
            html: `<span>${p.point_count_abbreviated}</span>`, iconSize: [size, size] }) })
            .on("click", () => m.setView([lat, lon], Math.min(index.getClusterExpansionZoom(p.cluster_id), m.getMaxZoom()))).addTo(layer);
        } else {
          const meter = byId.get((p as Props).meterId)!;
          const [dx, dy] = fan.get(meter.meter_id) ?? [0, 0];
          const on = meter.meter_id === selected;
          const name = `${meter.meter_number ?? meter.serial}, ${stateText(meter.communication_state)}${meter.open_exceptions ? `, ${t("map.openExceptions", { n: meter.open_exceptions })}` : ""}`;
          L.marker([lat, lon], { title: name, alt: name, zIndexOffset: on ? 1000 : 0, icon: L.divIcon({
            className: `map-meter map-${meter.communication_state}${meter.open_exceptions ? " map-flagged" : ""}${on ? " map-selected" : ""}`,
            html: `<span>${STATE_SYMBOL[meter.communication_state]}</span>`, iconSize: [28, 28], iconAnchor: [14 - dx, 14 - dy] }) })
            .on("click", () => pick.current(meter.meter_id)).addTo(layer);
        }
      }
    };
    draw();
    m.on("moveend", draw);
    return () => { m.off("moveend", draw); };
  }, [index, byId, fan, selected, baseMap]);

  return <div ref={box} className="map-canvas" role="region" aria-label={t("map.title")} />;
}
