// What staff can do to a meter from its page: move it, record its removal, change its coordinates, open a job and
// export what it reported. The forms are those of the site layout, so both places follow the same rules.
import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { ApiError, api, call } from "../api/client";
import type { ExportKind, FreePosition, MeterOverview } from "../api/types";
import { useSession } from "../auth/session";
import { EMPTY_LOCATION, LocationFields, locationBody } from "../components/Location";
import { Button, ErrorNotice, Field, Loading, Notice, Select } from "../components/ui";
import { dayKey, toIso } from "../format";
import { t, type MessageKey } from "../i18n";
import { Actions, LocationForm, RemoveForm, type MeterFormProps } from "./SiteLayout";

type Open = "move" | "remove" | "location" | "export";

export function MeterActions({ o, onChanged }: { o: MeterOverview; onChanged: () => void }) {
  const { me, can } = useSession();
  const [open, setOpen] = useState<Open | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const m = o.meter, i = o.installation;
  const manage = !!i && can("installation.manage");
  const show = (x: Open) => { setOpen(open === x ? null : x); setDone(null); setError(null); };

  async function run(e: FormEvent, work: () => Promise<unknown>, message: string) {
    e.preventDefault();
    setError(null); setBusy(true);
    try { await work(); setOpen(null); setDone(message); onChanged(); } catch (err) { setError(err); } finally { setBusy(false); }
  }
  const props: Omit<MeterFormProps, "point" | "inst"> = { tz: me?.organization.time_zone, busy, onCancel: () => setOpen(null), run };
  const inst = i && { id: i.installation_id, meter_number: m.meter_number, serial: m.serial, location: i.location ?? null };
  const button = (x: Open, label: string) => <Button aria-expanded={open === x} onClick={() => show(x)}>{label}</Button>;
  return (
    <>
      <div className="row portal-actions" role="group" aria-label={t("portal.actions")}>
        {manage && button("move", t("portal.move"))}
        {manage && button("remove", t("portal.remove"))}
        {manage && button("location", t(i.location ? "location.change" : "location.add"))}
        {manage && <Link className="btn" to={`/field-jobs/new?for_meter=${m.id}`}>{t("jobs.new")}</Link>}
        {button("export", t("portal.export"))}
      </div>
      {done && <Notice kind="success">{done}</Notice>}
      {open && (
        <div className="form-card boxed">
          <ErrorNotice error={error} />
          {open === "move" && inst && <MoveForm {...props} point={{ name: i.measurement_point }} inst={inst} meterId={m.id} />}
          {open === "remove" && inst && <RemoveForm {...props} point={{ name: i.measurement_point }} inst={inst} />}
          {open === "location" && inst && <LocationForm {...props} point={{ name: i.measurement_point }} inst={inst} />}
          {open === "export" && <ExportForm meterId={m.id} onCancel={() => setOpen(null)} />}
        </div>
      )}
    </>
  );
}

