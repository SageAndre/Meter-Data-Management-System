// Decoder workbench (A4+U3): definitions beside their detail, and a version page to write, try,
// test, review and assign a version. Definitions are data: nothing here knows a manufacturer or fPort.
// The database keeps every rule (second person, passing run, frozen content, per-field approval).
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate, useParams } from "react-router-dom";
import { api, call } from "../api/client";
import type {
  DecodedField, DecoderDetail, DecoderRow, DecoderStatus, DecoderVersionDetail, MeterModel, RunResult, TrialResult, ValidationIssue,
} from "../api/types";
import { useSession } from "../auth/session";
import { Button, ErrorNotice, Field, Loading, Notice, Select } from "../components/ui";
import { CloseDetail, SplitView, useKeepQuery } from "../components/workspace";
import { formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";
import { FieldsTable, PayloadBytes, evidenceLabel } from "./MessageDetail";

export function StatusTag({ status }: { status: DecoderStatus | null }) {
  if (!status) return <span className="muted">—</span>;
  const tone = { draft: "tag-muted", tested: "tag-warning", approved: "tag-good", withdrawn: "tag-muted", retired: "tag-muted" }[status];
  return <span className={`tag ${tone}`}>{t(`decoders.status.${status}` as MessageKey)}</span>;
}

export function Decoders() {
  return <SplitView list={<DecoderList />} />;
}

function DecoderList() {
  const { can } = useSession();
  const [rows, setRows] = useState<DecoderRow[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const keep = useKeepQuery();
  const selected = useMatch("/decoders/:id/*")?.params.id;
  useEffect(() => {
    call<{ decoders: DecoderRow[] }>(api.GET("/api/decoders")).then((b) => setRows(b.decoders), setError);
  }, [selected]);
  return (
    <>
      <div className="pane-head">
        <h1>{t("decoders.title")}</h1>
        {can("decoder.author") && <Link className="btn btn-primary" to={keep("/decoders/new")}>{t("decoders.new")}</Link>}
      </div>
      <p className="muted wide-only">{t("decoders.intro")}</p>
      <ErrorNotice error={error} />
      {!rows ? (!error && <Loading />) : rows.length === 0 ? <p className="muted">{t("decoders.none")}</p> : (
        <table className="data">
          <thead><tr><th>{t("decoders.name")}</th><th className="wide-only">{t("decoders.manufacturer")}</th>
            <th>{t("decoders.latest")}</th><th>{t("decoders.assigned")}</th></tr></thead>
          <tbody>{rows.map((d) => (
            <tr key={d.id} className={d.id === selected ? "selected" : undefined} aria-selected={d.id === selected}>
              <td><Link to={keep(`/decoders/${d.id}`)}>{d.name}</Link>
                <div className="muted mono">{d.key}{d.platform && <> · {t("decoders.platform")}</>}</div></td>
              <td className="wide-only">{d.manufacturer}</td>
              <td>{d.latest_version ? <><span className="mono">{d.latest_version}</span> <StatusTag status={d.latest_status} /></> : "—"}</td>
              <td>{d.active_assignments}</td>
            </tr>))}</tbody>
        </table>
      )}
    </>
  );
}

export function NewDecoder() {
  const navigate = useNavigate();
  const keep = useKeepQuery();
  const [makers, setMakers] = useState<{ id: string; name: string }[]>([]);
  const [form, setForm] = useState({ key: "", name: "", manufacturer_id: "", payload_protocol_key: "", description: "" });
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    call<{ manufacturers: { id: string; name: string }[] }>(api.GET("/api/catalog/manufacturers")).then((b) => setMakers(b.manufacturers), setError);
  }, []);
  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const r = await call<{ id: string }>(api.POST("/api/decoders", { body: { ...form, description: form.description || null } }));
      navigate(keep(`/decoders/${r.id}`));
    } catch (err) { setError(err); }
  }
  return (
    <form onSubmit={submit} aria-label={t("decoders.new")}>
      <div className="pane-head"><h1>{t("decoders.new")}</h1><CloseDetail to="/decoders" /></div>
      <ErrorNotice error={error} />
      <Field label={t("decoders.name")} required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
      <Field label={t("decoders.key")} required className="mono" value={form.key} onChange={(e) => setForm({ ...form, key: e.target.value })} />
      <Select label={t("decoders.manufacturer")} required value={form.manufacturer_id} onChange={(e) => setForm({ ...form, manufacturer_id: e.target.value })}
        options={[{ value: "", label: "—" }, ...makers.map((m) => ({ value: m.id, label: m.name }))]} />
      <Field label={t("decoders.protocol")} required className="mono" value={form.payload_protocol_key}
        onChange={(e) => setForm({ ...form, payload_protocol_key: e.target.value })} />
      <Field label={t("decoders.description")} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
      <Button variant="primary" type="submit">{t("decoders.create")}</Button>
    </form>
  );
}

