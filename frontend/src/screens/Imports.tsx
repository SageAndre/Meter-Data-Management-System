// History imports (I4): upload a file of network-server envelopes for an integration, process it, follow its
// progress and read why lines were rejected. Everything here needs import.run; the API refuses otherwise.
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { ApiError, api, call, readCookie } from "../api/client";
import type { ImportDetail, ImportFile, ImportRecord, Integration } from "../api/types";
import { useSession } from "../auth/session";
import { Button, ErrorNotice, Loading, Notice, Select } from "../components/ui";
import { CloseDetail, SortHeader, SplitView, sortRows, useKeepQuery, useSort } from "../components/workspace";
import { formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";

const CHANGED = "mdms:imports-changed";
const changed = () => window.dispatchEvent(new Event(CHANGED));
const POLL_MS = 2000;
const active = (f: ImportFile) => f.running || f.status === "processing";
const statusLabel = (s: string) => t(`imports.status.${s}` as MessageKey);

export async function uploadImport(file: File, integrationId: string): Promise<{ id: string; records_total: number; duplicate: boolean }> {
  const form = new FormData();
  form.append("file", file);
  form.append("integration_id", integrationId);
  // A plain fetch: the browser sets the multipart boundary itself. CSRF is the same double submit as everywhere.
  let r: Response;
  try {
    r = await globalThis.fetch("/api/imports", { method: "POST", body: form, credentials: "same-origin",
      headers: { "X-CSRF-Token": decodeURIComponent(readCookie("mdms_csrf") ?? "") } });
  } catch { throw new ApiError(0, "network"); }
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(r.status, body.error ?? "generic", body.message);
  return body;
}

export function Imports() {
  return <SplitView list={<ImportList />} />;
}

function ImportList() {
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const keep = useKeepQuery();
  const [sort, onSort] = useSort("-uploaded");
  const [rows, setRows] = useState<ImportFile[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const selected = useMatch("/integrations/imports/:id")?.params.id;
  const load = useCallback(() => {
    call<{ imports: ImportFile[] }>(api.GET("/api/imports")).then((r) => { setRows(r.imports); setError(null); }, setError);
  }, []);
  useEffect(() => {
    load();
    window.addEventListener(CHANGED, load);
    return () => window.removeEventListener(CHANGED, load);
  }, [load]);
  const busy = rows?.some(active);
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(load, POLL_MS * 2);
    return () => clearInterval(timer);
  }, [busy, load]);
  const sorted = rows && sortRows(rows, sort, (f, k) => ({
    file: f.file_name, integration: f.integration_name, status: f.status, records: f.records_total, rejected: f.records_rejected,
    uploaded: f.uploaded_at,
  } as Record<string, string | number | null>)[k]);
  return (
    <>
      <div className="pane-head">
        <h1>{t("imports.title")}</h1>
        {can("import.run") && <Link className="btn btn-primary" to={keep("/integrations/imports/new")}>{t("imports.upload.title")}</Link>}
      </div>
      <p className="muted wide-only">{t("imports.intro")}</p>
      <p><Link to="/integrations">{t("imports.backToIntegrations")}</Link></p>
      <ErrorNotice error={error} />
      {!sorted ? (!error && <Loading />) : sorted.length === 0 ? <p className="muted">{t("imports.none")}</p> : (
        <table className="data" aria-label={t("imports.title")}>
          <thead><tr>
            <SortHeader label={t("imports.file")} k="file" sort={sort} onSort={onSort} />
            <SortHeader label={t("imports.integration")} k="integration" sort={sort} onSort={onSort} className="wide-only" />
            <SortHeader label={t("imports.status")} k="status" sort={sort} onSort={onSort} />
            <SortHeader label={t("imports.records")} k="records" sort={sort} onSort={onSort} />
            <SortHeader label={t("imports.rejected")} k="rejected" sort={sort} onSort={onSort} />
            <SortHeader label={t("imports.uploaded")} k="uploaded" sort={sort} onSort={onSort} className="wide-only" />
          </tr></thead>
          <tbody>{sorted.map((f) => (
            <tr key={f.id} className={f.id === selected ? "selected" : undefined} aria-selected={f.id === selected}>
              <td><Link to={keep(`/integrations/imports/${f.id}`)} className="mono">{f.file_name}</Link></td>
              <td className="wide-only">{f.integration_name ?? t("common.none")}</td>
              <td>{statusLabel(f.status)}{f.running ? ` · ${t("imports.running")}` : ""}</td>
              <td>{f.records_total ?? t("common.none")}</td>
              <td>{f.records_rejected || t("common.none")}</td>
              <td className="wide-only">{formatInstant(f.uploaded_at, tz)}</td>
            </tr>))}</tbody>
        </table>
      )}
    </>
  );
}

