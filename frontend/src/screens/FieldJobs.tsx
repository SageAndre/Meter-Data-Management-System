// Field Operations (R2): jobs on site. The worklist, one job with its history and the steps that are left, and
// opening a job, from the menu or from a meter or an exception that needs a visit.
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { FieldJob, FieldJobDetail, JobKind, MapInfrastructure, MapSite, MeterOverview, SiteLayout } from "../api/types";
import { useSession } from "../auth/session";
import { Button, ErrorNotice, Field, Loading, Notice, Select } from "../components/ui";
import { CloseDetail, SplitView, useKeepQuery } from "../components/workspace";
import { formatDay, formatInstant, toIso } from "../format";
import { t, type MessageKey } from "../i18n";

const KINDS: JobKind[] = ["install", "replace", "remove", "inspect", "repair", "read", "other"];
const STATUSES = ["active", "done", "cancelled", "all"];
const kindText = (k: JobKind) => t(`jobs.kind.${k}` as MessageKey);
const jobNumber = (n: number) => `J-${String(n).padStart(4, "0")}`;

function JobStatus({ j }: { j: FieldJob }) {
  return <><span className={`tag${j.status === "started" ? "" : j.status === "done" ? " tag-success" : " tag-muted"}`}>{t(`jobs.status.${j.status}` as MessageKey)}</span>
    {j.priority === "urgent" && (j.status === "open" || j.status === "started") && <> <span className="tag tag-danger">{t("jobs.urgent")}</span></>}
    {j.overdue && <> <span className="tag tag-warning">{t("jobs.overdue")}</span></>}</>;
}

export function FieldJobs() {
  return <SplitView list={<JobList />} />;
}

function JobList() {
  const { can } = useSession();
  const [params, setParams] = useSearchParams();
  const [rows, setRows] = useState<FieldJob[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [q, setQ] = useState(params.get("q") ?? "");
  const keep = useKeepQuery();
  const selected = useMatch("/field-jobs/:id")?.params.id;
  const status = params.get("status") ?? "active", kind = params.get("kind") ?? "", query = params.get("q") ?? "", version = params.get("v");
  useEffect(() => {
    let current = true;
    setError(null);
    call<{ jobs: FieldJob[] }>(api.GET("/api/field-jobs", { params: { query: { status: status as "active", kind: (kind || undefined) as JobKind | undefined, q: query || undefined } } }))
      .then((r) => current && setRows(r.jobs), (e) => current && setError(e));
    return () => { current = false; };
  }, [status, kind, query, version]);
  function set(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value); else next.delete(key);
    setParams(next);
  }
  return (
    <>
      <div className="pane-head"><h1>{t("jobs.title")}</h1>
        {can("installation.manage") && <Link className="btn btn-primary" to={keep("/field-jobs/new")}>{t("jobs.new")}</Link>}</div>
      <div className="segmented" role="group" aria-label={t("jobs.statusFilter")}>
        {STATUSES.map((s) => <button key={s} type="button" aria-pressed={status === s} className={status === s ? "on" : ""}
          onClick={() => set("status", s === "active" ? "" : s)}>{t(`jobs.filter.${s}` as MessageKey)}</button>)}
      </div>
      <div className="row filters">
        <Select label={t("jobs.kind")} value={kind} onChange={(e) => set("kind", e.target.value)}
          options={[{ value: "", label: t("jobs.anyKind") }, ...KINDS.map((k) => ({ value: k, label: kindText(k) }))]} />
        <form className="field" role="search" onSubmit={(e) => { e.preventDefault(); set("q", q.trim()); }}>
          <label htmlFor="job-q">{t("jobs.find")}</label><input id="job-q" type="search" value={q} onChange={(e) => setQ(e.target.value)} />
        </form>
      </div>
      <ErrorNotice error={error} />
      {!rows ? (!error && <Loading />) : rows.length === 0 ? <p className="muted">{t("jobs.none")}</p> : (
        <table className="data">
          <thead><tr><th>{t("jobs.job")}</th><th>{t("jobs.where")}</th><th className="wide-only">{t("jobs.assigned")}</th><th>{t("jobs.due")}</th><th>{t("jobs.statusFilter")}</th></tr></thead>
          <tbody>{rows.map((j) => (
            <tr key={j.id} className={j.id === selected ? "selected" : undefined} aria-selected={j.id === selected}>
              <td><Link to={keep(`/field-jobs/${j.id}`)}>{j.title}</Link><div className="muted small">{jobNumber(j.number)} · {kindText(j.kind)}</div></td>
              <td>{j.client ?? j.site}<div className="muted small">{j.client ? j.site : ""}{j.point && ` · ${j.point}`}</div></td>
              <td className="wide-only">{j.assigned_to ?? <span className="muted">{t("jobs.nobody")}</span>}</td>
              <td>{j.due_on ? formatDay(j.due_on) : t("common.none")}</td>
              <td><JobStatus j={j} /></td>
            </tr>))}</tbody>
        </table>)}
    </>
  );
}

