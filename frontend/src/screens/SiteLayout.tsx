// A5: a site's metering layout. Measurement points as a feeds tree at a chosen time, the meter at each
// position, and the forms to add points and feeds and to install, remove or correct meters. The database
// enforces every rule (no loops, one meter per position, custody, corrections supersede); this screen
// explains its refusals in plain words.
import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { Link, useParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { InstallableMeter, LayoutInstallation, LayoutPoint, LayoutPosition, LayoutRelationship, SiteLayout as Layout } from "../api/types";
import { useSession } from "../auth/session";
import { Button, ErrorNotice, Field, Loading, Select } from "../components/ui";
import { CloseDetail, Crumbs, useKeepQuery } from "../components/workspace";
import { EMPTY_LOCATION, LocationFields, locationBody, locationSource } from "../components/Location";
import { formatDate, formatInstant, localInput, toIso } from "../format";
import { t } from "../i18n";

type Action =
  | { kind: "site" } | { kind: "point" } | { kind: "feed"; downstream?: string } | { kind: "endFeed"; rel: LayoutRelationship }
  | { kind: "install"; point: LayoutPoint; position: LayoutPosition }
  | { kind: "remove"; point: LayoutPoint; inst: LayoutInstallation }
  | { kind: "correct"; point: LayoutPoint; inst: LayoutInstallation }
  | { kind: "location"; point: LayoutPoint; inst: LayoutInstallation };

export function SiteLayout() {
  const { id, siteId } = useParams();
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const [at, setAt] = useState("");
  const [d, setD] = useState<Layout | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [version, setVersion] = useState(0);
  const [action, setAction] = useState<Action | null>(null);
  const [done, setDone] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    setError(null);
    call<Layout>(api.GET("/api/sites/{site_id}", { params: { path: { site_id: siteId! }, query: at ? { at: toIso(at) } : {} } }))
      .then((x) => current && setD(x), (e) => current && setError(e));
    return () => { current = false; };
  }, [siteId, at, version]);

  function finished(message: string) {
    setAction(null);
    setDone(message);
    setVersion((v) => v + 1);
  }

  const back = `/clients/${id}`;
  if (error && !d) return <><div className="pane-head"><span /><CloseDetail to={back} /></div><ErrorNotice error={error} /></>;
  if (!d) return <Loading />;
  const manage = can("client.manage");
  const install = can("installation.manage");
  const owner = d.clients.find((c) => c.current);
  const form = (a: Action) => <ActionForm action={a} layout={d} tz={tz} onCancel={() => setAction(null)} onDone={finished} />;

  return (
    <article aria-label={d.site.name}>
      <Crumbs path={[{ label: t("nav.customers"), to: "/clients" },
        { label: (d.clients.find((c) => c.client_id === id) ?? owner)?.client, to: back }, { label: d.site.name }]} />
      <div className="pane-head">
        <div>
          <h1>{d.site.name}</h1>
          <p className="muted">{d.site.address ?? t("layout.noAddress")}
            {owner && <> · {t("layout.heldBy", { client: owner.client, at: formatDate(owner.since, tz) })}</>}</p>
        </div>
        <CloseDetail to={back} />
      </div>
      {done && <p className="notice notice-success" role="status">{done}</p>}

      <div className="filters">
        <Field label={t("layout.at")} type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)}
          hint={at ? t("layout.atPast") : t("layout.atNow")} />
        {at && <Button onClick={() => setAt("")}>{t("layout.showNow")}</Button>}
        {manage && <Button onClick={() => setAction({ kind: "site" })}>{t("layout.editSite")}</Button>}
      </div>
      {action?.kind === "site" && form(action)}

      <section aria-label={t("layout.points")}>
        <div className="row"><h2>{t("layout.points")}</h2>
          {manage && <Button onClick={() => setAction({ kind: "point" })}>{t("layout.addPoint")}</Button>}
          {manage && d.points.length > 1 && <Button onClick={() => setAction({ kind: "feed" })}>{t("layout.addFeed")}</Button>}
        </div>
        {action?.kind === "point" && form(action)}
        {action?.kind === "feed" && form(action)}
        {d.points.length === 0 ? <p className="muted">{t("layout.noPoints")}</p> : (
          <Tree layout={d} render={(p, depth) => (
            <PointRow key={p.id} point={p} depth={depth} layout={d} tz={tz} clientId={id!}
              actions={install && !at ? setAction : undefined}>
              {action && "point" in action && action.point.id === p.id && form(action)}
            </PointRow>
          )} />
        )}
        <p className="muted small">{t("layout.treeExplain")}</p>
      </section>

      <section aria-label={t("layout.feeds")}>
        <h2>{t("layout.feeds")}</h2>
        {d.relationships.length === 0 ? <p className="muted">{t("layout.noFeeds")}</p> : (
          <table className="data" aria-label={t("layout.feeds")}>
            <thead><tr><th>{t("layout.upstream")}</th><th>{t("layout.downstream")}</th><th>{t("layout.since")}</th>
              <th>{t("layout.basis")}</th><th /></tr></thead>
            <tbody>{d.relationships.map((r) => (
              <tr key={r.id}>
                <td>{r.upstream}{r.upstream_elsewhere && <span className="muted"> ({t("layout.elsewhere")})</span>}</td>
                <td>{r.downstream}{r.downstream_elsewhere && <span className="muted"> ({t("layout.elsewhere")})</span>}
                  {r.relationship === "partial" && <> <span className="tag tag-muted">{t("layout.partial")}</span></>}
                  {r.cycle_exception_ref && <> <span className="tag tag-warning">{t("layout.documentedLoop")}</span></>}</td>
                <td>{formatDate(r.since, tz)}{r.until && <> – {formatDate(r.until, tz)}</>}</td>
                <td>{r.basis.replace(/_/g, " ")}{r.basis_reference && <span className="muted"> · {r.basis_reference}</span>}</td>
                <td>{manage && !at && !r.until && <Button onClick={() => setAction({ kind: "endFeed", rel: r })}>{t("layout.endFeed")}</Button>}</td>
              </tr>))}</tbody>
          </table>
        )}
        {action?.kind === "endFeed" && form(action)}
      </section>

      <section aria-label={t("layout.history")}>
        <h2>{t("layout.history")}</h2>
        <History layout={d} tz={tz} />
      </section>

      {d.clients.length > 1 && (
        <section aria-label={t("layout.clients")}>
          <h2>{t("layout.clients")}</h2>
          <ul className="plain">{d.clients.map((c) => (
            <li key={c.id}><strong>{c.client}</strong> <span className="muted">
              {formatDate(c.since, tz)} – {c.until ? formatDate(c.until, tz) : t("layout.now")}</span></li>))}</ul>
        </section>
      )}
    </article>
  );
}