function useDecoder(id: string | undefined) {
  const [d, setD] = useState<DecoderDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const load = useCallback(async () => {
    if (!id) return;
    try { setD(await call<DecoderDetail>(api.GET("/api/decoders/{definition_id}", { params: { path: { definition_id: id } } }))); }
    catch (e) { setError(e); }
  }, [id]);
  useEffect(() => { setD(null); setError(null); load(); }, [load]);
  return { d, error, setError, load };
}

export function DecoderPane() {
  const { id } = useParams();
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const keep = useKeepQuery();
  const navigate = useNavigate();
  const { d, error, setError, load } = useDecoder(id);
  const [done, setDone] = useState<string | null>(null);
  const [vector, setVector] = useState("");
  const [sourceKind, setSourceKind] = useState("constructed");
  const [newDoc, setNewDoc] = useState("");

  async function act(f: () => Promise<unknown>, message?: string) {
    setError(null); setDone(null);
    try { await f(); if (message) setDone(message); await load(); return true; } catch (e) { setError(e); return false; }
  }

  if (!d) return error ? <><div className="pane-head"><span /><CloseDetail to="/decoders" /></div><ErrorNotice error={error} /></> : <Loading />;
  const frozen = d.test_cases.filter((c) => c.status === "frozen");
  const author = can("decoder.author") && !d.definition.platform;
  return (
    <article aria-label={t("decoders.title")}>
      <div className="pane-head"><h1>{d.definition.name}</h1><CloseDetail to="/decoders" /></div>
      <p className="muted"><span className="mono">{d.definition.key}</span> · {d.definition.manufacturer} · {t("decoders.protocol")} <span className="mono">{d.definition.payload_protocol_key}</span></p>
      {d.definition.description && <p>{d.definition.description}</p>}
      <ErrorNotice error={error} />
      {done && <Notice kind="success">{done}</Notice>}

      <h2>{t("decoders.versions")}</h2>
      {d.versions.length === 0 ? <p className="muted">{t("decoders.noVersions")}</p> : (
        <table className="data">
          <thead><tr><th>{t("decoders.version")}</th><th>{t("decoders.status")}</th><th>{t("decoders.author")}</th><th>{t("decoders.approver")}</th></tr></thead>
          <tbody>{d.versions.map((v) => (
            <tr key={v.id}>
              <td><Link className="mono" to={keep(`/decoders/${d.definition.id}/versions/${v.id}`)}>{v.version}</Link></td>
              <td><StatusTag status={v.status} /></td>
              <td>{v.authored_by_name ?? "—"}</td>
              <td>{v.approved_by_name ? <>{v.approved_by_name}<div className="muted">{formatInstant(v.approved_at, tz)}</div></> : "—"}</td>
            </tr>))}</tbody>
        </table>
      )}
      {author && (
        <details>
          <summary>{t("decoders.newVersion")}</summary>
          <p className="muted">{t("decoders.newVersionHint")}</p>
          <textarea aria-label={t("decoders.newVersion")} className="mono code-input" rows={10} value={newDoc} onChange={(e) => setNewDoc(e.target.value)} />
          <Button variant="primary" onClick={() => act(async () => {
            const r = await call<{ id: string }>(api.POST("/api/decoders/{definition_id}/versions",
              { params: { path: { definition_id: d.definition.id } }, body: { document: JSON.parse(newDoc) } }));
            navigate(keep(`/decoders/${d.definition.id}/versions/${r.id}`));
          })}>{t("decoders.newVersion")}</Button>
        </details>
      )}

      <h2>{t("decoders.tests")}</h2>
      <p className="muted">{t("decoders.testsHint")}</p>
      {d.test_cases.length === 0 ? <p className="muted">{t("decoders.noTests")}</p> : (
        <table className="data">
          <thead><tr><th>{t("decoders.case")}</th><th>{t("decoders.fport")}</th><th>{t("version.try.payload")}</th><th>{t("decoders.source")}</th><th>{t("decoders.status")}</th></tr></thead>
          <tbody>{d.test_cases.map((c) => (
            <tr key={c.id}>
              <td><span className="mono">{c.vector_id}</span> r{c.revision}{c.description && <div className="muted">{c.description}</div>}</td>
              <td>{c.fport ?? "—"}</td>
              <td className="mono break">{c.payload_hex?.toUpperCase()}</td>
              <td>{t(`decoders.sourceKind.${c.source_kind}` as MessageKey)}</td>
              <td>{c.status === "frozen" ? t("decoders.freeze") + " ✓" : author
                ? <Button onClick={() => act(() => call(api.POST("/api/decoder-test-cases/{case_id}/freeze", { params: { path: { case_id: c.id } } })))}>{t("decoders.freeze")}</Button>
                : c.status}</td>
            </tr>))}</tbody>
        </table>
      )}
      {author && (
        <>
          {frozen.length > 0 && (
            <Button onClick={() => act(() => call(api.POST("/api/decoders/{definition_id}/suites",
              { params: { path: { definition_id: d.definition.id } }, body: { case_ids: frozen.map((c) => c.id) } })))}>
              {t("decoders.makeSuite")} ({frozen.length})</Button>
          )}
          <details>
            <summary>{t("decoders.addCase")}</summary>
            <textarea aria-label={t("decoders.vector")} className="mono code-input" rows={8} value={vector} onChange={(e) => setVector(e.target.value)}
              placeholder='{"id": "...", "revision": 1, "input": {"fport": 10, "payload_hex": "..."}, "expected": {"outcome": "ok", "fields": {}}}' />
            <Select label={t("decoders.source")} value={sourceKind} onChange={(e) => setSourceKind(e.target.value)}
              options={["constructed", "sample_record", "document"].map((k) => ({ value: k, label: t(`decoders.sourceKind.${k}` as MessageKey) }))} />
            <Button variant="primary" onClick={() => act(async () => {
              await call(api.POST("/api/decoders/{definition_id}/test-cases", { params: { path: { definition_id: d.definition.id } },
                body: { vector: JSON.parse(vector), source_kind: sourceKind as "constructed" } }));
              setVector("");
            })}>{t("decoders.addCase")}</Button>
          </details>
        </>
      )}
      {d.suites.length > 0 && (
        <p className="muted">{t("decoders.suites")}: {d.suites.map((s) => `${t("decoders.suite", { n: s.suite_revision })} (${t("decoders.cases", { n: s.case_ids.length })}${s.id === d.newest_frozen_suite_id ? ", " + t("decoders.newest") : ""})`).join(" · ")}</p>
      )}

      <h2>{t("decoders.assignments")}</h2>
      {d.assignments.length === 0 ? <p className="muted">{t("decoders.noAssignments")}</p> : (
        <table className="data">
          <thead><tr><th>{t("decoders.meterModel")}</th><th>{t("decoders.fport")}</th><th>{t("decoders.version")}</th><th>{t("decoders.from")}</th><th>{t("decoders.until")}</th></tr></thead>
          <tbody>{d.assignments.map((a) => (
            <tr key={a.id}>
              <td>{a.meter_model ?? <span className="mono">{a.meter_model_key}</span>}</td>
              <td>{a.selector_key === "*" ? t("decoders.anyFport") : a.selector_key}</td>
              <td className="mono">{a.version}</td>
              <td>{formatInstant(a.valid_from, tz)}</td>
              <td>{a.valid_to ? formatInstant(a.valid_to, tz) : can("decoder.assign") && a.scope === "tenant"
                ? <Button onClick={() => { const reason = window.prompt(t("decoders.endReason")); if (reason) act(() => call(api.POST("/api/decoder-assignments/{assignment_id}/end", { params: { path: { assignment_id: a.id } }, body: { reason } }))); }}>{t("decoders.end")}</Button>
                : t("decoders.open")}</td>
            </tr>))}</tbody>
        </table>
      )}
    </article>
  );
}

