// History uploads: add exported history files, say once which meter model each kind of device is, and follow what
// the files filled in. Files are sent one at a time, so a slow connection never holds up the whole selection.
import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { ApiError, api, call, readCookie } from "../api/client";
import type { DeviceKind, MeterModel, UploadFile, Uploads as UploadsData } from "../api/types";
import { useSession } from "../auth/session";
import { Button, ErrorNotice, Field, Loading, Notice, Page, Select } from "../components/ui";
import { formatDate, formatInstant } from "../format";
import { errorText, t, type MessageKey } from "../i18n";

const POLL_MS = 3000;
const STATUS_TAG: Record<UploadFile["status"], string> = {
  needs_model: "tag tag-warning", queued: "tag tag-muted", processing: "tag", waiting: "tag tag-muted", done: "tag tag-success" };
type Sending = { file: File; state: "waiting" | "sending" | "added" | "known" | "refused"; code?: string };

async function send(file: File): Promise<{ id: string; duplicate: boolean }> {
  const form = new FormData();
  form.append("file", file);
  let r: Response;
  try {
    r = await globalThis.fetch("/api/uploads", { method: "POST", body: form, credentials: "same-origin",
      headers: { "X-CSRF-Token": decodeURIComponent(readCookie("mdms_csrf") ?? "") } });
  } catch { throw new ApiError(0, "network"); }
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(r.status, body.error ?? "generic", body.message);
  return body;
}

export function Uploads() {
  const { can } = useSession();
  const mayUpload = ["import.run", "meter.register", "integration.manage"].every(can);
  return <Page title={t("uploads.title")}>{mayUpload ? <UploadsPage /> : <ErrorNotice error={new ApiError(403, "not_allowed")} />}</Page>;
}

function UploadsPage() {
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const [data, setData] = useState<UploadsData | null>(null);
  const [models, setModels] = useState<MeterModel[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [sending, setSending] = useState<Sending[]>([]);
  const running = useRef(false);

  const load = useCallback(() =>
    call<UploadsData>(api.GET("/api/uploads")).then((d) => { setData(d); setError(null); }, setError), []);
  const loadModels = useCallback(() =>
    call<{ meter_models: MeterModel[] }>(api.GET("/api/catalog/meter-models")).then((r) => setModels(r.meter_models), setError), []);
  useEffect(() => { load(); loadModels(); }, [load, loadModels]);

  const busy = data?.files.some((f) => f.status === "processing" || f.status === "queued") ?? false;
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(load, POLL_MS);
    return () => clearInterval(timer);
  }, [busy, load]);

  const process = useCallback(async () => {
    try { await call(api.POST("/api/uploads/process")); } catch (err) { setError(err); return; }
    await load();
  }, [load]);

  async function add(files: File[]) {
    if (!files.length || running.current) return;
    running.current = true;
    const list: Sending[] = files.map((file) => ({ file, state: "waiting" }));
    const show = (i: number, change: Partial<Sending>) => { list[i] = { ...list[i], ...change }; setSending([...list]); };
    for (let i = 0; i < list.length; i++) {
      show(i, { state: "sending" });
      try {
        const r = await send(list[i].file);
        show(i, { state: r.duplicate ? "known" : "added" });
      } catch (err) { show(i, { state: "refused", code: err instanceof ApiError ? err.code : "generic" }); }
    }
    running.current = false;
    setSending([...list]);
    if (list.some((s) => s.state === "added" || s.state === "known")) await process(); else await load();
  }

  const isSending = sending.some((s) => s.state === "waiting" || s.state === "sending");
  const waiting = data?.files.some((f) => f.status === "waiting") ?? false;
  return (
    <>
      <p className="muted">{t("uploads.intro")}</p>
      <ErrorNotice error={error} />
      <Drop onFiles={add} disabled={isSending} />
      {sending.length > 0 && <SendingList items={sending} />}
      {!data ? (!error && <Loading />) : data.files.length === 0 ? <p className="muted">{t("uploads.none")}</p> : (
        <>
          <Kinds kinds={data.kinds} models={models} onModels={loadModels} onSaved={process} tz={tz} />
          <Totals data={data} />
          <div className="row">
            <h2>{t("uploads.files")}</h2>
            {waiting && !isSending && <Button onClick={process}>{t("uploads.continue")}</Button>}
          </div>
          {busy && <Progress files={data.files} />}
          <Files files={data.files} tz={tz} />
        </>
      )}
    </>
  );
}

