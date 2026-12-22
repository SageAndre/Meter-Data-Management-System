// What the map shows about a gateway or a site once picked (N4), and the form to draw a site's boundary.
import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, call } from "../api/client";
import type { Corner, MapGateway, MapSite } from "../api/types";
import { useSession } from "../auth/session";
import { formatAgo } from "../format";
import { t } from "../i18n";
import { locationSource } from "./Location";
import { Button, ErrorNotice } from "./ui";

export function GatewayCard({ g, onClose }: { g: MapGateway; onClose: () => void }) {
  const { can } = useSession();
  const to = `/gateways/${encodeURIComponent(g.gateway_ref)}`;
  return (
    <aside className="map-card" aria-label={g.place?.name ?? g.gateway_ref}>
      <div className="pane-head">
        <div><h2>{g.place?.name ?? g.gateway_ref}</h2><p className="muted small">{t("gateways.ref")} · <span className="mono">{g.gateway_ref}</span></p></div>
        <button type="button" className="linklike close-link" aria-label={t("common.close")} onClick={onClose}>×</button>
      </div>
      <dl className="facts">
        <div className="fact"><dt>{t("gateways.last")}</dt><dd>{g.last_received_at ? formatAgo(g.last_received_at) : t("map.gatewaySilent")}</dd></div>
        <div className="fact"><dt>{t("map.metersHeard")}</dt><dd>{g.meters}</dd></div>
        <div className="fact"><dt>{t("map.location")}</dt><dd>{g.place ? <>{g.place.latitude}, {g.place.longitude}
          <div className="muted small">{locationSource(g.place)}</div></>
          : <><span className="tag tag-warning">{t("location.none")}</span>{can("integration.manage") && <> <Link to={to}>{t("gateways.addPlace")}</Link></>}</>}</dd></div>
      </dl>
      <Link className="btn btn-primary" to={to}>{t("map.openGateway")}</Link>
    </aside>
  );
}

/** Corners typed one per line as "latitude, longitude"; null when a line can't be read. */
export function parseCorners(text: string): Corner[] | null {
  const lines = text.split("\n").map((l) => l.trim()).filter(Boolean);
  const out = lines.map((l) => l.split(/[\s,;]+/).map(Number));
  return out.every((c) => c.length === 2 && Math.abs(c[0]) <= 90 && Math.abs(c[1]) <= 180) ? (out as Corner[]) : null;
}
export const cornerLine = ([lat, lon]: Corner) => `${lat.toFixed(6)}, ${lon.toFixed(6)}`;

/** `draft` is the text of the corners being drawn: clicks on the map add lines to it, and it can be typed. */
export function SiteCard({ s, draft, setDraft, onClose, onSaved }: { s: MapSite; draft: string | null; setDraft: (d: string | null) => void;
  onClose: () => void; onSaved: () => void }) {
  const { can } = useSession();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const corners = draft === null ? null : parseCorners(draft);
  const typed = !!draft?.trim();

  async function save(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      await call(api.PATCH("/api/sites/{site_id}", { params: { path: { site_id: s.id } }, body: { boundary: typed ? corners : null } }));
      onSaved();
    } catch (x) { setError(x); } finally { setBusy(false); }
  }

  return (
    <aside className="map-card" aria-label={s.name}>
      <div className="pane-head">
        <div><h2>{s.name}</h2><p className="muted small">{t("map.site")}{s.address && <> · {s.address}</>}</p></div>
        <button type="button" className="linklike close-link" aria-label={t("common.close")} onClick={onClose}>×</button>
      </div>
      {draft === null ? <>
        <dl className="facts">
          <div className="fact"><dt>{t("map.customer")}</dt><dd><Link to={`/clients/${s.client_id}`}>{s.client}</Link></dd></div>
          <div className="fact"><dt>{t("map.siteMeters")}</dt><dd>{s.meters}</dd></div>
          <div className="fact"><dt>{t("map.boundary")}</dt><dd>{s.boundary ? t("map.corners", { n: s.boundary.length }) : t("map.noBoundary")}</dd></div>
        </dl>
        <div className="row">
          <Link className="btn btn-primary" to={`/clients/${s.client_id}/sites/${s.id}`}>{t("map.openSite")}</Link>
          {can("client.manage") && <Button onClick={() => setDraft((s.boundary ?? []).map(cornerLine).join("\n"))}>{t(s.boundary ? "map.changeBoundary" : "map.drawBoundary")}</Button>}
        </div>
      </> : (
        <form aria-label={t("map.drawBoundary")} onSubmit={save}>
          <p>{t("map.drawHint")}</p>
          <ErrorNotice error={error} />
          <div className="field"><label htmlFor="site-corners">{t("map.cornersLabel")}</label>
            <textarea id="site-corners" className="mono" rows={6} value={draft} onChange={(e) => setDraft(e.target.value)} />
            <span className="hint">{!typed ? t(s.boundary ? "map.boundaryRemoved" : "map.cornersNeeded") : !corners ? t("map.cornersUnread") : corners.length < 3 ? t("map.cornersNeeded") : t("map.corners", { n: corners.length })}</span></div>
          <div className="row">
            <Button type="submit" variant="primary" disabled={busy || (typed ? !corners || corners.length < 3 : !s.boundary)}>{t("common.save")}</Button>
            <Button onClick={() => setDraft(draft.trimEnd().split("\n").slice(0, -1).join("\n"))} disabled={!typed}>{t("map.undoCorner")}</Button>
            <Button onClick={() => setDraft(null)}>{t("common.cancel")}</Button>
          </div>
        </form>
      )}
    </aside>
  );
}
