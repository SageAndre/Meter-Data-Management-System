// Exceptions (W3, D-63..D-68): a worklist beside the selected exception. Every exception shows its reason,
// the evidence it was raised on (linked to the messages and meters behind it), its severity, when it was
// detected and its history. People acknowledge, resolve or dismiss with a reason; the system closes one
// only on positive clearing evidence, which is shown.
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useMatch, useParams, useSearchParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { ExceptionCategory, ExceptionDetail, ExceptionRow, ExceptionSummary, ExceptionType, Severity } from "../api/types";
import { useSession } from "../auth/session";
import { Button, ErrorNotice, Loading, Notice, Page, Select } from "../components/ui";
import { CloseDetail, SplitView, useKeepQuery } from "../components/workspace";
import { formatAgo, formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";

export const SEVERITIES: Severity[] = ["critical", "warning", "information"];
export const CATEGORIES: ExceptionCategory[] = ["communication", "data_processing", "data_quality", "asset_operations"];
const STATUSES = ["active", "open", "acknowledged", "closed", "all"] as const;
const SEVERITY_TONE: Record<Severity, string> = { critical: "tag-danger", warning: "tag-warning", information: "tag-muted" };
const STATUS_TONE: Record<string, string> = { open: "tag-danger", acknowledged: "tag-warning", resolved: "tag-good", dismissed: "tag-muted" };

export function typeLabel(code: string): string {
  const key = `exception.type.${code}` as MessageKey;
  const text = t(key);
  return text === key ? code.replace(/_/g, " ") : text;
}

export function SeverityTag({ severity }: { severity: Severity }) {
  return <span className={`tag ${SEVERITY_TONE[severity]}`}>{t(`exceptions.severity.${severity}` as MessageKey)}</span>;
}

export function StatusTag({ status }: { status: string }) {
  return <span className={`tag ${STATUS_TONE[status] ?? ""}`}>{t(`exceptions.status.${status}` as MessageKey)}</span>;
}

/** What an exception is about, as links to the meter or the device's messages. */
export function Subject({ e }: { e: ExceptionRow }) {
  if (e.meter_id) {
    return (
      <>
        <Link to={`/meters/${e.meter_id}`}>{e.meter_number ?? e.meter_id.slice(0, 8)}</Link>
        {e.fport != null && <span className="muted"> · {t("exceptions.fport", { n: e.fport })}</span>}
        {e.customer_name && <div className="muted">{e.customer_name}{e.site_name && ` · ${e.site_name}`}</div>}
      </>
    );
  }
  if (e.external_device_ref) {
    return (
      <>
        <span className="mono">{t("exceptions.device", { ref: e.external_device_ref })}</span>
        {e.integration_name && <div className="muted">{e.integration_name}</div>}
      </>
    );
  }
  return <span className="muted">{e.subject_key}</span>;
}

export function Exceptions() {
  return <SplitView list={<ExceptionList />} />;
}

function ExceptionList() {
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const [params, setParams] = useSearchParams();
  const [rows, setRows] = useState<ExceptionRow[] | null>(null);
  const [total, setTotal] = useState(0);
  const [summary, setSummary] = useState<ExceptionSummary | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [ran, setRan] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [q, setQ] = useState(params.get("q") ?? "");
  const keep = useKeepQuery();
  const selected = useMatch("/exceptions/:id")?.params.id;
  const status = (params.get("status") || "active") as (typeof STATUSES)[number];
  const category = params.get("category") || "";
  const severity = params.get("severity") || "";
  const type = params.get("type") || "";
  const listKey = [status, category, severity, type, params.get("q") ?? "", params.get("v") ?? ""].join("|");

  const load = useCallback(async () => {
    setError(null);
    try {
      const query = { status, category: category || undefined, severity: (severity || undefined) as Severity | undefined,
        type: type || undefined, q: params.get("q") || undefined };
      const [list, sum] = await Promise.all([
        call<{ items: ExceptionRow[]; total: number }>(api.GET("/api/exceptions", { params: { query } })),
        call<ExceptionSummary>(api.GET("/api/exceptions/summary")),
      ]);
      setRows(list.items); setTotal(list.total); setSummary(sum);
    } catch (e) { setError(e); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listKey]);
  useEffect(() => { load(); }, [load]);

  function set(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value); else next.delete(key);
    setParams(next);
  }

  async function runNow() {
    setBusy(true); setError(null);
    try {
      const r = await call<{ runs: { raised: number; auto_resolved: number }[] }>(api.POST("/api/exceptions/detect"));
      setRan(t("exceptions.ran", { raised: r.runs.reduce((n, x) => n + (x.raised ?? 0), 0),
        resolved: r.runs.reduce((n, x) => n + (x.auto_resolved ?? 0), 0) }));
      await load();
    } catch (e) { setError(e); } finally { setBusy(false); }
  }

  return (
    <>
      <div className="pane-head"><h1>{t("exceptions.title")}</h1>
        {can("exception.manage") && <Button onClick={runNow} disabled={busy}>{t("exceptions.runNow")}</Button>}</div>
      <p className="muted wide-only">{t("exceptions.intro")}</p>
      {summary && (
        <div className="tiles" aria-label={t("exceptions.severity")}>
          {SEVERITIES.map((s) => (
            <div key={s} className={`tile tile-${s === "critical" ? "bad" : s === "warning" ? "warn" : "unknown"}`}>
              <div className="tile-label"><SeverityTag severity={s} /></div>
              <div className="tile-value"><a href="#" onClick={(ev) => { ev.preventDefault(); set("severity", severity === s ? "" : s); }}>
                {summary.by_severity[s]}</a></div>
            </div>
          ))}
        </div>
      )}
      {summary && <p className="muted">{summary.last_detection_at
        ? t("exceptions.lastRun", { at: formatAgo(summary.last_detection_at) }) : t("exceptions.neverRun")}</p>}
      {summary && summary.detector_errors.length > 0 && (
        <Notice kind="warning">{t("exceptions.detectorErrors", { types: summary.detector_errors.map((d) => typeLabel(d.type_code)).join(", ") })}</Notice>
      )}
      {ran && <Notice kind="success">{ran}</Notice>}
      <div className="segmented" role="tablist" aria-label={t("exceptions.statusFilter")}>
        {STATUSES.map((s) => (
          <button key={s} type="button" role="tab" aria-selected={status === s} className={status === s ? "on" : ""}
            onClick={() => set("status", s === "active" ? "" : s)}>{t(`exceptions.status.${s}` as MessageKey)}</button>
        ))}
      </div>
      <div className="row filters">
        <Select label={t("exceptions.category")} value={category} onChange={(e) => set("category", e.target.value)}
          options={[{ value: "", label: t("exceptions.any") }, ...CATEGORIES.map((c) => ({ value: c, label: t(`exceptions.category.${c}` as MessageKey) }))]} />
        <Select label={t("exceptions.severity")} value={severity} onChange={(e) => set("severity", e.target.value)}
          options={[{ value: "", label: t("exceptions.any") }, ...SEVERITIES.map((s) => ({ value: s, label: t(`exceptions.severity.${s}` as MessageKey) }))]} />
        <form onSubmit={(e) => { e.preventDefault(); set("q", q.trim()); }} className="field" role="search">
          <label htmlFor="exc-q">{t("exceptions.search")}</label>
          <input id="exc-q" value={q} onChange={(e) => setQ(e.target.value)} />
        </form>
        {type && <Button onClick={() => set("type", "")}>{typeLabel(type)} ×</Button>}
      </div>
      <ErrorNotice error={error} />
      {!rows ? (!error && <Loading />) : rows.length === 0 ? <p className="muted">{t("exceptions.none")}</p> : (
        <>
          <table className="data">
            <thead><tr><th>{t("exceptions.severity")}</th><th>{t("exceptionTypes.type")}</th><th>{t("exceptions.subject")}</th>
              <th>{t("exceptions.detected")}</th><th className="wide-only">{t("exceptions.count")}</th><th>{t("exceptions.statusFilter")}</th></tr></thead>
            <tbody>{rows.map((e) => (
              <tr key={e.id} className={e.id === selected ? "selected" : undefined} aria-selected={e.id === selected}>
                <td><SeverityTag severity={e.severity} /></td>
                <td><Link to={keep(`/exceptions/${e.id}`)}>{typeLabel(e.type_code)}</Link>
                  <div className="muted wide-only">{e.reason}</div></td>
                <td><Subject e={e} /></td>
                <td className="nowrap" title={formatInstant(e.first_detected_at, tz)}>{formatAgo(e.first_detected_at)}</td>
                <td className="wide-only">{e.occurrence_count > 1 ? t("exceptions.times", { n: e.occurrence_count }) : ""}</td>
                <td><StatusTag status={e.status} /></td>
              </tr>))}</tbody>
          </table>
          {total > rows.length && <p className="muted">{rows.length} / {total}</p>}
        </>
      )}
    </>
  );
}

/** A value from an evidence object, as a link when it names a message or a meter. */
function EvidenceValue({ k, v, tz }: { k: string; v: unknown; tz?: string }) {
  if (v === null || v === undefined) return <span className="muted">{t("common.none")}</span>;
  const s = String(v);
  if (/raw_message_id$/.test(k)) return <Link to={`/messages/${s}`} className="mono">{t("exceptions.openMessage")}</Link>;
  if (k === "meter_id") return <Link to={`/meters/${s}`}>{t("exceptions.openMeter")}</Link>;
  if (/(_at|_from|_to|_since|_until)$/.test(k) && !Number.isNaN(Date.parse(s))) return <>{formatInstant(s, tz)}</>;
  if (/_seconds$/.test(k) && typeof v === "number") return <>{Math.round(v / 3600)} h</>;
  return <span className={typeof v === "string" && /^[0-9a-f-]{36}$/.test(s) ? "mono" : undefined}>{typeof v === "object" ? JSON.stringify(v) : s}</span>;
}

function EvidenceList({ evidence, tz }: { evidence: Record<string, unknown>; tz?: string }) {
  const entries = Object.entries(evidence).filter(([k]) => k !== "note");
  return (
    <dl className="facts">
      {typeof evidence.note === "string" && <><dt>{t("exceptions.reason")}</dt><dd>{evidence.note}</dd></>}
      {entries.map(([k, v]) => <div key={k} className="fact"><dt>{k.replace(/_/g, " ")}</dt><dd><EvidenceValue k={k} v={v} tz={tz} /></dd></div>)}
    </dl>
  );
}

export function ExceptionDetailPane() {
  const { id } = useParams();
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const [params, setParams] = useSearchParams();
  const [e, setE] = useState<ExceptionDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [action, setAction] = useState<"acknowledge" | "resolve" | "dismiss" | null>(null);
  const [reason, setReason] = useState("");
  const [days, setDays] = useState("");

  const load = useCallback(async () => {
    setError(null);
    try { setE(await call<ExceptionDetail>(api.GET("/api/exceptions/{exception_id}", { params: { path: { exception_id: id! } } }))); }
    catch (err) { setError(err); }
  }, [id]);
  useEffect(() => { setE(null); setAction(null); load(); }, [load]);

  async function submit(ev: FormEvent) {
    ev.preventDefault();
    if (!action || !id) return;
    setError(null);
    try {
      const path = { params: { path: { exception_id: id } } };
      if (action === "acknowledge") await call(api.POST("/api/exceptions/{exception_id}/acknowledge", { ...path, body: { note: reason.trim() || null } }));
      else if (action === "resolve") await call(api.POST("/api/exceptions/{exception_id}/resolve", { ...path, body: { reason: reason.trim() } }));
      else await call(api.POST("/api/exceptions/{exception_id}/dismiss", { ...path, body: { reason: reason.trim(), suppress_days: days ? Number(days) : null } }));
      setAction(null); setReason(""); setDays("");
      await load();
      // Refresh the list beside it, keeping its filters.
      const next = new URLSearchParams(params); next.set("v", String(Date.now())); setParams(next, { replace: true });
    } catch (err) { setError(err); }
  }

  if (error && !e) return <><div className="pane-head"><span /><CloseDetail to="/exceptions" /></div><ErrorNotice error={error} /></>;
  if (!e) return <Loading />;
  const active = e.status === "open" || e.status === "acknowledged";
  const manage = can("exception.manage");
  return (
    <article aria-label={t("exceptions.detail")}>
      <div className="pane-head"><h1>{typeLabel(e.type_code)}</h1><CloseDetail to="/exceptions" /></div>
      <p><SeverityTag severity={e.severity} /> <StatusTag status={e.status} />{" "}
        <span className="muted">{t(`exceptions.category.${e.category}` as MessageKey)}</span></p>
      <p className="lead">{e.reason}</p>
      <dl className="facts">
        <div className="fact"><dt>{t("exceptions.subject")}</dt><dd><Subject e={e} /></dd></div>
        <div className="fact"><dt>{t("exceptions.detected")}</dt><dd>{formatInstant(e.first_detected_at, tz)}</dd></div>
        <div className="fact"><dt>{t("exceptions.seen")}</dt><dd>{formatInstant(e.last_seen_at, tz)}
          {e.occurrence_count > 1 && <> · {t("exceptions.times", { n: e.occurrence_count })}</>}</dd></div>
        {e.acknowledged_at && <div className="fact"><dt>{t("exceptions.status.acknowledged")}</dt>
          <dd>{t("exceptions.acknowledgedBy", { who: e.acknowledged_by ?? "", at: formatInstant(e.acknowledged_at, tz) })}</dd></div>}
        {e.closed_at && <div className="fact"><dt>{t("exceptions.status.closed")}</dt><dd>{e.closed_by_kind === "system"
          ? t("exceptions.closedBySystem", { at: formatInstant(e.closed_at, tz) })
          : t("exceptions.closedBy", { action: t(`exceptions.status.${e.status}` as MessageKey), who: e.closed_by ?? "", at: formatInstant(e.closed_at, tz) })}
          {e.close_reason && <div>“{e.close_reason}”</div>}</dd></div>}
      </dl>
      {e.suppress_until && new Date(e.suppress_until) > new Date() && (
        <Notice kind="info">{t("exceptions.suppressedUntil", { at: formatInstant(e.suppress_until, tz) })}</Notice>)}
      {e.external_device_ref && !e.meter_id && (
        <p><Link to={`/messages?device_ref=${encodeURIComponent(e.external_device_ref)}`}>{t("exceptions.messagesOfDevice")}</Link></p>)}

      {active && manage && (
        <section className="exception-actions" aria-label={t("exceptions.statusFilter")}>
          {!action ? (
            <div className="row">
              {e.status === "open" && <Button onClick={() => setAction("acknowledge")}>{t("exceptions.acknowledge")}</Button>}
              <Button variant="primary" onClick={() => setAction("resolve")}>{t("exceptions.resolve")}</Button>
              <Button onClick={() => setAction("dismiss")}>{t("exceptions.dismiss")}</Button>
              {can("installation.manage") && e.meter_id && <Link className="btn" to={`/field-jobs/new?for_meter=${e.meter_id}&for_exception=${e.id}`}>{t("jobs.new")}</Link>}
            </div>
          ) : (
            <form onSubmit={submit}>
              <div className="field">
                <label htmlFor="exc-reason">{action === "acknowledge" ? t("exceptions.note") : t("exceptions.closeReason")}</label>
                <textarea id="exc-reason" value={reason} onChange={(ev) => setReason(ev.target.value)} rows={2}
                  required={action !== "acknowledge"} />
              </div>
              {action === "dismiss" && (
                <Select label={t("exceptions.suppress")} value={days} onChange={(ev) => setDays(ev.target.value)}
                  options={[{ value: "", label: t("exceptions.suppressNone") }, ...[1, 7, 30, 90].map((n) => ({ value: String(n), label: t("exceptions.suppressDays", { n }) }))]} />
              )}
              <div className="row">
                <Button type="submit" variant="primary" disabled={action !== "acknowledge" && !reason.trim()}>
                  {t(`exceptions.${action}` as MessageKey)}</Button>
                <Button type="button" onClick={() => { setAction(null); setReason(""); }}>{t("exceptions.cancel")}</Button>
              </div>
            </form>
          )}
        </section>
      )}
      <ErrorNotice error={error} />

      <h2>{t("exceptions.evidence")}</h2>
      <EvidenceList evidence={e.evidence} tz={tz} />
      {e.clearing_evidence && <><h2>{t("exceptions.clearing")}</h2><EvidenceList evidence={e.clearing_evidence} tz={tz} /></>}

      {e.occurrences.length > 1 && (
        <>
          <h2>{t("exceptions.occurrences", { n: e.occurrence_count })}</h2>
          <table className="data">
            <tbody>{e.occurrences.map((o) => (
              <tr key={o.id}><td className="nowrap">{formatInstant(o.observed_at ?? o.recorded_at, tz)}</td>
                <td>{o.ref_kind === "raw_message" && o.ref_id ? <Link to={`/messages/${o.ref_id}`}>{t("exceptions.openMessage")}</Link>
                  : typeof o.detail.raw_message_id === "string" ? <Link to={`/messages/${o.detail.raw_message_id}`}>{t("exceptions.openMessage")}</Link>
                  : <span className="muted">{o.ref_kind}</span>}</td></tr>))}</tbody>
          </table>
        </>
      )}

      <h2>{t("exceptions.history")}</h2>
      <ol className="timeline">{e.history.map((h, i) => (
        <li key={i}><span className="nowrap">{formatInstant(h.at, tz)}</span> · <strong>{t(`exceptions.action.${h.action}` as MessageKey)}</strong>
          {" "}<span className="muted">{h.actor_kind === "system" ? t("exceptions.system") : h.actor}</span>
          {h.reason && h.action !== "detected" && <div>“{h.reason}”</div>}</li>))}</ol>

      {e.earlier.length > 0 && (
        <>
          <h2>{t("exceptions.earlier")}</h2>
          <ul className="plain">{e.earlier.map((x) => (
            <li key={x.id}><Link to={`/exceptions/${x.id}`}>{formatInstant(x.first_detected_at, tz)}</Link> <StatusTag status={x.status} /></li>))}</ul>
        </>
      )}
    </article>
  );
}

/** Open exceptions on the meter overview. */
export function MeterExceptions({ items }: { items: ExceptionRow[] }) {
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  return (
    <section className="meter-exceptions" aria-label={t("exceptions.onMeter")}>
      <h2>{t("exceptions.onMeter")}</h2>
      {items.length === 0 ? <p className="muted">{t("exceptions.onMeterNone")}</p> : (
        <ul className="plain">{items.map((e) => (
          <li key={e.id}><SeverityTag severity={e.severity} /> <Link to={`/exceptions/${e.id}`}>{typeLabel(e.type_code)}</Link>
            {" "}<span className="muted">{e.reason} · {t("exceptions.detected").toLowerCase()} {formatInstant(e.first_detected_at, tz)}</span></li>))}</ul>
      )}
    </section>
  );
}

/** Settings: which checks run, their severity and whether they close themselves. */
export function ExceptionTypes() {
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const [rows, setRows] = useState<ExceptionType[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const manage = can("organization.manage");

  const load = useCallback(async () => {
    try { setRows((await call<{ items: ExceptionType[] }>(api.GET("/api/exception-types"))).items); } catch (e) { setError(e); }
  }, []);
  useEffect(() => { load(); }, [load]);

  async function save(x: ExceptionType, change: Partial<{ enabled: boolean; severity: Severity; auto_resolve: boolean; grace_days: number }>) {
    setError(null); setSaved(null);
    const eff = x.effective;
    const body = { enabled: eff.enabled, severity: eff.severity === x.default_severity ? null : eff.severity,
      auto_resolve: eff.auto_resolve === x.auto_resolve_default ? null : eff.auto_resolve,
      grace_days: typeof eff.parameters.grace_days === "number" && x.code === "meter_without_installation" ? eff.parameters.grace_days as number : null,
      ...change };
    try {
      await call(api.PUT("/api/exception-types/{code}", { params: { path: { code: x.code } }, body }));
      setSaved(x.code); await load();
    } catch (e) { setError(e); }
  }

  return (
    <Page title={t("exceptionTypes.title")}>
      <p className="muted">{t("exceptionTypes.intro")}</p>
      <ErrorNotice error={error} />
      {saved && <Notice kind="success">{typeLabel(saved)}: {t("exceptionTypes.saved")}</Notice>}
      {!rows ? (!error && <Loading />) : (
        <table className="data exception-types">
          <thead><tr><th>{t("exceptionTypes.type")}</th><th>{t("exceptionTypes.enabled")}</th><th>{t("exceptions.severity")}</th>
            <th>{t("exceptionTypes.autoResolve")}</th><th>{t("exceptionTypes.active")}</th></tr></thead>
          <tbody>{rows.map((x) => (
            <tr key={x.code}>
              <td><strong>{typeLabel(x.code)}</strong> <span className="muted">· {t(`exceptions.category.${x.category}` as MessageKey)} · {t(`exceptionTypes.kind.${x.kind}` as MessageKey)}</span>
                <div className="muted">{x.description}</div>
                {x.code === "meter_without_installation" && (
                  <label className="inline">{t("exceptionTypes.grace")}{" "}
                    <input type="number" min={0} max={365} disabled={!manage} defaultValue={Number(x.effective.parameters.grace_days ?? 7)}
                      onBlur={(ev) => { const n = Number(ev.target.value); if (n !== x.effective.parameters.grace_days) save(x, { grace_days: n }); }}
                      style={{ width: "5rem" }} /></label>)}
                {x.set_by && x.set_from && <div className="muted">{t("exceptionTypes.setBy", { who: x.set_by, at: formatInstant(x.set_from, tz) })}</div>}</td>
              <td><input type="checkbox" aria-label={`${t("exceptionTypes.enabled")}: ${typeLabel(x.code)}`} checked={x.effective.enabled}
                disabled={!manage} onChange={(ev) => save(x, { enabled: ev.target.checked })} /></td>
              <td><Select label={`${t("exceptions.severity")}: ${typeLabel(x.code)}`} value={x.effective.severity} disabled={!manage}
                onChange={(ev) => save(x, { severity: ev.target.value as Severity })}
                options={SEVERITIES.map((s) => ({ value: s, label: t(`exceptions.severity.${s}` as MessageKey) + (s === x.default_severity ? ` (${t("exceptionTypes.default")})` : "") }))} /></td>
              <td><input type="checkbox" aria-label={`${t("exceptionTypes.autoResolve")}: ${typeLabel(x.code)}`} checked={x.effective.auto_resolve}
                disabled={!manage} onChange={(ev) => save(x, { auto_resolve: ev.target.checked })} /></td>
              <td>{x.active > 0 ? <Link to={`/exceptions?type=${x.code}`}>{x.active}</Link> : 0}</td>
            </tr>))}</tbody>
        </table>
      )}
    </Page>
  );
}