function Drop({ onFiles, disabled }: { onFiles: (files: File[]) => void; disabled: boolean }) {
  const [over, setOver] = useState(false);
  function drop(e: DragEvent) {
    e.preventDefault();
    setOver(false);
    if (!disabled) onFiles([...e.dataTransfer.files]);
  }
  return (
    <div className={`drop${over ? " drop-over" : ""}`} onDrop={drop} onDragOver={(e) => { e.preventDefault(); setOver(true); }}
      onDragLeave={() => setOver(false)}>
      <label className="drop-label" htmlFor="upload-files">{t("uploads.choose")}</label>
      <input id="upload-files" type="file" multiple accept=".json,.jsonl,.ndjson,application/json" disabled={disabled}
        onChange={(e) => { const files = [...(e.target.files ?? [])]; e.target.value = ""; onFiles(files); }} />
      <span className="muted small">{t("uploads.hint")}</span>
    </div>
  );
}

function SendingList({ items }: { items: Sending[] }) {
  const done = items.filter((s) => s.state !== "waiting" && s.state !== "sending").length;
  const count = (state: Sending["state"]) => items.filter((s) => s.state === state).length;
  const refused = items.filter((s) => s.state === "refused");
  return (
    <div className="notice notice-info" role="status">
      {done < items.length
        ? <><progress max={items.length} value={done} aria-label={t("uploads.sending")} /> {t("uploads.sendingText", { done, total: items.length })}</>
        : t("uploads.sent", { added: count("added"), known: count("known") })}
      {refused.length > 0 && (
        <ul className="plain" aria-label={t("uploads.refused")}>{refused.map((s) => (
          <li key={s.file.name}><strong className="mono">{s.file.name}</strong>: {errorText(s.code)}</li>))}</ul>
      )}
    </div>
  );
}

function Kinds({ kinds, models, onModels, onSaved, tz }: {
  kinds: DeviceKind[]; models: MeterModel[]; onModels: () => Promise<void>; onSaved: () => Promise<void>; tz?: string }) {
  const open = kinds.filter((k) => !k.meter_model_id);
  const set = kinds.filter((k) => k.meter_model_id);
  return (
    <>
      {open.length > 0 && <Notice kind="warning">{t("uploads.kinds.needed")}</Notice>}
      {open.map((k) => <KindForm key={k.id} kind={k} models={models} onModels={onModels} onSaved={onSaved} />)}
      {set.length > 0 && (
        <>
          <h2>{t("uploads.kinds.title")}</h2>
          <ul className="plain">{set.map((k) => <KindRow key={k.id} kind={k} models={models} onModels={onModels} onSaved={onSaved} tz={tz} />)}</ul>
        </>
      )}
    </>
  );
}

const groupName = (k: DeviceKind) => k.source_group || t("uploads.kinds.noGroup");

function KindRow({ kind, tz, onSaved, ...rest }: { kind: DeviceKind; models: MeterModel[]; onModels: () => Promise<void>; onSaved: () => Promise<void>; tz?: string }) {
  const [edit, setEdit] = useState(false);
  const late = kind.decoded_from && kind.first_at && kind.decoded_from > kind.first_at;
  if (edit) return <li><KindForm kind={kind} {...rest} onSaved={async () => { setEdit(false); await onSaved(); }} onCancel={() => setEdit(false)} /></li>;
  return (
    <li>
      <strong>{groupName(kind)}</strong>: {t("uploads.kinds.is", { n: kind.devices, manufacturer: kind.manufacturer ?? "", model: kind.model ?? "" })}{" "}
      <button type="button" className="linklike" onClick={() => setEdit(true)}>{t("uploads.kinds.change")}</button>
      {!kind.decoded_from
        ? <Notice kind="warning">{t("uploads.kinds.noDecoder")} <Link to="/decoders">{t("uploads.kinds.openDecoders")}</Link></Notice>
        : late && <Notice kind="warning">{t("uploads.kinds.lateDecoder", { from: formatDate(kind.decoded_from, tz), first: formatDate(kind.first_at, tz) })}{" "}
            <Link to="/decoders">{t("uploads.kinds.openDecoders")}</Link></Notice>}
    </li>
  );
}

