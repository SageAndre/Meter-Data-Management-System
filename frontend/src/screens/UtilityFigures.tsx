// A7: a measurement point's utility bills and the figures read from them. Each figure keeps the bill it came
// from; a second person checks it against that bill (never the person who entered it), and a wrong figure is
// corrected by a new one while the original stays, marked as corrected. Usage can be worked out from the
// figures for any period, with how it was worked out.
import { useEffect, useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";
import { api, ApiError, call, readCookie } from "../api/client";
import type { FigureKind, FigureUsage, PointFigures, UtilityDocument, UtilityFigure } from "../api/types";
import { useSession } from "../auth/session";
import { Button, ErrorNotice, Field, Loading, Select } from "../components/ui";
import { CloseDetail, Crumbs } from "../components/workspace";
import { formatDate, formatDecimal, formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";
import { localInput } from "./SiteLayout";

const toIso = (local: string) => new Date(local).toISOString();
const KINDS: FigureKind[] = ["billed_reading", "billed_volume", "manual_reading"];
const kindLabel = (k: string) => t(`figures.kind.${k}` as MessageKey);

export async function uploadDocument(file: File, kind: string, reference: string): Promise<{ id: string; duplicate: boolean }> {
  const form = new FormData();
  form.append("file", file);
  form.append("document_kind", kind);
  if (reference) form.append("bill_reference", reference);
  // A plain fetch: the browser sets the multipart boundary itself. CSRF is the same double submit as everywhere.
  let r: Response;
  try {
    r = await globalThis.fetch("/api/utility-documents", { method: "POST", body: form, credentials: "same-origin",
      headers: { "X-CSRF-Token": decodeURIComponent(readCookie("mdms_csrf") ?? "") } });
  } catch { throw new ApiError(0, "network"); }
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(r.status, body.error ?? "generic", body.message);
  return body;
}

function when(f: UtilityFigure, tz?: string): string {
  return f.kind === "billed_volume"
    ? t("figures.period", { from: formatDate(f.period_start, tz), to: formatDate(f.period_end, tz) })
    : formatInstant(f.reading_at, tz);
}

export function UtilityFigures() {
  const { id, siteId, pointId } = useParams();
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const [d, setD] = useState<PointFigures | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [version, setVersion] = useState(0);
  const [adding, setAdding] = useState(false);
  const [correcting, setCorrecting] = useState<UtilityFigure | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [showOld, setShowOld] = useState(false);

  useEffect(() => {
    let current = true;
    call<PointFigures>(api.GET("/api/points/{point_id}/utility-figures", { params: { path: { point_id: pointId! } } }))
      .then((x) => current && setD(x), (e) => current && setError(e));
    return () => { current = false; };
  }, [pointId, version]);

  function finished(message: string) {
    setAdding(false); setCorrecting(null); setDone(message); setError(null);
    setVersion((v) => v + 1);
  }
  async function verify(f: UtilityFigure) {
    setError(null);
    try {
      await call(api.POST("/api/utility-figures/{figure_id}/verify", { params: { path: { figure_id: f.id } } }));
      finished(t("figures.verified_done"));
    } catch (e) { setError(e); }
  }

  const back = `/clients/${id}/sites/${siteId}`;
  if (!d) return error ? <><div className="pane-head"><span /><CloseDetail to={back} /></div><ErrorNotice error={error} /></> : <Loading />;
  const shown = d.figures.filter((f) => showOld || f.status !== "superseded");
  const old = d.figures.length - d.figures.filter((f) => f.status !== "superseded").length;
  const waiting = d.figures.filter((f) => f.status === "entered").length;

  return (
    <article aria-label={t("figures.title", { name: d.point.name })}>
      <Crumbs path={[{ label: t("nav.customers"), to: "/clients" }, { label: d.point.client_id === id ? d.point.client : null, to: `/clients/${id}` },
        { label: d.point.site, to: back }, { label: d.point.name }]} />
      <div className="pane-head">
        <div>
          <h1>{t("figures.title", { name: d.point.name })}</h1>
          <p className="muted">{d.point.purpose.replace(/_/g, " ")}{d.point.is_third_party && <> · {t("layout.thirdParty")}</>}
            {waiting > 0 && <> · <span className="tag tag-warning">{t("figures.waiting", { n: waiting })}</span></>}</p>
        </div>
        <CloseDetail to={back} />
      </div>
      {done && <p className="notice notice-success" role="status">{done}</p>}
      <ErrorNotice error={error} />

      <div className="row">
        {d.can_enter && <Button variant="primary" onClick={() => { setAdding(true); setCorrecting(null); }}>{t("figures.add")}</Button>}
        {old > 0 && <label className="check"><input type="checkbox" checked={showOld} onChange={(e) => setShowOld(e.target.checked)} />
          {t("figures.showCorrected", { n: old })}</label>}
      </div>
      {adding && <div className="form-card"><AddFigure pointId={d.point.id} onCancel={() => setAdding(false)} onDone={finished} /></div>}

      {shown.length === 0 ? <p className="muted">{t("figures.none")}</p> : (
        <table className="data" aria-label={t("figures.list")}>
          <thead><tr><th>{t("figures.when")}</th><th>{t("figures.figure")}</th><th>{t("figures.from")}</th>
            <th>{t("figures.check")}</th><th /></tr></thead>
          <tbody>{shown.map((f) => (
            <tr key={f.id} className={f.status === "superseded" ? "muted" : undefined}>
              <td>{when(f, tz)}<div className="muted small">{kindLabel(f.kind)}</div></td>
              <td><strong>{formatDecimal(f.value)}</strong> {f.unit}
                {f.meter_identifier_as_printed && <div className="muted small">{t("figures.meterPrinted", { id: f.meter_identifier_as_printed })}</div>}
                {f.corrects_id && <div className="small">{t("figures.corrects", { reason: f.correction_reason ?? "" })}</div>}
                {f.note && <div className="muted small">{f.note}</div>}</td>
              <td>{f.document_id
                ? <a href={`/api/utility-documents/${f.document_id}/content`} target="_blank" rel="noreferrer">
                    {f.bill_reference ?? t(`figures.doc.${f.document_kind ?? "other"}` as MessageKey)}</a>
                : <span className="muted">{t("figures.manualNoDoc")}</span>}
                <div className="muted small">{t("figures.enteredBy", { name: f.entered_by_name ?? "?", at: formatDate(f.entered_at, tz) })}</div></td>
              <td>{f.status === "verified" ? <><span className="tag tag-good">{t("figures.status.verified")}</span>
                  <div className="muted small">{t("figures.verifiedBy", { name: f.verified_by_name ?? "?", at: formatDate(f.verified_at, tz) })}</div></>
                : f.status === "superseded" ? <span className="tag tag-muted">{t("figures.status.superseded")}</span>
                : <><span className="tag tag-warning">{t("figures.status.entered")}</span>
                  {f.entered_by_me && d.can_verify && <div className="muted small">{t("figures.notYours")}</div>}</>}</td>
              <td className="nowrap-inline">
                {f.can_verify && <Button onClick={() => verify(f)}>{t("figures.verify")}</Button>}
                {d.can_enter && f.status !== "superseded" && <Button onClick={() => { setCorrecting(f); setAdding(false); }}>{t("layout.correct")}</Button>}
              </td>
            </tr>))}</tbody>
        </table>
      )}
      {correcting && <div className="form-card"><CorrectFigure figure={correcting} tz={tz} onCancel={() => setCorrecting(null)} onDone={finished} /></div>}
      <p className="muted small">{t("figures.explain")}</p>

      <Usage pointId={d.point.id} tz={tz} />
    </article>
  );
}

function AddFigure({ pointId, onCancel, onDone }: { pointId: string; onCancel: () => void; onDone: (m: string) => void }) {
  const [docs, setDocs] = useState<UtilityDocument[]>([]);
  const [f, setF] = useState({ kind: "billed_reading" as FigureKind, value: "", unit: "m3", at: "", from: "", to: "",
    doc: "", file: null as File | null, docKind: "bill", reference: "", meter: "", note: "" });
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    call<{ documents: UtilityDocument[] }>(api.GET("/api/utility-documents", {})).then((r) => setDocs(r.documents), () => setDocs([]));
  }, []);
  const needsDoc = f.kind !== "manual_reading";

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null); setBusy(true);
    try {
      let documentId = f.doc || undefined;
      if (f.file) documentId = (await uploadDocument(f.file, f.kind === "manual_reading" ? f.docKind : "bill", f.reference)).id;
      await call(api.POST("/api/utility-figures", { body: {
        measurement_point_id: pointId, kind: f.kind, value: f.value.trim(), unit: f.unit.trim() || "m3",
        reading_at: f.kind === "billed_volume" ? undefined : toIso(f.at),
        period_start: f.kind === "billed_volume" ? toIso(f.from) : undefined,
        period_end: f.kind === "billed_volume" ? toIso(f.to) : undefined,
        document_id: documentId, meter_identifier_as_printed: f.meter || undefined, note: f.note || undefined } }));
      onDone(t("figures.added"));
    } catch (err) { setError(err); } finally { setBusy(false); }
  }

  return (
    <form aria-label={t("figures.add")} onSubmit={submit}>
      <h3>{t("figures.add")}</h3>
      <ErrorNotice error={error} />
      <Select label={t("figures.kindLabel")} value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value as FigureKind })}
        options={KINDS.map((k) => ({ value: k, label: kindLabel(k) }))} />
      <div className="row">
        <Field label={t("figures.value")} required inputMode="decimal" value={f.value} hint={t("figures.valueHint")}
          onChange={(e) => setF({ ...f, value: e.target.value })} />
        <Field label={t("figures.unit")} required value={f.unit} onChange={(e) => setF({ ...f, unit: e.target.value })} />
      </div>
      {f.kind === "billed_volume" ? <div className="row">
        <Field label={t("figures.periodFrom")} type="datetime-local" required value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} />
        <Field label={t("figures.periodTo")} type="datetime-local" required value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })} />
      </div> : <Field label={t("figures.readingAt")} type="datetime-local" required value={f.at} onChange={(e) => setF({ ...f, at: e.target.value })} />}

      <fieldset className="plain-fieldset">
        <legend>{needsDoc ? t("figures.billRequired") : t("figures.photoOptional")}</legend>
        <Select label={t("figures.existingDoc")} value={f.doc} disabled={!!f.file} onChange={(e) => setF({ ...f, doc: e.target.value })}
          options={[{ value: "", label: t("figures.noExisting") }, ...docs.map((x) => ({ value: x.id,
            label: `${x.bill_reference ?? t(`figures.doc.${x.document_kind}` as MessageKey)} · ${new Date(x.uploaded_at).toLocaleDateString("en-GB")}` }))]} />
        <div className="field">
          <label htmlFor="figure-file">{t("figures.uploadDoc")}</label>
          <input id="figure-file" type="file" accept="application/pdf,image/jpeg,image/png,image/webp"
            onChange={(e) => setF({ ...f, file: e.target.files?.[0] ?? null, doc: "" })} />
          <span className="hint">{t("figures.uploadHint")}</span>
        </div>
        {f.file && <>
          {!needsDoc && <Select label={t("figures.docKind")} value={f.docKind} onChange={(e) => setF({ ...f, docKind: e.target.value })}
            options={[{ value: "photo", label: t("figures.doc.photo") }, { value: "bill", label: t("figures.doc.bill") }]} />}
          <Field label={t("figures.reference")} value={f.reference} hint={t("figures.referenceHint")} onChange={(e) => setF({ ...f, reference: e.target.value })} />
        </>}
      </fieldset>

      <Field label={t("figures.meterAsPrinted")} value={f.meter} onChange={(e) => setF({ ...f, meter: e.target.value })} />
      <Field label={t("figures.note")} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} />
      <div className="row"><Button type="submit" variant="primary" disabled={busy || (needsDoc && !f.doc && !f.file)}>{t("figures.save")}</Button>
        <Button onClick={onCancel}>{t("common.cancel")}</Button></div>
    </form>
  );
}

