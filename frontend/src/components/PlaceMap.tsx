// A small map with one place on it, for the meter's page. The map library is loaded only when it is shown.
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { useEffect, useRef } from "react";
import type { BaseMap, CommState } from "../api/types";
import { STATE_SYMBOL } from "./MeterMap";

export default function PlaceMap({ latitude, longitude, state, label, baseMap }: {
  latitude: string; longitude: string; state: CommState; label: string; baseMap: BaseMap | null }) {
  const box = useRef<HTMLDivElement>(null);
  const [tiles, credit, zoom] = [baseMap?.tile_url, baseMap?.attribution, baseMap?.max_zoom ?? 19];
  useEffect(() => {
    const at: [number, number] = [Number(latitude), Number(longitude)];
    const m = L.map(box.current!, { center: at, zoom: Math.min(16, zoom), maxZoom: zoom, scrollWheelZoom: false });
    m.attributionControl.setPrefix(false);
    if (tiles) L.tileLayer(tiles, { attribution: credit, maxZoom: zoom, referrerPolicy: "strict-origin-when-cross-origin" }).addTo(m);
    L.control.scale({ imperial: false }).addTo(m);
    L.marker(at, { title: label, alt: label, keyboard: false, icon: L.divIcon({ className: `map-meter map-${state}`,
      html: `<span>${STATE_SYMBOL[state]}</span>`, iconSize: [28, 28] }) }).addTo(m);
    return () => { m.remove(); };
  }, [latitude, longitude, state, label, tiles, credit, zoom]);
  return <div className="place-map"><div ref={box} className="map-canvas" /></div>;
}