const TABS = ["document", "try", "tests", "review"] as const;
type Tab = (typeof TABS)[number];

export function DecoderVersionPane() {
  const { id, vid } = useParams();
  const { can } = useSession();
  const keep = useKeepQuery();
  const [v, setV] = useState<DecoderVersionDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [tab, setTab] = useState<Tab>("document");
  const [text, setText] = useState("");
  const load = useCallback(async () => {
    try {
      const b = await call<DecoderVersionDetail>(api.GET("/api/decoder-versions/{version_id}", { params: { path: { version_id: vid! } } }));
      setV(b);
      setText((old) => old || JSON.stringify(b.version.document, null, 2));
    } catch (e) { setError(e); }
  }, [vid]);
  useEffect(() => { setV(null); setText(""); setError(null); load(); }, [load]);

  if (!v) return error ? <><div className="pane-head"><span /><CloseDetail to={`/decoders/${id}`} /></div><ErrorNotice error={error} /></> : <Loading />;
  const editable = v.version.status === "draft" && can("decoder.author") && !v.definition.platform;
  const saved = JSON.stringify(v.version.document, null, 2);
  let parsed: Record<string, unknown> | null = null;
  try { parsed = JSON.parse(text); } catch { parsed = null; }
  const unsaved = editable && text !== saved;
  return (
    <article aria-label={t("decoders.version")}>
      <div className="pane-head">
        <h1>{v.definition.name} <span className="mono">{v.version.version}</span> <StatusTag status={v.version.status} /></h1>
        <CloseDetail to={`/decoders/${id}`} />
      </div>
      <p className="muted"><Link to={keep(`/decoders/${id}`)}>{t("decoders.versions")}</Link> · {t("version.sha")} <span className="mono">{v.version.content_sha256.slice(0, 16)}…</span>
        {" · "}{t("decoders.author")} {v.version.authored_by_name ?? "—"}</p>
      <div className="segmented" role="tablist" aria-label={t("decoders.version")}>
        {TABS.map((k) => <button key={k} type="button" role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>
          {t(`version.tab.${k}` as MessageKey)}</button>)}
      </div>
      {tab === "document" && <DocumentTab v={v} text={text} setText={setText} editable={editable} parsed={parsed} reload={load} />}
      {tab === "try" && <TryTab v={v} document={unsaved && parsed ? parsed : null} />}
      {tab === "tests" && <TestsTab v={v} reload={load} />}
      {tab === "review" && <ReviewTab v={v} reload={load} />}
    </article>
  );
}