type Draft = { kind: JobKind; title: string; site: string; point: string; instructions: string; urgent: boolean; due: string; assigned: string };

/** The parts of a job that can change until it is finished. */
function PlanFields({ d, set }: { d: Pick<Draft, "title" | "instructions" | "urgent" | "due" | "assigned">; set: (c: Partial<Draft>) => void }) {
  return (
    <>
      <Field label={t("jobs.what")} required maxLength={200} value={d.title} onChange={(e) => set({ title: e.target.value })} />
      <div className="field"><label htmlFor="job-instructions">{t("jobs.instructions")}</label>
        <textarea id="job-instructions" rows={3} maxLength={4000} value={d.instructions} onChange={(e) => set({ instructions: e.target.value })} /></div>
      <div className="field-row">
        <Field label={t("jobs.assigned")} hint={t("jobs.assignedHint")} maxLength={200} value={d.assigned} onChange={(e) => set({ assigned: e.target.value })} />
        <Field label={t("jobs.dueOn")} type="date" value={d.due} onChange={(e) => set({ due: e.target.value })} />
      </div>
      <label className="check"><input type="checkbox" checked={d.urgent} onChange={(e) => set({ urgent: e.target.checked })} /> {t("jobs.urgent")}</label>
    </>
  );
}
const planBody = (d: Pick<Draft, "title" | "instructions" | "urgent" | "due" | "assigned">) => ({ title: d.title.trim(), instructions: d.instructions.trim() || null,
  priority: d.urgent ? "urgent" as const : "normal" as const, due_on: d.due || null, assigned_to: d.assigned.trim() || null });

export function NewFieldJob() {
  const [params] = useSearchParams();
  const meter = params.get("for_meter"), exception = params.get("for_exception");
  const navigate = useNavigate();
  const [sites, setSites] = useState<MapSite[] | null>(null);
  const [points, setPoints] = useState<SiteLayout["points"]>([]);
  const [d, setD] = useState<Draft>({ kind: "inspect", title: "", site: "", point: "", instructions: "", urgent: false, due: "", assigned: "" });
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const set = (c: Partial<Draft>) => setD((x) => ({ ...x, ...c }));
  useEffect(() => { call<MapInfrastructure>(api.GET("/api/map/infrastructure")).then((r) => setSites(r.sites), setError); }, []);
  // Coming from a meter: the job is where that meter is installed now.
  useEffect(() => {
    if (meter) call<MeterOverview>(api.GET("/api/meters/{meter_id}/overview", { params: { path: { meter_id: meter }, query: { days: 1 } } }))
      .then((o) => { if (o.installation) set({ site: o.installation.site_id, point: o.installation.measurement_point_id }); }, setError);
  }, [meter]);
  useEffect(() => {
    let current = true;
    setPoints([]);
    if (d.site) call<SiteLayout>(api.GET("/api/sites/{site_id}", { params: { path: { site_id: d.site }, query: {} } }))
      .then((r) => current && setPoints(r.points), (e) => current && setError(e));
    return () => { current = false; };
  }, [d.site]);

  async function save(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const r = await call<{ id: string }>(api.POST("/api/field-jobs", { body: { ...planBody(d), kind: d.kind, site_id: d.site, point_id: d.point || null, exception_id: exception } }));
      navigate(`/field-jobs/${r.id}?v=${Date.now()}`);
    } catch (x) { setError(x); setBusy(false); }
  }
  const meterAt = (p: SiteLayout["points"][number]) => p.positions.map((x) => x.installation?.meter_number).filter(Boolean).join(", ");
  return (
    <article aria-label={t("jobs.new")}>
      <div className="pane-head"><h1>{t("jobs.new")}</h1><CloseDetail to="/field-jobs" /></div>
      <ErrorNotice error={error} />
      {exception && <Notice>{t("jobs.fromException")} <Link to={`/exceptions/${exception}`}>{t("jobs.openException")}</Link></Notice>}
      {!sites ? (!error && <Loading />) : sites.length === 0 ? <p className="muted">{t("jobs.noSites")}</p> : (
        <form onSubmit={save}>
          <Select label={t("jobs.kind")} value={d.kind} onChange={(e) => set({ kind: e.target.value as JobKind })} options={KINDS.map((k) => ({ value: k, label: kindText(k) }))} />
          <Select label={t("map.site")} required value={d.site} onChange={(e) => set({ site: e.target.value, point: "" })}
            options={[{ value: "", label: t("layout.choose") }, ...sites.map((s) => ({ value: s.id, label: `${s.client} · ${s.name}` })).sort((a, b) => a.label.localeCompare(b.label, "en", { numeric: true }))]} />
          <Select label={t("jobs.point")} value={points.some((p) => p.id === d.point) ? d.point : ""} disabled={!d.site} onChange={(e) => set({ point: e.target.value })}
            options={[{ value: "", label: t("jobs.wholeSite") }, ...points.map((p) => ({ value: p.id, label: meterAt(p) ? `${p.name} (${meterAt(p)})` : p.name }))]} />
          <PlanFields d={d} set={set} />
          <Button type="submit" variant="primary" disabled={busy}>{t("jobs.create")}</Button>
        </form>)}
    </article>
  );
}