function MoveForm({ point, inst, meterId, busy, onCancel, run }: MeterFormProps & { meterId: string }) {
  const meter = inst.meter_number ?? inst.serial;
  const [q, setQ] = useState("");
  const [spots, setSpots] = useState<FreePosition[] | null>(null);
  const [f, setF] = useState({ removed: "", installed: "", reason: "", to: "" });
  const [place, setPlace] = useState(EMPTY_LOCATION);
  const placed = !!(place.latitude || place.longitude);
  useEffect(() => {
    let current = true;
    call<{ positions: FreePosition[] }>(api.GET("/api/free-positions", { params: { query: q ? { q } : {} } }))
      .then((r) => current && setSpots(r.positions), () => current && setSpots([]));
    return () => { current = false; };
  }, [q]);
  const chosen = spots?.find((s) => s.position_id === f.to);
  return (
    <form aria-label={t("portal.moveOf", { meter })} onSubmit={(e) => run(e, () => call(api.POST("/api/meters/{meter_id}/move", {
      params: { path: { meter_id: meterId } }, body: { removed_at: toIso(f.removed), removal_reason: f.reason, meter_position_id: f.to,
        installed_at: toIso(f.installed), location: placed ? locationBody(place) : undefined } })),
      t("portal.moved", { meter, client: chosen?.client ?? "", point: chosen?.point ?? "" }))}>
      <h2>{t("portal.moveOf", { meter })}</h2>
      <p className="muted small">{t("portal.moveHint", { point: point.name })}</p>
      <div className="field-row">
        <Field label={t("layout.removedAt")} type="datetime-local" required value={f.removed} onChange={(e) => setF({ ...f, removed: e.target.value })} />
        <Field label={t("layout.removalReason")} required value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} />
      </div>
      <Field label={t("portal.findPlace")} type="search" value={q} hint={t("portal.findPlaceHint")} onChange={(e) => { setQ(e.target.value); setF({ ...f, to: "" }); }} />
      {spots === null ? <Loading /> : spots.length === 0 ? <p className="muted">{t("portal.noPlace")}</p> : (
        <Select label={t("portal.newPlace")} required value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })}
          options={[{ value: "", label: t("layout.choose") }, ...spots.map((s) => ({ value: s.position_id,
            label: `${s.client} · ${s.site} · ${s.point}${s.channel === "primary" ? "" : ` (${s.channel})`}` }))]} />)}
      <Field label={t("layout.installedAt")} type="datetime-local" required min={f.removed || undefined} value={f.installed}
        onChange={(e) => setF({ ...f, installed: e.target.value })} />
      <fieldset className="plain-fieldset"><legend>{t("portal.newCoordinates")}</legend>
        <LocationFields value={place} onChange={setPlace} required={placed} />
        {!placed && <p className="muted small">{t("location.later")}</p>}
      </fieldset>
      <Actions busy={busy} onCancel={onCancel} label={t("portal.move")} />
    </form>
  );
}

const KINDS: ExportKind[] = ["readings", "daily-usage", "measurements", "messages"];

function ExportForm({ meterId, onCancel }: { meterId: string; onCancel: () => void }) {
  const { me } = useSession();
  const today = dayKey(new Date().toISOString(), me?.organization.time_zone);
  const [f, setF] = useState({ kind: "readings" as ExportKind, last: today,
    first: new Date(Date.parse(`${today}T00:00:00Z`) - 29 * 86400000).toISOString().slice(0, 10) });
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  // Fetched rather than linked, so that a refusal is explained here instead of being saved as a file.
  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null); setBusy(true);
    try {
      const r = await globalThis.fetch(`/api/meters/${meterId}/export?${new URLSearchParams(f)}`, { credentials: "same-origin" })
        .catch(() => { throw new ApiError(0, "network"); });
      if (!r.ok) throw new ApiError(r.status, (await r.json().catch(() => ({}))).error ?? "generic");
      const url = URL.createObjectURL(await r.blob());
      const a = Object.assign(document.createElement("a"), { href: url,
        download: /filename="([^"]+)"/.exec(r.headers.get("content-disposition") ?? "")?.[1] ?? `${f.kind}.csv` });
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (err) { setError(err); } finally { setBusy(false); }
  }
  return (
    <form aria-label={t("portal.export")} onSubmit={submit}>
      <h2>{t("portal.export")}</h2>
      <ErrorNotice error={error} />
      <div className="field-row">
        <Select label={t("portal.exportWhat")} value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value as ExportKind })}
          options={KINDS.map((k) => ({ value: k, label: t(`portal.export.${k}` as MessageKey) }))} />
        <Field label={t("consumption.first")} type="date" required max={f.last} value={f.first} onChange={(e) => setF({ ...f, first: e.target.value })} />
        <Field label={t("consumption.last")} type="date" required max={today} value={f.last} onChange={(e) => setF({ ...f, last: e.target.value })} />
      </div>
      <p className="muted small">{t("portal.exportHint")}</p>
      <Actions busy={busy} onCancel={onCancel} label={t("portal.download")} />
    </form>
  );
}