function Issues({ issues }: { issues: ValidationIssue[] }) {
  if (issues.length === 0) return <Notice kind="success">{t("version.valid")}</Notice>;
  const bad = issues.some((i) => i.severity === "error");
  return (
    <section aria-label={t("version.issues")}>
      {bad && <Notice kind="error">{t("version.invalid")}</Notice>}
      <ul className="issues">{issues.map((i, n) => (
        <li key={n}><span className={`tag ${i.severity === "error" ? "tag-danger" : "tag-warning"}`}>{i.severity}</span>{" "}
          <span className="mono">{i.path}</span> <span className="muted">[{i.rule}]</span> {i.message}</li>))}</ul>
    </section>
  );
}

function DocumentTab({ v, text, setText, editable, parsed, reload }: { v: DecoderVersionDetail; text: string; setText: (s: string) => void;
  editable: boolean; parsed: Record<string, unknown> | null; reload: () => Promise<void> }) {
  const navigate = useNavigate();
  const keep = useKeepQuery();
  const { can } = useSession();
  const [issues, setIssues] = useState<ValidationIssue[]>(v.issues);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<string | null>(null);
  const [number, setNumber] = useState("");
  const jsonError = useMemo(() => { try { JSON.parse(text); return null; } catch (e) { return (e as Error).message; } }, [text]);

  async function validate() {
    if (!parsed) return;
    setError(null); setDone(null);
    try { setIssues((await call<{ issues: ValidationIssue[] }>(api.POST("/api/decoders/validate", { body: { document: parsed } }))).issues); }
    catch (e) { setError(e); }
  }
  async function save() {
    if (!parsed) return;
    setError(null); setDone(null);
    try {
      await call(api.PUT("/api/decoder-versions/{version_id}", { params: { path: { version_id: v.version.id } }, body: { document: parsed } }));
      setDone(t("version.saved")); setIssues([]); await reload();
    } catch (e) { setError(e); await validate(); }
  }
  async function copy() {
    setError(null);
    try {
      const doc = { ...(parsed ?? v.version.document), version: number };
      const r = await call<{ id: string }>(api.POST("/api/decoders/{definition_id}/versions",
        { params: { path: { definition_id: v.definition.id } }, body: { document: doc } }));
      navigate(keep(`/decoders/${v.definition.id}/versions/${r.id}`));
    } catch (e) { setError(e); }
  }
  return (
    <section aria-label={t("version.tab.document")}>
      {!editable && <p className="muted">{v.version.status === "draft" ? t("version.notAuthor") : t("version.frozen")}</p>}
      <textarea aria-label={t("version.tab.document")} className="mono code-input" rows={24} value={text} readOnly={!editable}
        onChange={(e) => setText(e.target.value)} spellCheck={false} />
      {jsonError && <Notice kind="error">{t("version.badJson", { message: jsonError })}</Notice>}
      <ErrorNotice error={error} />
      {done && <Notice kind="success">{done}</Notice>}
      <div className="row">
        <Button onClick={validate} disabled={!parsed}>{t("version.validate")}</Button>
        {editable && <Button variant="primary" onClick={save} disabled={!parsed}>{t("version.save")}</Button>}
      </div>
      <Issues issues={issues} />
      {can("decoder.author") && !v.definition.platform && (
        <details>
          <summary>{t("version.copy")}</summary>
          <div className="row" style={{ alignItems: "flex-end" }}>
            <Field label={t("version.newNumber")} className="mono" value={number} placeholder="1.0.1" onChange={(e) => setNumber(e.target.value)} />
            <Button variant="primary" onClick={copy} disabled={!/^\d+\.\d+\.\d+$/.test(number) || !parsed}>{t("decoders.newVersion")}</Button>
          </div>
        </details>
      )}
    </section>
  );
}