/** The points of this site as a feeds tree: a point with no feeder on this site is a root. */
function Tree({ layout, render }: { layout: Layout; render: (p: LayoutPoint, depth: number) => ReactNode }) {
  const rows = useMemo(() => {
    const byId = new Map(layout.points.map((p) => [p.id, p]));
    const kids = new Map<string, string[]>();
    const fed = new Set<string>();
    for (const r of layout.relationships) {
      if (byId.has(r.upstream_point_id) && byId.has(r.downstream_point_id)) {
        kids.set(r.upstream_point_id, [...(kids.get(r.upstream_point_id) ?? []), r.downstream_point_id]);
        fed.add(r.downstream_point_id);
      }
    }
    const out: [LayoutPoint, number][] = [];
    const seen = new Set<string>();
    const walk = (pid: string, depth: number, path: Set<string>) => {
      if (path.has(pid)) return;                       // a documented loop: show each point once on this path
      seen.add(pid);
      out.push([byId.get(pid)!, depth]);
      const next = new Set(path).add(pid);
      for (const k of (kids.get(pid) ?? []).sort((a, b) => byId.get(a)!.name.localeCompare(byId.get(b)!.name))) walk(k, depth + 1, next);
    };
    for (const p of layout.points) if (!fed.has(p.id)) walk(p.id, 0, new Set());
    for (const p of layout.points) if (!seen.has(p.id)) walk(p.id, 0, new Set());
    return out;
  }, [layout]);
  return <ul className="tree" aria-label={t("layout.tree")}>{rows.map(([p, depth]) => render(p, depth))}</ul>;
}