const NEW = "new";

function KindForm({ kind, models, onModels, onSaved, onCancel }: {
  kind: DeviceKind; models: MeterModel[]; onModels: () => Promise<void>; onSaved: () => Promise<void>; onCancel?: () => void }) {
  const [model, setModel] = useState(kind.meter_model_id ?? "");
  const [digits, setDigits] = useState(kind.digits_only);
  const [fresh, setFresh] = useState({ manufacturer: "", model: "", unit: "L" as "L" | "m3" });
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const options = useMemo(() => [{ value: "", label: t("uploads.kinds.choose") },
    ...models.map((m) => ({ value: m.id, label: `${m.manufacturer} ${m.model_code}` })), { value: NEW, label: t("uploads.kinds.addModel") }], [models]);
  const sample = kind.samples[0];
  const title = t("uploads.kinds.question", { n: kind.devices, group: groupName(kind) });

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      let id = model;
      if (id === NEW) {
        id = (await call<{ id: string }>(api.POST("/api/catalog/meter-models", { body: { manufacturer: fresh.manufacturer.trim(),
          model: fresh.model.trim(), unit: fresh.unit, decimals: fresh.unit === "m3" ? 3 : 0, technology: "lorawan" } }))).id;
        await onModels();
        setModel(id);                       // a retry after a later failure must not add the model twice
      }
      await call(api.PUT("/api/uploads/kinds/{kind_id}", { params: { path: { kind_id: kind.id } }, body: { meter_model_id: id, digits_only: digits } }));
      await onSaved();
    } catch (err) { setError(err); } finally { setBusy(false); }
  }

  return (
    <form className="form-card boxed" onSubmit={submit} aria-label={title}>
      <h3>{title}</h3>
      <p className="muted small">{t("uploads.kinds.samples", { names: kind.samples.map((s) => s.name ?? s.ref).join(", ") })}</p>
      <ErrorNotice error={error} />
      <Select label={t("uploads.kinds.model")} required value={model} onChange={(e) => setModel(e.target.value)} options={options} />
      {model === NEW && (
        <div className="field-row">
          <Field label={t("uploads.kinds.manufacturer")} required value={fresh.manufacturer} onChange={(e) => setFresh({ ...fresh, manufacturer: e.target.value })} />
          <Field label={t("uploads.kinds.modelName")} required value={fresh.model} onChange={(e) => setFresh({ ...fresh, model: e.target.value })} />
          <Select label={t("uploads.kinds.unit")} value={fresh.unit} onChange={(e) => setFresh({ ...fresh, unit: e.target.value as "L" | "m3" })}
            options={[{ value: "L", label: t("uploads.kinds.litres") }, { value: "m3", label: t("uploads.kinds.m3") }]} />
        </div>
      )}
      {sample?.name && /\D/.test(sample.name) && (
        <label className="check"><input type="checkbox" checked={digits} onChange={(e) => setDigits(e.target.checked)} />
          {t("uploads.kinds.digits", { name: sample.name })}</label>
      )}
      {kind.meter_model_id && <p className="muted small">{t("uploads.kinds.changeHint")}</p>}
      <div className="row">
        <Button type="submit" variant="primary" disabled={busy || !model}>{t(onCancel ? "common.save" : "uploads.kinds.save")}</Button>
        {onCancel && <Button onClick={onCancel}>{t("common.cancel")}</Button>}
      </div>
    </form>
  );
}