function TryTab({ v, document }: { v: DecoderVersionDetail; document: Record<string, unknown> | null }) {
  const [fport, setFport] = useState("");
  const [hex, setHex] = useState("");
  const [message, setMessage] = useState("");
  const [r, setR] = useState<TrialResult | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [picked, setPicked] = useState<DecodedField | null>(null);
  async function run(e: FormEvent) {
    e.preventDefault();
    setError(null); setR(null);
    const body = message.trim() ? { raw_message_id: message.trim(), document } : { fport: Number(fport), payload_hex: hex.replace(/\s+/g, ""), document };
    try { setR(await call<TrialResult>(api.POST("/api/decoder-versions/{version_id}/try", { params: { path: { version_id: v.version.id } }, body }))); }
    catch (err) { setError(err); }
  }
  return (
    <section aria-label={t("version.tab.try")}>
      <p className="muted">{t("version.try.hint")} {document && <strong>{t("version.try.unsaved")}</strong>}</p>
      <form onSubmit={run} className="row" style={{ alignItems: "flex-end", flexWrap: "wrap" }}>
        <Field label={t("decoders.fport")} type="number" min={0} max={255} value={fport} onChange={(e) => setFport(e.target.value)} style={{ width: "6rem" }} />
        <Field label={t("version.try.payload")} className="mono" value={hex} onChange={(e) => setHex(e.target.value)} style={{ minWidth: "20rem" }} />
        <Field label={t("version.try.message")} className="mono" value={message} onChange={(e) => setMessage(e.target.value)} />
        <Button variant="primary" type="submit">{t("version.try.run")}</Button>
      </form>
      <ErrorNotice error={error} />
      {r && (
        <>
          <p>{t("version.try.outcome")}: <strong>{r.output.outcome}</strong> · {t("version.try.frame")}: <span className="mono">{r.output.selection.frame_id ?? "—"}</span>
            {" · "}{t("decoders.fport")} {r.fport}</p>
          <PayloadBytes hex={r.payload_hex} highlight={picked?.byte_range ?? null} />
          {r.output.fields.length > 0 && <FieldsTable fields={r.output.fields} onPick={setPicked} picked={picked?.name ?? null} />}
          <h3>{t("version.try.observations")}</h3>
          {r.output.observations.length === 0 ? <p className="muted">{t("version.try.noObservations")}</p> : (
            <table className="data">
              <tbody>{r.output.observations.map((o, i) => (
                <tr key={i}>
                  <td>{o.kind.replace(/_/g, " ")}</td>
                  <td className="mono">{o.register_code ?? o.measurement_type}</td>
                  <td className="mono">{JSON.stringify(o.value)}{o.unit ? " " + o.unit : ""}</td>
                  <td><span className={`tag evidence-${o.evidence_basis}`}>{evidenceLabel(o.evidence_basis)}</span>
                    {o.warnings.map((w) => <span key={w} className="tag">{w}</span>)}</td>
                </tr>))}</tbody>
            </table>
          )}
          {r.output.warnings.length > 0 && <p className="muted">{t("version.try.warnings")}: {r.output.warnings.join(", ")}</p>}
        </>
      )}
    </section>
  );
}