function installedText(i: LayoutInstallation, tz?: string): string {
  return i.installed_earliest === i.installed_latest
    ? t("layout.installedOn", { at: formatInstant(i.installed_earliest, tz) })
    : t("layout.installedBetween", { from: formatInstant(i.installed_earliest, tz), to: formatInstant(i.installed_latest, tz) });
}

function PointRow({ point, depth, layout, tz, clientId, actions, children }: {
  point: LayoutPoint; depth: number; layout: Layout; tz?: string; clientId: string;
  actions?: (a: Action) => void; children?: ReactNode }) {
  const keep = useKeepQuery();
  const from = layout.relationships.filter((r) => r.downstream_point_id === point.id && r.upstream_elsewhere);
  const to = layout.relationships.filter((r) => r.upstream_point_id === point.id && r.downstream_elsewhere);
  return (
    <li style={{ paddingLeft: `${depth * 1.5}rem` }} aria-label={point.name}>
      <div className="tree-row">
        <div>
          {depth > 0 && <span className="muted" aria-hidden="true">└ </span>}
          <strong>{point.name}</strong> <span className="tag tag-muted">{point.purpose.replace(/_/g, " ")}</span>
          {point.is_third_party && <> <span className="tag">{t("layout.thirdParty")}</span></>}
          {from.map((r) => <span key={r.id} className="muted small"> · {t("layout.fedFrom", { name: r.upstream })}</span>)}
          {to.map((r) => <span key={r.id} className="muted small"> · {t("layout.feedsElsewhere", { name: r.downstream })}</span>)}
          <span className="small"> · <Link to={keep(`/clients/${clientId}/sites/${layout.site.id}/points/${point.id}`)}>{t("layout.figures")}</Link></span>
        </div>
        {point.positions.map((pos) => {
          const i = pos.installation;
          return (
            <div key={pos.id} className="tree-meter">
              <span>
                {pos.channel !== "primary" && <span className="muted">{pos.channel}: </span>}
                {i ? <>
                  <Link to={keep(`/clients/${clientId}/meters/${i.meter_id}`)}>{i.meter_number ?? i.serial}</Link>
                  <span className="muted small"> · {installedText(i, tz)}</span>
                  {!i.definitely_there && <> <span className="tag tag-warning">{t("layout.uncertain")}</span></>}
                  {i.removed_earliest && <span className="muted small"> · {t("layout.removedOn", { at: formatInstant(i.removed_earliest, tz) })}</span>}
                  <span className="small"> · {i.location
                    ? <span title={locationSource(i.location)}>{i.location.latitude}, {i.location.longitude}</span>
                    : <span className="tag tag-warning">{t("location.none")}</span>}</span>
                </> : <span className="muted">{t("layout.noMeter")}</span>}
              </span>
              {actions && <span className="tree-actions">
                {i && !i.removed_earliest && <Button onClick={() => actions({ kind: "remove", point, inst: i })}>{t("layout.remove")}</Button>}
                {i && <Button onClick={() => actions({ kind: "location", point, inst: i })}>{t(i.location ? "location.change" : "location.add")}</Button>}
                {i && <Button onClick={() => actions({ kind: "correct", point, inst: i })}>{t("layout.correct")}</Button>}
                {!i && <Button variant="primary" onClick={() => actions({ kind: "install", point, position: pos })}>{t("layout.install")}</Button>}
              </span>}
            </div>
          );
        })}
      </div>
      {children}
    </li>
  );
}

function History({ layout, tz }: { layout: Layout; tz?: string }) {
  const rows = layout.points.flatMap((p) => p.positions.flatMap((pos) => pos.history.map((h) => ({ p, pos, h }))))
    .sort((a, b) => b.h.installed_earliest.localeCompare(a.h.installed_earliest));
  if (rows.length === 0) return <p className="muted">{t("layout.noHistory")}</p>;
  return (
    <table className="data" aria-label={t("layout.history")}>
      <thead><tr><th>{t("layout.point")}</th><th>{t("clients.meter")}</th><th>{t("layout.installed")}</th><th>{t("layout.removed")}</th></tr></thead>
      <tbody>{rows.map(({ p, pos, h }) => (
        <tr key={h.id}>
          <td>{p.name}{pos.channel !== "primary" && <span className="muted"> · {pos.channel}</span>}</td>
          <td>{h.meter_number ?? h.serial}{h.corrects_id && <> <span className="tag tag-muted">{t("layout.corrected")}</span></>}</td>
          <td>{installedText(h, tz)}{h.reported_installed && <div className="muted small">{t("layout.reported", { text: h.reported_installed })}</div>}</td>
          <td>{h.removed_earliest ? <>{formatInstant(h.removed_earliest, tz)}
            {h.removed_latest !== h.removed_earliest && <> – {formatInstant(h.removed_latest, tz)}</>}
            {h.removal_reason && <div className="muted small">{h.removal_reason}</div>}</> : <span className="muted">{t("layout.stillThere")}</span>}</td>
        </tr>))}</tbody>
    </table>
  );
}