export function UploadImport() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [integrations, setIntegrations] = useState<Integration[] | null>(null);
  const [integration, setIntegration] = useState(params.get("integration") ?? "");
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    call<{ integrations: Integration[] }>(api.GET("/api/integrations")).then((r) => {
      const usable = r.integrations.filter((i) => i.status === "active");
      setIntegrations(usable);
      setIntegration((cur) => (usable.some((i) => i.id === cur) ? cur : usable[0]?.id ?? ""));
    }, setError);
  }, []);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!file || !integration) return;
    setError(null);
    setBusy(true);
    try {
      const r = await uploadImport(file, integration);
      changed();
      navigate(`/integrations/imports/${r.id}${r.duplicate ? "?duplicate=1" : ""}`);
    } catch (err) { setError(err); } finally { setBusy(false); }
  }

  return (
    <form onSubmit={submit} aria-label={t("imports.upload.title")}>
      <div className="pane-head"><h2>{t("imports.upload.title")}</h2><CloseDetail to="/integrations/imports" /></div>
      <p className="muted">{t("imports.upload.intro")}</p>
      <ErrorNotice error={error} />
      {!integrations ? (!error && <Loading />) : integrations.length === 0 ? <Notice kind="warning">{t("imports.upload.noIntegration")}</Notice> : (
        <>
          <Select label={t("imports.integration")} value={integration} onChange={(e) => setIntegration(e.target.value)}
            options={integrations.map((i) => ({ value: i.id, label: `${i.name} (${i.integration_type})` }))} />
          <div className="field">
            <label htmlFor="import-file">{t("imports.upload.file")}</label>
            <input id="import-file" type="file" accept=".jsonl,.ndjson,.json,.txt,application/x-ndjson,application/json,text/plain"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
            <span className="hint">{t("imports.upload.hint")}</span>
          </div>
          <Button type="submit" variant="primary" disabled={!file || !integration || busy}>
            {busy ? t("imports.upload.busy") : t("imports.upload.submit")}
          </Button>
        </>
      )}
    </form>
  );
}