function CorrectFigure({ figure, tz, onCancel, onDone }: { figure: UtilityFigure; tz?: string; onCancel: () => void; onDone: (m: string) => void }) {
  const start = { value: figure.value, unit: figure.unit, at: localInput(figure.reading_at),
    from: localInput(figure.period_start), to: localInput(figure.period_end), reason: "" };
  const [f, setF] = useState(start);
  const [error, setError] = useState<unknown>(null);
  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    const body: Record<string, string> = { reason: f.reason };
    if (f.value !== start.value) body.value = f.value.trim();
    if (f.unit !== start.unit) body.unit = f.unit.trim();
    if (figure.kind === "billed_volume") {
      if (f.from !== start.from) body.period_start = toIso(f.from);
      if (f.to !== start.to) body.period_end = toIso(f.to);
    } else if (f.at !== start.at) body.reading_at = toIso(f.at);
    try {
      await call(api.POST("/api/utility-figures/{figure_id}/correct", { params: { path: { figure_id: figure.id } }, body: body as never }));
      onDone(t("figures.corrected_done"));
    } catch (err) { setError(err); }
  }
  return (
    <form aria-label={t("figures.correctTitle")} onSubmit={submit}>
      <h3>{t("figures.correctTitle")}</h3>
      <p className="muted small">{t("figures.correctExplain", { when: when(figure, tz) })}</p>
      <ErrorNotice error={error} />
      <div className="row">
        <Field label={t("figures.value")} required inputMode="decimal" value={f.value} onChange={(e) => setF({ ...f, value: e.target.value })} />
        <Field label={t("figures.unit")} required value={f.unit} onChange={(e) => setF({ ...f, unit: e.target.value })} />
      </div>
      {figure.kind === "billed_volume" ? <div className="row">
        <Field label={t("figures.periodFrom")} type="datetime-local" required value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} />
        <Field label={t("figures.periodTo")} type="datetime-local" required value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })} />
      </div> : <Field label={t("figures.readingAt")} type="datetime-local" required value={f.at} onChange={(e) => setF({ ...f, at: e.target.value })} />}
      <Field label={t("layout.correctReason")} required minLength={3} value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} />
      <div className="row"><Button type="submit" variant="primary">{t("layout.saveCorrection")}</Button>
        <Button onClick={onCancel}>{t("common.cancel")}</Button></div>
    </form>
  );
}