// -- forms -------------------------------------------------------------------------------------------------

function ActionForm({ action, layout, tz, onCancel, onDone }: {
  action: Action; layout: Layout; tz?: string; onCancel: () => void; onDone: (message: string) => void }) {
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function run(e: FormEvent, work: () => Promise<unknown>, message: string) {
    e.preventDefault();
    setError(null); setBusy(true);
    try { await work(); onDone(message); } catch (err) { setError(err); } finally { setBusy(false); }
  }
  const props = { layout, tz, run, busy, onCancel };
  const body = (() => {
    switch (action.kind) {
      case "site": return <SiteForm {...props} />;
      case "point": return <PointForm {...props} />;
      case "feed": return <FeedForm {...props} />;
      case "endFeed": return <EndFeedForm {...props} rel={action.rel} />;
      case "install": return <InstallForm {...props} point={action.point} position={action.position} />;
      case "remove": return <RemoveForm {...props} point={action.point} inst={action.inst} />;
      case "location": return <LocationForm {...props} point={action.point} inst={action.inst} />;
      case "correct": return <CorrectForm {...props} point={action.point} inst={action.inst} />;
    }
  })();
  return <div className="form-card"><ErrorNotice error={error} />{body}</div>;
}

type FormProps = { layout: Layout; tz?: string; busy: boolean; onCancel: () => void;
  run: (e: FormEvent, work: () => Promise<unknown>, message: string) => void };

/** The forms about one installed meter are used on the meter's own page too. */
export type MeterFormProps = Omit<FormProps, "layout"> & { point: Pick<LayoutPoint, "name">;
  inst: Pick<LayoutInstallation, "id" | "meter_number" | "serial"> };

export function Actions({ busy, onCancel, label }: { busy: boolean; onCancel: () => void; label: string }) {
  return <div className="row"><Button type="submit" variant="primary" disabled={busy}>{label}</Button>
    <Button onClick={onCancel}>{t("common.cancel")}</Button></div>;
}

function Check({ label, checked, onChange }: { label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return <label className="check"><input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} /> {label}</label>;
}

function SiteForm({ layout, busy, onCancel, run }: FormProps) {
  const [f, setF] = useState({ name: layout.site.name, address: layout.site.address ?? "" });
  return (
    <form aria-label={t("layout.editSite")} onSubmit={(e) => run(e, () => call(api.PATCH("/api/sites/{site_id}", {
      params: { path: { site_id: layout.site.id } }, body: { name: f.name, address: f.address || null } })), t("layout.siteSaved"))}>
      <h3>{t("layout.editSite")}</h3>
      <Field label={t("layout.siteName")} required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
      <Field label={t("layout.address")} value={f.address} onChange={(e) => setF({ ...f, address: e.target.value })} />
      <Actions busy={busy} onCancel={onCancel} label={t("common.save")} />
    </form>
  );
}

const label = (s: string) => s.trim().toLowerCase().replace(/\s+/g, "_");

function PointForm({ layout, busy, onCancel, run }: FormProps) {
  const [f, setF] = useState({ name: "", purpose: "", third: false });
  return (
    <form aria-label={t("layout.addPoint")} onSubmit={(e) => run(e, () => call(api.POST("/api/sites/{site_id}/points", {
      params: { path: { site_id: layout.site.id } }, body: { name: f.name, purpose: label(f.purpose), is_third_party: f.third } })),
      t("layout.pointAdded", { name: f.name }))}>
      <h3>{t("layout.addPoint")}</h3>
      <Field label={t("layout.pointName")} required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
      <Field label={t("layout.purpose")} required value={f.purpose} hint={t("layout.purposeHint")} list="layout-purposes"
        onChange={(e) => setF({ ...f, purpose: e.target.value })} />
      <datalist id="layout-purposes">{["utility_supply", "bulk_supply", "zone", "unit", "check"].map((p) => <option key={p} value={p} />)}</datalist>
      <Check label={t("layout.thirdPartyHint")} checked={f.third} onChange={(v) => setF({ ...f, third: v })} />
      <Actions busy={busy} onCancel={onCancel} label={t("layout.addPoint")} />
    </form>
  );
}