function TestsTab({ v, reload }: { v: DecoderVersionDetail; reload: () => Promise<void> }) {
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const [last, setLast] = useState<RunResult | null>(null);
  const [error, setError] = useState<unknown>(null);
  async function run() {
    setError(null);
    try {
      setLast(await call<RunResult>(api.POST("/api/decoder-versions/{version_id}/runs", { params: { path: { version_id: v.version.id } }, body: {} })));
      await reload();
    } catch (e) { setError(e); }
  }
  return (
    <section aria-label={t("version.tab.tests")}>
      {!v.newest_frozen_suite_id ? <p className="muted">{t("version.tests.noSuite")}</p>
        : (can("decoder.author") || can("decoder.approve")) && <Button variant="primary" onClick={run}>{t("version.tests.run")}</Button>}
      <ErrorNotice error={error} />
      {last && (
        <>
          <Notice kind={last.outcome === "passed" ? "success" : "error"}>
            {last.outcome === "passed" ? t("version.tests.passed") : t("version.tests.failed")} · {t("decoders.suite", { n: last.suite_revision })}</Notice>
          <ul className="issues">{last.results.filter((x) => !x.passed).flatMap((x) => (x.differences ?? []).map((d, i) => (
            <li key={x.test_case_id + i} className="mono">{t("version.tests.difference", { path: d.path, expected: JSON.stringify(d.expected), actual: JSON.stringify(d.actual) })}</li>)))}</ul>
        </>
      )}
      {v.runs.length === 0 ? <p className="muted">{t("version.tests.none")}</p> : (
        <table className="data">
          <tbody>{v.runs.map((r) => (
            <tr key={r.id}>
              <td>{formatInstant(r.run_at, tz)}</td>
              <td><span className={`tag ${r.outcome === "passed" ? "tag-good" : "tag-danger"}`}>{r.outcome === "passed" ? t("version.tests.passed") : t("version.tests.failed")}</span>
                {!r.current_content && <span className="tag">{t("version.tests.oldContent")}</span>}</td>
              <td>{t("decoders.suite", { n: r.suite_revision })}</td>
              <td>{t("version.tests.result", { passed: r.passed_cases, cases: r.cases })}</td>
              <td className="muted mono">{r.engine_version}</td>
            </tr>))}</tbody>
        </table>
      )}
    </section>
  );
}