function Totals({ data }: { data: UploadsData }) {
  const messages = data.files.reduce((n, f) => n + f.accepted, 0);
  const tile = (label: MessageKey, value: number, to: string) => (
    <div className="tile"><div className="tile-label">{t(label)}</div><div className="tile-value"><Link to={to}>{value.toLocaleString("en-GB")}</Link></div></div>);
  return (
    <div className="tiles apart" aria-label={t("uploads.totals")} role="group">
      {tile("uploads.total.meters", data.totals.meters, "/meters")}
      {tile("uploads.total.messages", messages, "/messages")}
      {tile("uploads.total.gateways", data.totals.gateways, "/gateways?days=366")}
    </div>
  );
}

function Progress({ files }: { files: UploadFile[] }) {
  const all = files.filter((f) => f.status !== "needs_model").reduce((n, f) => n + f.accepted + f.duplicates + f.rejected + f.pending, 0);
  const left = files.filter((f) => f.status !== "needs_model").reduce((n, f) => n + f.pending, 0);
  const number = (n: number) => n.toLocaleString("en-GB");
  return (
    <p>
      <progress max={all || 1} value={all - left} aria-label={t("uploads.progress")} />{" "}
      {t("uploads.background", { done: number(all - left), total: number(all) })}
    </p>
  );
}

function Files({ files, tz }: { files: UploadFile[]; tz?: string }) {
  return (
    <table className="data" aria-label={t("uploads.files")}>
      <thead><tr>
        <th>{t("uploads.file")}</th><th>{t("uploads.meters")}</th><th>{t("uploads.messages")}</th><th>{t("uploads.status")}</th>
        <th className="wide-only">{t("uploads.added")}</th>
      </tr></thead>
      <tbody>{files.map((f) => <FileRow key={f.id} f={f} tz={tz} />)}</tbody>
    </table>
  );
}

function FileRow({ f, tz }: { f: UploadFile; tz?: string }) {
  const total = f.accepted + f.duplicates + f.rejected + f.pending;
  const done = total - f.pending;
  const noted = f.devices.filter((d) => d.problem);
  const notes = [
    f.duplicates > 0 && t("uploads.duplicates", { n: f.duplicates }),
    f.rejected + f.records_unreadable > 0 && t("uploads.rejected", { n: f.rejected + f.records_unreadable }),
  ].filter(Boolean);
  return (
    <tr>
      <td><span className="mono">{f.file_name}</span>
        <div className="muted small">{formatDate(f.first_at, tz)} – {formatDate(f.last_at, tz)}</div></td>
      <td>
        {f.devices.slice(0, 5).map((d) => <div key={d.ref}>
          {d.meter_id ? <Link to={`/meters/${d.meter_id}`}>{d.meter_number ?? d.ref}</Link> : <span className="muted">{d.name ?? d.ref}</span>}</div>)}
        {f.devices.length > 5 && <div className="muted">{t("uploads.more", { n: f.devices.length - 5 })}</div>}
        {noted.map((d) => <div key={d.ref} className="small problem">{d.meter_number ?? d.name ?? d.ref}: {problemText(d.problem!)}</div>)}
      </td>
      <td>{f.accepted.toLocaleString("en-GB")}{notes.map((n) => <div key={String(n)} className="muted small">{n}</div>)}</td>
      <td><span className={STATUS_TAG[f.status]}>{t(`uploads.status.${f.status}` as MessageKey)}</span>
        {f.status === "processing" && total > 0 && <div><progress max={total} value={done} aria-label={t("uploads.progressOf", { file: f.file_name })} />{" "}
          <span className="small">{Math.floor((done * 100) / total)}%</span></div>}</td>
      <td className="wide-only">{formatInstant(f.uploaded_at, tz)}{f.uploaded_by_name && <div className="muted small">{f.uploaded_by_name}</div>}</td>
    </tr>
  );
}

const PROBLEMS = ["serial_ambiguous", "registered_elsewhere", "other_model", "conflicts_with_records"];
const problemText = (code: string) => PROBLEMS.includes(code) ? t(`uploads.problem.${code}` as MessageKey) : errorText(code);