function FeedForm({ layout, busy, onCancel, run }: FormProps) {
  const [f, setF] = useState({ up: "", down: "", since: "", partial: false, basis: "site_survey", reference: "", loop: "" });
  const opts = [{ value: "", label: t("layout.choose") }, ...layout.points.map((p) => ({ value: p.id, label: p.name }))];
  return (
    <form aria-label={t("layout.addFeed")} onSubmit={(e) => run(e, () => call(api.POST("/api/point-relationships", { body: {
      upstream_point_id: f.up, downstream_point_id: f.down, since: f.since ? toIso(f.since) : undefined,
      relationship: f.partial ? "partial" : "supplies", flow_direction: "forward", basis: label(f.basis), basis_reference: f.reference || undefined,
      cycle_exception_ref: f.loop || undefined } })), t("layout.feedAdded"))}>
      <h3>{t("layout.addFeed")}</h3>
      <Select label={t("layout.upstream")} required value={f.up} options={opts} onChange={(e) => setF({ ...f, up: e.target.value })} />
      <Select label={t("layout.downstream")} required value={f.down} options={opts} onChange={(e) => setF({ ...f, down: e.target.value })} />
      <Field label={t("layout.since")} type="datetime-local" value={f.since} hint={t("layout.sinceHint")} onChange={(e) => setF({ ...f, since: e.target.value })} />
      <Field label={t("layout.basis")} required value={f.basis} hint={t("layout.basisHint")} onChange={(e) => setF({ ...f, basis: e.target.value })} />
      <Field label={t("layout.basisReference")} value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} />
      <Check label={t("layout.partialHint")} checked={f.partial} onChange={(v) => setF({ ...f, partial: v })} />
      <Field label={t("layout.loopRef")} value={f.loop} hint={t("layout.loopHint")} onChange={(e) => setF({ ...f, loop: e.target.value })} />
      <Actions busy={busy} onCancel={onCancel} label={t("layout.addFeed")} />
    </form>
  );
}

function EndFeedForm({ rel, busy, onCancel, run }: FormProps & { rel: LayoutRelationship }) {
  const [f, setF] = useState({ at: "", reason: "" });
  return (
    <form aria-label={t("layout.endFeed")} onSubmit={(e) => run(e, () => call(api.POST("/api/point-relationships/{rel_id}/end", {
      params: { path: { rel_id: rel.id } }, body: { at: f.at ? toIso(f.at) : undefined, reason: f.reason || undefined } })), t("layout.feedEnded"))}>
      <h3>{t("layout.endFeedOf", { up: rel.upstream, down: rel.downstream })}</h3>
      <Field label={t("layout.endedAt")} type="datetime-local" value={f.at} hint={t("layout.sinceHint")} onChange={(e) => setF({ ...f, at: e.target.value })} />
      <Field label={t("layout.reason")} value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} />
      <p className="muted small">{t("layout.endOnce")}</p>
      <Actions busy={busy} onCancel={onCancel} label={t("layout.endFeed")} />
    </form>
  );
}

function Bounds({ label: l, from, to, exact, set }: { label: string; from: string; to: string; exact: boolean;
  set: (v: { from?: string; to?: string; exact?: boolean }) => void }) {
  return <>
    <Field label={exact ? l : t("layout.earliest", { what: l })} type="datetime-local" required value={from} onChange={(e) => set({ from: e.target.value })} />
    <Check label={t("layout.notExact")} checked={!exact} onChange={(v) => set({ exact: !v })} />
    {!exact && <Field label={t("layout.latest", { what: l })} type="datetime-local" required value={to} onChange={(e) => set({ to: e.target.value })}
      hint={t("layout.boundsHint")} />}
  </>;
}