type Step = "edit" | "done" | "cancelled" | "note";

export function FieldJobPane() {
  const { id } = useParams();
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const [params, setParams] = useSearchParams();
  const [j, setJ] = useState<FieldJobDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [step, setStep] = useState<Step | null>(null);
  const load = useCallback(() => call<FieldJobDetail>(api.GET("/api/field-jobs/{job_id}", { params: { path: { job_id: id! } } })).then(setJ, setError), [id]);
  useEffect(() => { setJ(null); setStep(null); setError(null); load(); }, [load]);

  async function run(work: Promise<unknown>) {
    setError(null);
    try {
      await work;
      setStep(null);
      await load();
      const next = new URLSearchParams(params); next.set("v", String(Date.now())); setParams(next, { replace: true });      // refresh the list beside it
    } catch (e) { setError(e); }
  }

  if (error && !j) return <><div className="pane-head"><span /><CloseDetail to="/field-jobs" /></div><ErrorNotice error={error} /></>;
  if (!j) return <Loading />;
  const active = j.status === "open" || j.status === "started";
  const path = { params: { path: { job_id: j.id } } };
  const layout = j.client_id && `/clients/${j.client_id}/sites/${j.site_id}`;
  const changesMeter = j.kind === "install" || j.kind === "replace" || j.kind === "remove";
  return (
    <article aria-label={j.title}>
      <div className="pane-head"><div><h1>{j.title}</h1><p className="muted">{jobNumber(j.number)} · {kindText(j.kind)}</p></div><CloseDetail to="/field-jobs" /></div>
      <p><JobStatus j={j} /></p>
      {j.instructions && <p className="prewrap">{j.instructions}</p>}
      <dl className="facts">
        <div className="fact"><dt>{t("jobs.where")}</dt><dd>{j.client_id && <><Link to={`/clients/${j.client_id}`}>{j.client}</Link> · </>}{layout ? <Link to={layout}>{j.site}</Link> : j.site}
          {j.address && <span className="muted"> · {j.address}</span>}{j.point && <div>{j.point}</div>}</dd></div>
        {j.meter_id && <div className="fact"><dt>{t("clients.meter")}</dt><dd><Link to={`/meters/${j.meter_id}`}>{j.meter_number ?? j.meter_id.slice(0, 8)}</Link></dd></div>}
        <div className="fact"><dt>{t("jobs.assigned")}</dt><dd>{j.assigned_to ?? t("jobs.nobody")}</dd></div>
        <div className="fact"><dt>{t("jobs.due")}</dt><dd>{j.due_on ? formatDay(j.due_on) : t("common.none")}</dd></div>
        {j.exception_id && <div className="fact"><dt>{t("jobs.reason")}</dt><dd><Link to={`/exceptions/${j.exception_id}`}>{t("jobs.openException")}</Link></dd></div>}
        {j.finished_at && <div className="fact"><dt>{t("jobs.outcome")}</dt><dd className="prewrap">{j.outcome}<div className="muted small">{formatInstant(j.finished_at, tz)}</div></dd></div>}
      </dl>
      {changesMeter && j.status !== "cancelled" && layout && <Notice>{t("jobs.recordChange")} <Link to={layout}>{t("jobs.openLayout")}</Link></Notice>}
      <ErrorNotice error={error} />
      {can("installation.manage") && (step === null ? (
        <div className="row">
          {j.status === "open" && <Button onClick={() => run(call(api.POST("/api/field-jobs/{job_id}/start", path)))}>{t("jobs.start")}</Button>}
          {active && <Button variant="primary" onClick={() => setStep("done")}>{t("jobs.finish")}</Button>}
          {active && <Button onClick={() => setStep("edit")}>{t("jobs.edit")}</Button>}
          <Button onClick={() => setStep("note")}>{t("jobs.addNote")}</Button>
          {active && <Button onClick={() => setStep("cancelled")}>{t("jobs.cancelJob")}</Button>}
        </div>
      ) : step === "edit" ? <EditForm j={j} onCancel={() => setStep(null)} onSave={(body) => run(call(api.PATCH("/api/field-jobs/{job_id}", { ...path, body })))} />
        : <TextForm key={step} step={step} onCancel={() => setStep(null)} onSave={(text, at) => run(step === "note"
          ? call(api.POST("/api/field-jobs/{job_id}/notes", { ...path, body: { text } }))
          : call(api.POST("/api/field-jobs/{job_id}/finish", { ...path, body: { result: step, outcome: text, finished_at: at ? toIso(at) : null } })))} />)}

      <h2>{t("exceptions.history")}</h2>
      <ol className="timeline">{j.history.map((h) => (
        <li key={h.id}><span className="nowrap">{formatInstant(h.at, tz)}</span> · <strong>{t(`jobs.event.${h.action}` as MessageKey)}</strong> <span className="muted">{h.actor}</span>
          {h.detail.text && <div className="prewrap">{h.detail.text}</div>}
          {h.action === "changed" && <div className="muted small">{Object.entries(h.detail).map(([k, v]) => `${t(`jobs.field.${k}` as MessageKey)}: ${v ?? t("common.none")}`).join(" · ")}</div>}</li>))}</ol>
    </article>
  );
}

