// Where a gateway is installed (N4, D-84): the organization's own name for it and its coordinates, with every
// earlier place kept. A gateway's place is its own record and says nothing about where a meter is.
import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, call } from "../api/client";
import type { GatewayDetail } from "../api/types";
import { useSession } from "../auth/session";
import { formatDate } from "../format";
import { t } from "../i18n";
import { EMPTY_LOCATION, LocationFields, locationBody, locationSource } from "./Location";
import { Button, ErrorNotice, Field } from "./ui";

export function GatewayPlace({ gateway: g, onSaved }: { gateway: GatewayDetail; onSaved: () => void }) {
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const [open, setOpen] = useState(false);
  const captured = (p: NonNullable<GatewayDetail["place"]>) =>
    t("location.captured", { source: locationSource(p), who: p.captured_by, at: formatDate(p.captured_at, tz) });
  return (
    <section aria-label={t("gateways.place")}>
      <h2>{t("gateways.place")}</h2>
      {g.place ? (
        <p>{g.place.latitude}, {g.place.longitude} <span className="muted small">{captured(g.place)}</span>{" "}
          <Link to={`/map?layers=gateways&gateway=${encodeURIComponent(g.gateway_ref)}`}>{t("map.show")}</Link></p>
      ) : <p className="muted">{t("gateways.noPlace")}</p>}
      {g.earlier_places.length > 0 && (
        <details><summary>{t("gateways.earlier", { n: g.earlier_places.length })}</summary>
          <ul className="plain">{g.earlier_places.map((p) => <li key={p.id}>{p.name && <strong>{p.name} </strong>}{p.latitude}, {p.longitude}{" "}
            <span className="muted small">{captured(p)}</span></li>)}</ul>
        </details>
      )}
      {can("integration.manage") && !open && <p><Button onClick={() => setOpen(true)}>{t(g.place ? "location.change" : "gateways.addPlace")}</Button></p>}
      {open && <PlaceForm gateway={g} onCancel={() => setOpen(false)} onSaved={() => { setOpen(false); onSaved(); }} />}
    </section>
  );
}

function PlaceForm({ gateway: g, onCancel, onSaved }: { gateway: GatewayDetail; onCancel: () => void; onSaved: () => void }) {
  const [name, setName] = useState(g.place?.name ?? "");
  const [place, setPlace] = useState(EMPTY_LOCATION);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function save(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      await call(api.POST("/api/gateways/{gateway_ref}/place", { params: { path: { gateway_ref: g.gateway_ref } },
        body: { ...locationBody(place), name: name.trim() || undefined, reason: g.place ? reason : undefined } }));
      onSaved();
    } catch (x) { setError(x); setBusy(false); }
  }

  return (
    <form className="form-card" aria-label={t("gateways.place")} onSubmit={save}>
      <ErrorNotice error={error} />
      <Field label={t("gateways.name")} hint={t("gateways.nameHint")} maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />
      <LocationFields value={place} onChange={setPlace} required hint={t("gateways.placeHint")} />
      {g.place && <Field label={t("location.reason")} required minLength={3} value={reason} onChange={(e) => setReason(e.target.value)} />}
      <div className="row"><Button type="submit" variant="primary" disabled={busy}>{t("common.save")}</Button>
        <Button onClick={onCancel}>{t("common.cancel")}</Button></div>
    </form>
  );
}