function Usage({ pointId, tz }: { pointId: string; tz?: string }) {
  const [p, setP] = useState({ from: "", to: "" });
  const [u, setU] = useState<FigureUsage | null>(null);
  const [error, setError] = useState<unknown>(null);
  async function work(e: FormEvent) {
    e.preventDefault();
    setError(null); setU(null);
    try {
      setU(await call<FigureUsage>(api.GET("/api/points/{point_id}/utility-usage", { params: { path: { point_id: pointId },
        query: { start: toIso(p.from), end: toIso(p.to), unit: "m3" } } })));
    } catch (err) { setError(err); }
  }
  return (
    <section aria-label={t("figures.usage")}>
      <h2>{t("figures.usage")}</h2>
      <form className="filters" onSubmit={work} aria-label={t("figures.usage")}>
        <Field label={t("figures.periodFrom")} type="datetime-local" required value={p.from} onChange={(e) => setP({ ...p, from: e.target.value })} />
        <Field label={t("figures.periodTo")} type="datetime-local" required value={p.to} onChange={(e) => setP({ ...p, to: e.target.value })} />
        <Button type="submit">{t("figures.workOut")}</Button>
      </form>
      <ErrorNotice error={error} />
      {u && <div className="tiles">
        <div className="tile"><div className="tile-label">{t("figures.usageValue")}</div>
          <div className="tile-value">{u.value === null ? t("common.none") : `${formatDecimal(u.value)} ${u.unit}`}</div>
          <div className="tile-note">{u.method ? t(`figures.method.${u.method}` as MessageKey) : t("figures.method.none")}</div></div>
        <div className="tile"><div className="tile-label">{t("figures.coverage")}</div>
          <div className="tile-value">{`${Math.round(Number(u.coverage) * 100)}%`}</div>
          <div className="tile-note">{u.actual_start ? t("figures.period", { from: formatDate(u.actual_start, tz), to: formatDate(u.actual_end, tz) }) : t(`figures.usageStatus.${u.status}` as MessageKey)}</div></div>
        {u.flags.length > 0 && <div className="tile tile-warn"><div className="tile-label">{t("figures.flags")}</div>
          <ul className="plain small">{u.flags.map((fl) => <li key={fl}>{t(`figures.flag.${fl}` as MessageKey)}</li>)}</ul></div>}
      </div>}
    </section>
  );
}