function ReviewTab({ v, reload }: { v: DecoderVersionDetail; reload: () => Promise<void> }) {
  const { can } = useSession();
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [fieldReasons, setFieldReasons] = useState<Record<string, string>>({});
  const [models, setModels] = useState<MeterModel[]>([]);
  const [assign, setAssign] = useState({ meter_model_id: "", selector_key: "", reason: "" });
  const status = v.version.status;
  useEffect(() => {
    if (status === "approved" && can("decoder.assign"))
      call<{ meter_models: MeterModel[] }>(api.GET("/api/catalog/meter-models")).then((b) => setModels(b.meter_models), setError);
  }, [status, can]);

  async function act(f: () => Promise<unknown>, message: string) {
    setError(null); setDone(null);
    try { await f(); setDone(message); await reload(); } catch (e) { setError(e); }
  }
  const move = (to: "tested" | "approved" | "withdrawn" | "retired") => act(
    () => call(api.POST("/api/decoder-versions/{version_id}/transition", { params: { path: { version_id: v.version.id } }, body: { to, reason: reason || null } })),
    t("version.review.done", { status: t(`decoders.status.${to}` as MessageKey) }));
  return (
    <section aria-label={t("version.tab.review")}>
      <ErrorNotice error={error} />
      {done && <Notice kind="success">{done}</Notice>}
      {(status === "draft" || status === "tested" || status === "approved") && (
        <Field label={t("version.review.reason")} value={reason} onChange={(e) => setReason(e.target.value)} />
      )}
      {status === "draft" && can("decoder.author") && (
        <p><Button variant="primary" onClick={() => move("tested")}>{t("version.review.markTested")}</Button>{" "}
          <Button onClick={() => move("withdrawn")}>{t("version.review.withdraw")}</Button>
          <span className="muted"> {t("version.review.markTestedHint")}</span></p>
      )}

      <h3>{t("version.inferred")}</h3>
      <p className="muted">{t("version.inferredHint")}</p>
      {v.inferred_register_outputs.length === 0 ? <p className="muted">{t("version.inferredNone")}</p> : (
        <table className="data">
          <tbody>{v.inferred_register_outputs.map((o) => {
            const k = `${o.frame_id}/${o.output_from}`;
            return (
              <tr key={k}>
                <td className="mono">{o.frame_id} · {o.output_from}{o.register_code && <> → {o.register_code}</>}</td>
                <td><span className="tag evidence-inferred">{evidenceLabel("inferred")}</span></td>
                <td>{o.reason ? t("version.inferredApproved", { name: o.approved_by_name ?? "?", reason: o.reason })
                  : status === "tested" && can("decoder.approve") && !v.you_are_author ? (
                    <span className="row">
                      <input aria-label={`${t("version.inferredReason")} ${k}`} placeholder={t("version.inferredReason")} value={fieldReasons[k] ?? ""}
                        onChange={(e) => setFieldReasons({ ...fieldReasons, [k]: e.target.value })} />
                      <Button disabled={!fieldReasons[k]?.trim()} onClick={() => act(() => call(api.POST("/api/decoder-versions/{version_id}/field-approvals",
                        { params: { path: { version_id: v.version.id } }, body: { frame_id: o.frame_id, output_from: o.output_from, reason: fieldReasons[k] } })),
                        t("version.inferredApproved", { name: "you", reason: fieldReasons[k] }))}>{t("version.inferredApprove")}</Button>
                    </span>) : <span className="muted">{t("version.inferredWaiting")}</span>}</td>
              </tr>);
          })}</tbody>
        </table>
      )}

      {status === "tested" && (
        <>
          <h3>{t("version.review.approve")}</h3>
          <p className="muted">{t("version.review.approveHint")}</p>
          {v.you_are_author ? <Notice>{t("version.review.youAreAuthor")}</Notice> : can("decoder.approve") && (
            <p><Button variant="primary" onClick={() => move("approved")}>{t("version.review.approve")}</Button>{" "}
              <Button onClick={() => move("withdrawn")}>{t("version.review.withdraw")}</Button></p>
          )}
        </>
      )}

      <h3>{t("version.assign")}</h3>
      {status !== "approved" ? <p className="muted">{t("version.assignNeedsApproval")}</p> : can("decoder.assign") && (
        <form className="row" style={{ alignItems: "flex-end", flexWrap: "wrap" }} onSubmit={(e) => { e.preventDefault(); act(
          () => call(api.POST("/api/decoder-versions/{version_id}/assignments", { params: { path: { version_id: v.version.id } },
            body: { meter_model_id: assign.meter_model_id, selector_key: assign.selector_key.trim() || "*", reason: assign.reason || null } })),
          t("version.assigned")); }}>
          <Select label={t("decoders.meterModel")} required value={assign.meter_model_id} onChange={(e) => setAssign({ ...assign, meter_model_id: e.target.value })}
            options={[{ value: "", label: "—" }, ...models.map((m) => ({ value: m.id, label: `${m.manufacturer} ${m.model_code}` }))]} />
          <Field label={t("decoders.fport")} value={assign.selector_key} placeholder="*" onChange={(e) => setAssign({ ...assign, selector_key: e.target.value })} style={{ width: "6rem" }} />
          <Field label={t("version.review.reason")} value={assign.reason} onChange={(e) => setAssign({ ...assign, reason: e.target.value })} />
          <Button variant="primary" type="submit">{t("version.assign")}</Button>
        </form>
      )}
      {status === "approved" && <p className="muted">{t("version.assignHint")}</p>}
      {status === "approved" && can("decoder.approve") && (
        <p><Button variant="danger" onClick={() => move("retired")}>{t("version.review.retire")}</Button></p>
      )}
    </section>
  );
}