function EditForm({ j, onSave, onCancel }: { j: FieldJob; onSave: (body: ReturnType<typeof planBody>) => void; onCancel: () => void }) {
  const [d, setD] = useState({ title: j.title, instructions: j.instructions ?? "", urgent: j.priority === "urgent", due: j.due_on ?? "", assigned: j.assigned_to ?? "" });
  return (
    <form className="form-card" aria-label={t("jobs.edit")} onSubmit={(e) => { e.preventDefault(); onSave(planBody(d)); }}>
      <PlanFields d={d} set={(c) => setD((x) => ({ ...x, ...c }))} />
      <div className="row"><Button type="submit" variant="primary">{t("common.save")}</Button><Button onClick={onCancel}>{t("common.cancel")}</Button></div>
    </form>
  );
}

function TextForm({ step, onSave, onCancel }: { step: "done" | "cancelled" | "note"; onSave: (text: string, at: string) => void; onCancel: () => void }) {
  const [text, setText] = useState("");
  const [at, setAt] = useState("");
  return (
    <form className="form-card" onSubmit={(e) => { e.preventDefault(); onSave(text.trim(), at); }}>
      <div className="field"><label htmlFor="job-text">{t(`jobs.text.${step}` as MessageKey)}</label>
        <textarea id="job-text" rows={3} required maxLength={4000} value={text} onChange={(e) => setText(e.target.value)} /></div>
      {step === "done" && <Field label={t("jobs.finishedAt")} hint={t("jobs.finishedHint")} type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} />}
      <div className="row"><Button type="submit" variant={step === "cancelled" ? "danger" : "primary"} disabled={!text.trim()}>{t(step === "done" ? "jobs.finish" : step === "note" ? "jobs.addNote" : "jobs.cancelJob")}</Button>
        <Button onClick={onCancel}>{t("jobs.back")}</Button></div>
    </form>
  );
}

/** Jobs of one meter, on its overview. */
export function MeterJobs({ meterId, installed }: { meterId: string; installed: boolean }) {
  const { can } = useSession();
  const [rows, setRows] = useState<FieldJob[] | null>(null);
  useEffect(() => { call<{ jobs: FieldJob[] }>(api.GET("/api/field-jobs", { params: { query: { status: "all", meter_id: meterId, limit: 5 } } })).then((r) => setRows(r.jobs), () => {}); }, [meterId]);
  if (!rows) return null;
  return (
    <section aria-label={t("jobs.onMeter")}>
      <h2>{t("jobs.onMeter")}</h2>
      {rows.length === 0 ? <p className="muted">{t("jobs.onMeterNone")}</p> : (
        <ul className="plain">{rows.map((j) => <li key={j.id}><Link to={`/field-jobs/${j.id}`}>{jobNumber(j.number)} {j.title}</Link> <JobStatus j={j} /></li>)}</ul>)}
      {installed && can("installation.manage") && <p><Link to={`/field-jobs/new?for_meter=${meterId}`}>{t("jobs.new")}</Link></p>}
    </section>
  );
}