function InstallForm({ point, position, tz, busy, onCancel, run }: FormProps & { point: LayoutPoint; position: LayoutPosition }) {
  const [q, setQ] = useState("");
  const [meters, setMeters] = useState<InstallableMeter[] | null>(null);
  const [f, setF] = useState({ meter: "", from: "", to: "", exact: true, reported: "" });
  const [place, setPlace] = useState(EMPTY_LOCATION);
  const placed = !!(place.latitude || place.longitude);
  useEffect(() => {
    let current = true;
    call<{ meters: InstallableMeter[] }>(api.GET("/api/installable-meters", { params: { query: q ? { q } : {} } }))
      .then((r) => current && setMeters(r.meters), () => current && setMeters([]));
    return () => { current = false; };
  }, [q]);
  const chosen = meters?.find((m) => m.meter_id === f.meter);
  return (
    <form aria-label={t("layout.installAt", { name: point.name })} onSubmit={(e) => run(e, () => call(api.POST("/api/installations", { body: {
      meter_id: f.meter, meter_position_id: position.id, installed_earliest: toIso(f.from),
      installed_latest: f.exact ? undefined : toIso(f.to), reported_installed: f.reported || undefined,
      location: placed ? locationBody(place) : undefined } })),
      t("layout.installed_done", { meter: chosen?.meter_number ?? "", name: point.name }))}>
      <h3>{t("layout.installAt", { name: point.name })}</h3>
      <Field label={t("layout.findMeter")} type="search" value={q} hint={t("layout.findMeterHint")} onChange={(e) => setQ(e.target.value)} />
      {meters === null ? <Loading /> : meters.length === 0 ? <p className="muted">{t("layout.noInstallable")}</p> : (
        <Select label={t("clients.meter")} required value={f.meter} onChange={(e) => setF({ ...f, meter: e.target.value })}
          options={[{ value: "", label: t("layout.choose") }, ...meters.map((m) => ({ value: m.meter_id,
            label: `${m.meter_number} · ${m.serial} · ${m.model}` }))]} />
      )}
      {chosen && <p className="muted small">{t("layout.custodySince", { at: formatDate(chosen.custody_since, tz) })}
        {chosen.last_installation_end && <> · {t("layout.lastRemoved", { at: formatDate(chosen.last_installation_end, tz) })}</>}</p>}
      <Bounds label={t("layout.installedAt")} from={f.from} to={f.to} exact={f.exact}
        set={(v) => setF({ ...f, ...(v.from !== undefined && { from: v.from }), ...(v.to !== undefined && { to: v.to }), ...(v.exact !== undefined && { exact: v.exact }) })} />
      <Field label={t("layout.reportedAs")} value={f.reported} hint={t("layout.reportedHint")} onChange={(e) => setF({ ...f, reported: e.target.value })} />
      <fieldset className="plain-fieldset"><legend>{t("location.title")}</legend>
        <LocationFields value={place} onChange={setPlace} required={placed} />
        {!placed && <p className="muted small">{t("location.later")}</p>}
      </fieldset>
      <Actions busy={busy} onCancel={onCancel} label={t("layout.install")} />
    </form>
  );
}

export function LocationForm({ point, inst, tz, busy, onCancel, run }: MeterFormProps & { inst: Pick<LayoutInstallation, "location"> }) {
  const meter = inst.meter_number ?? inst.serial;
  const [place, setPlace] = useState(EMPTY_LOCATION);
  const [reason, setReason] = useState("");
  const old = inst.location;
  return (
    <form aria-label={t("location.of", { meter, name: point.name })} onSubmit={(e) => run(e, () => call(api.POST("/api/installations/{installation_id}/location", {
      params: { path: { installation_id: inst.id } }, body: { ...locationBody(place), reason: old ? reason : undefined } })), t("location.saved", { meter }))}>
      <h3>{t("location.of", { meter, name: point.name })}</h3>
      {old && <p className="muted small">{t("location.current", { lat: old.latitude, lon: old.longitude, source: locationSource(old), who: old.captured_by,
        at: formatInstant(old.captured_at, tz) })}</p>}
      <LocationFields value={place} onChange={setPlace} required />
      {old && <Field label={t("location.reason")} required minLength={3} value={reason} onChange={(e) => setReason(e.target.value)} />}
      <Actions busy={busy} onCancel={onCancel} label={t("common.save")} />
    </form>
  );
}