export function ImportPane() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const [detail, setDetail] = useState<ImportDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [actionError, setActionError] = useState<unknown>(null);
  const load = useCallback(() => {
    if (!id) return;
    call<ImportDetail>(api.GET("/api/imports/{file_id}", { params: { path: { file_id: id } } }))
      .then((d) => { setDetail(d); setError(null); }, setError);
  }, [id]);
  useEffect(() => { setDetail(null); load(); }, [load]);
  const running = detail ? active(detail.import) : false;
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(load, POLL_MS);
    return () => clearInterval(timer);
  }, [running, load]);
  const wasRunning = useWasRunning(running);
  useEffect(() => { if (wasRunning) changed(); }, [wasRunning]);

  async function processNow() {
    if (!id) return;
    setActionError(null);
    try {
      await call(api.POST("/api/imports/{file_id}/process", { params: { path: { file_id: id } } }));
      load();
      changed();
    } catch (err) { setActionError(err); }
  }

  if (error) return <><div className="pane-head"><span /><CloseDetail to="/integrations/imports" /></div><ErrorNotice error={error} /></>;
  if (!detail) return <Loading />;
  const f = detail.import;
  const total = f.records_total ?? 0;
  const done = total - f.records_pending;
  const percent = total ? Math.floor((done * 100) / total) : 0;
  return (
    <section aria-label={f.file_name}>
      <div className="pane-head"><h1 className="mono">{f.file_name}</h1><CloseDetail to="/integrations/imports" /></div>
      {params.get("duplicate") && <Notice kind="info">{t("imports.duplicateFile")}</Notice>}
      <p className="muted">
        {f.integration_name ?? t("common.none")} · <span className="mono">{f.format}</span> · {t("imports.uploadedBy",
          { when: formatInstant(f.uploaded_at, tz), who: f.uploaded_by_name ?? t("common.none") })}
      </p>
      <ErrorNotice error={actionError} />
      <dl className="facts">
        <dt>{t("imports.status")}</dt><dd>{statusLabel(f.status)}{f.running ? ` · ${t("imports.running")}` : ""}</dd>
        <dt>{t("imports.progress")}</dt>
        <dd>
          <progress max={total || 1} value={done} aria-label={t("imports.progress")} /> {t("imports.progressText", { done, total, percent })}
        </dd>
        <dt>{t("imports.accepted")}</dt><dd>{f.records_accepted}</dd>
        <dt>{t("imports.duplicates")}</dt><dd>{f.records_duplicate}</dd>
        <dt>{t("imports.rejected")}</dt><dd>{f.records_rejected}</dd>
        <dt>{t("imports.pending")}</dt><dd>{f.records_pending}</dd>
      </dl>
      {can("import.run") && f.records_pending > 0 && !f.running && (
        <p>
          <Button variant="primary" onClick={processNow}>{done ? t("imports.resume") : t("imports.process")}</Button>{" "}
          <span className="hint">{t("imports.processHint")}</span>
        </p>
      )}
      {detail.message_outcomes.length > 0 && (
        <>
          <h2>{t("imports.outcomes")}</h2>
          <p className="muted">{t("imports.outcomesIntro")}</p>
          <table className="data" aria-label={t("imports.outcomes")}>
            <thead><tr><th>{t("imports.resolution")}</th><th>{t("imports.decoding")}</th><th>{t("imports.messages")}</th></tr></thead>
            <tbody>{detail.message_outcomes.map((o) => (
              <tr key={`${o.resolution}/${o.decoding}`}><td>{o.resolution}</td><td>{o.decoding}</td><td>{o.messages}</td></tr>))}</tbody>
          </table>
          <p><Link to={`/messages?integration_id=${f.integration_id ?? ""}`}>{t("imports.openMessages")}</Link></p>
        </>
      )}
      {f.records_rejected > 0 && <RejectedRecords fileId={f.id} reasons={detail.rejection_reasons} />}
    </section>
  );
}

function useWasRunning(running: boolean): boolean {
  const [prev, setPrev] = useState(running);
  const [ended, setEnded] = useState(false);
  if (prev !== running) {
    setPrev(running);
    setEnded(prev && !running);
  }
  return ended;
}

function RejectedRecords({ fileId, reasons }: { fileId: string; reasons: ImportDetail["rejection_reasons"] }) {
  const [rows, setRows] = useState<ImportRecord[]>([]);
  const [more, setMore] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const page = useCallback((after: number) => {
    call<{ records: ImportRecord[] }>(api.GET("/api/imports/{file_id}/records",
      { params: { path: { file_id: fileId }, query: { outcome: "rejected", after, limit: 50 } } }))
      .then((r) => { setRows((cur) => (after ? [...cur, ...r.records] : r.records)); setMore(r.records.length === 50); }, setError);
  }, [fileId]);
  useEffect(() => page(0), [page]);
  return (
    <>
      <h2>{t("imports.rejectedTitle")}</h2>
      <ul className="plain">{reasons.map((r) => (
        <li key={r.reason}><span className="mono">{r.reason}</span>: {r.records}</li>))}</ul>
      <ErrorNotice error={error} />
      <table className="data" aria-label={t("imports.rejectedTitle")}>
        <thead><tr><th>{t("imports.line")}</th><th>{t("imports.reason")}</th><th className="wide-only">{t("imports.lineStart")}</th></tr></thead>
        <tbody>{rows.map((r) => (
          <tr key={r.id}>
            <td>{r.record_number}</td>
            <td>{r.error}</td>
            <td className="mono wide-only" title={r.line_start}>{r.line_start.slice(0, 120)}</td>
          </tr>))}</tbody>
      </table>
      {more && rows.length > 0 && <Button onClick={() => page(rows[rows.length - 1].record_number)}>{t("common.next")}</Button>}
    </>
  );
}