export function RemoveForm({ point, inst, busy, onCancel, run }: MeterFormProps) {
  const [f, setF] = useState({ from: "", to: "", exact: true, reported: "", reason: "" });
  const meter = inst.meter_number ?? inst.serial;
  return (
    <form aria-label={t("layout.removeFrom", { meter, name: point.name })} onSubmit={(e) => run(e, () => call(api.POST("/api/installations/{installation_id}/remove", {
      params: { path: { installation_id: inst.id } }, body: { removed_earliest: toIso(f.from), removed_latest: f.exact ? undefined : toIso(f.to),
        reported_removed: f.reported || undefined, removal_reason: f.reason } })), t("layout.removed_done", { meter }))}>
      <h3>{t("layout.removeFrom", { meter, name: point.name })}</h3>
      <Bounds label={t("layout.removedAt")} from={f.from} to={f.to} exact={f.exact}
        set={(v) => setF({ ...f, ...(v.from !== undefined && { from: v.from }), ...(v.to !== undefined && { to: v.to }), ...(v.exact !== undefined && { exact: v.exact }) })} />
      <Field label={t("layout.removalReason")} required value={f.reason} hint={t("layout.removalReasonHint")} onChange={(e) => setF({ ...f, reason: e.target.value })} />
      <Field label={t("layout.reportedAs")} value={f.reported} hint={t("layout.reportedHint")} onChange={(e) => setF({ ...f, reported: e.target.value })} />
      <p className="muted small">{t("layout.removeOnce")}</p>
      <Actions busy={busy} onCancel={onCancel} label={t("layout.remove")} />
    </form>
  );
}

function CorrectForm({ point, inst, busy, onCancel, run }: FormProps & { point: LayoutPoint; inst: LayoutInstallation }) {
  const meter = inst.meter_number ?? inst.serial;
  const start = { ie: localInput(inst.installed_earliest), il: localInput(inst.installed_latest),
    re: localInput(inst.removed_earliest), rl: localInput(inst.removed_latest), clear: false, reason: "" };
  const [f, setF] = useState(start);
  function body() {
    const b: Record<string, unknown> = { reason: f.reason };
    if (f.ie !== start.ie) b.installed_earliest = toIso(f.ie);
    if (f.il !== start.il || f.ie !== start.ie) b.installed_latest = toIso(f.il < f.ie ? f.ie : f.il);
    if (f.clear) b.clear_removal = true;
    else if (inst.removed_earliest && (f.re !== start.re || f.rl !== start.rl)) {
      b.removed_earliest = toIso(f.re);
      b.removed_latest = toIso(f.rl < f.re ? f.re : f.rl);
    }
    return b;
  }
  return (
    <form aria-label={t("layout.correctOf", { meter, name: point.name })} onSubmit={(e) => run(e, () => call(api.POST("/api/installations/{installation_id}/correct", {
      params: { path: { installation_id: inst.id } }, body: body() as never })), t("layout.corrected_done", { meter }))}>
      <h3>{t("layout.correctOf", { meter, name: point.name })}</h3>
      <p className="muted small">{t("layout.correctExplain")}</p>
      <Field label={t("layout.earliest", { what: t("layout.installedAt") })} type="datetime-local" required value={f.ie} onChange={(e) => setF({ ...f, ie: e.target.value })} />
      <Field label={t("layout.latest", { what: t("layout.installedAt") })} type="datetime-local" required value={f.il} onChange={(e) => setF({ ...f, il: e.target.value })} />
      {inst.removed_earliest && <>
        <Check label={t("layout.clearRemoval")} checked={f.clear} onChange={(v) => setF({ ...f, clear: v })} />
        {!f.clear && <>
          <Field label={t("layout.earliest", { what: t("layout.removedAt") })} type="datetime-local" required value={f.re} onChange={(e) => setF({ ...f, re: e.target.value })} />
          <Field label={t("layout.latest", { what: t("layout.removedAt") })} type="datetime-local" required value={f.rl} onChange={(e) => setF({ ...f, rl: e.target.value })} />
        </>}
      </>}
      <Field label={t("layout.correctReason")} required minLength={3} value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} />
      <Actions busy={busy} onCancel={onCancel} label={t("layout.saveCorrection")} />
    </form>
  );
}
