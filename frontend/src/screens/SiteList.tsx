// Load a client's sites and meters from a list (CL-P1): choose a file, check what was read, save. The reader
// only proposes. Rows are shown under their site, doubts are named on their row, and every row can be changed
// or left out. After saving, the rows that could not be completed say why.
import { useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { api, call, upload } from "../api/client";
import type { MeterModel, SiteListResult, SiteListRow } from "../api/types";
import { Button, ErrorNotice, Field, Notice, Select } from "../components/ui";
import { CloseDetail, useKeepQuery } from "../components/workspace";
import { errorText, t, type MessageKey } from "../i18n";

type Line = SiteListRow & { group: number; include: boolean; retyped?: boolean };
type Read = { file_name: string; groups: string[]; lines: Line[] };

function toGroups(file_name: string, rows: SiteListRow[]): Read {
  const groups: string[] = [];
  const lines = rows.map((r) => {
    let group = groups.indexOf(r.site);
    if (group < 0) group = groups.push(r.site) - 1;
    return { ...r, group, include: true };
  });
  return { file_name, groups, lines };
}

export function LoadSiteList() {
  const { id } = useParams();
  const keep = useKeepQuery();
  const back = `/clients/${id}`;
  const [models, setModels] = useState<MeterModel[] | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [read, setRead] = useState<Read | null>(null);
  const [since, setSince] = useState("");
  const [model, setModel] = useState("");
  const [bulkModel, setBulkModel] = useState("");
  const [onlyDoubts, setOnlyDoubts] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [result, setResult] = useState<SiteListResult | null>(null);

  useEffect(() => {
    call<{ meter_models: MeterModel[] }>(api.GET("/api/catalog/meter-models")).then((r) => setModels(r.meter_models), setError);
  }, []);

  async function readFile(e: FormEvent) {
    e.preventDefault();
    if (!file) return;
    setBusy(true); setError(null);
    const form = new FormData();
    form.append("file", file);
    try {
      const r = await upload<{ file_name: string; rows: SiteListRow[] }>(`/api/clients/${id}/site-list/read`, form);
      setRead(toGroups(r.file_name, r.rows));
    } catch (err) { setError(err); }
    setBusy(false);
  }

  const head = <div className="pane-head"><h1>{t("siteList.title")}</h1><CloseDetail to={back} /></div>;

  if (result) {
    const left = result.rows.filter((r) => r.outcome === "place_only" || r.outcome === "refused");
    return (
      <article aria-label={t("siteList.title")}>
        {head}
        <Notice kind="success">{t("siteList.done", result.counts)}</Notice>
        {left.length > 0 && <>
          <h2>{t("siteList.leftOver")}</h2>
          <p className="muted">{t("siteList.leftOverHint")}</p>
          <table className="data" aria-label={t("siteList.leftOver")}>
            <thead><tr><th>{t("siteList.site")}</th><th>{t("siteList.place")}</th><th>{t("siteList.number")}</th><th>{t("siteList.reason")}</th></tr></thead>
            <tbody>{left.map((r, i) => (
              <tr key={i}><td>{r.site}</td><td>{r.place}</td><td className="mono">{r.meter_number || t("common.none")}</td>
                <td>{errorText(r.reason)}{r.at && <div className="muted small">{r.at}</div>}</td></tr>))}</tbody>
          </table>
        </>}
        <p><Link className="btn btn-primary" to={keep(back)}>{t("siteList.toClient")}</Link></p>
      </article>
    );
  }

  if (!read) {
    return (
      <form onSubmit={readFile} aria-label={t("siteList.title")}>
        {head}
        <p>{t("siteList.intro")}</p>
        <ErrorNotice error={error} />
        <Field label={t("siteList.file")} type="file" accept=".docx,.csv,.txt" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        <Button type="submit" variant="primary" disabled={!file || busy}>{busy ? t("siteList.reading") : t("siteList.read")}</Button>
      </form>
    );
  }

  const { lines, groups } = read;
  const change = (line: Line, part: Partial<Line>) =>
    setRead({ ...read, lines: lines.map((l) => (l === line ? { ...l, ...part } : l)) });
  const chosen = lines.filter((l) => l.include);
  const fresh = (bulk: boolean) => chosen.filter((l) => l.bulk === bulk && l.meter_number && !l.known).length;
  const doubts = lines.filter((l) => l.notes.length > 0).length;
  const options = [{ value: "", label: t("siteList.noModel") },
    ...(models ?? []).map((m) => ({ value: m.id, label: `${m.manufacturer} ${m.model_code}` }))];

  async function save(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      setResult(await call<SiteListResult>(api.POST("/api/clients/{client_id}/site-list", { params: { path: { client_id: id! } }, body: {
        in_place_since: since, model_id: model || undefined, bulk_model_id: bulkModel || undefined, file_name: read!.file_name,
        rows: chosen.map((l) => ({ site: groups[l.group].trim(), place: l.place.trim(), meter_number: l.meter_number.trim(), bulk: l.bulk })) } })));
    } catch (err) { setError(err); }
    setBusy(false);
  }

  return (
    <form onSubmit={save} aria-label={t("siteList.title")}>
      {head}
      <Notice>{t("siteList.found", { sites: groups.length, rows: lines.length, file: read.file_name })}</Notice>
      <div className="row filters">
        <Field label={t("siteList.since")} type="date" required value={since} hint={t("siteList.sinceHint")} onChange={(e) => setSince(e.target.value)} />
        {fresh(false) > 0 && <Select label={t("siteList.model", { n: fresh(false) })} value={model} options={options} onChange={(e) => setModel(e.target.value)} />}
        {fresh(true) > 0 && <Select label={t("siteList.bulkModel", { n: fresh(true) })} value={bulkModel} options={options} onChange={(e) => setBulkModel(e.target.value)} />}
      </div>
      {lines.some((l) => l.firmware) && <p className="muted small">{t("siteList.firmwareNote")}</p>}
      {models?.length === 0 && <Notice kind="warning">{t("siteList.noModels")}</Notice>}
      {doubts > 0 && <label className="row"><input type="checkbox" checked={onlyDoubts} onChange={(e) => setOnlyDoubts(e.target.checked)} />
        {t("siteList.onlyDoubts", { n: doubts })}</label>}
      <table className="data list-rows" aria-label={t("siteList.title")}>
        <thead><tr><th>{t("siteList.include")}</th><th>{t("siteList.place")}</th><th>{t("siteList.number")}</th>
          <th>{t("siteList.bulk")}</th><th>{t("siteList.check")}</th></tr></thead>
        {groups.map((name, g) => {
          const mine = lines.filter((l) => l.group === g && (!onlyDoubts || l.notes.length > 0));
          if (mine.length === 0) return null;
          const used = lines.some((l) => l.group === g && l.include);
          return (
            <tbody key={g}>
              <tr className="list-site"><td colSpan={5}>
                <input aria-label={t("siteList.siteName", { site: mine[0].site })} required={used} maxLength={200} value={name}
                  onChange={(e) => setRead({ ...read, groups: groups.map((x, i) => (i === g ? e.target.value : x)) })} /></td></tr>
              {mine.map((l) => {
                const label = (field: MessageKey) => t("siteList.rowOf", { field: t(field), n: l.line });
                return (
                  <tr key={l.line} className={l.include ? undefined : "row-skipped"}>
                    <td><input type="checkbox" aria-label={label("siteList.include")} checked={l.include} onChange={(e) => change(l, { include: e.target.checked })} /></td>
                    <td><input aria-label={label("siteList.place")} required={l.include} maxLength={200} value={l.place} onChange={(e) => change(l, { place: e.target.value })} /></td>
                    <td><input className="mono" aria-label={label("siteList.number")} pattern="[A-Za-z0-9]*" maxLength={100} value={l.meter_number}
                      onChange={(e) => change(l, { meter_number: e.target.value, known: null, retyped: true })} /></td>
                    <td><input type="checkbox" aria-label={label("siteList.bulk")} checked={l.bulk} onChange={(e) => change(l, { bulk: e.target.checked })} /></td>
                    <td className="small"><Found l={l} /></td>
                  </tr>);
              })}
            </tbody>);
        })}
      </table>
      <ErrorNotice error={error} />
      <div className="row">
        <Button type="submit" variant="primary" disabled={busy || chosen.length === 0}>{busy ? t("siteList.saving") : t("siteList.save", { n: chosen.length })}</Button>
        <Button disabled={busy} onClick={() => { setRead(null); setFile(null); setError(null); }}>{t("siteList.again")}</Button>
      </div>
    </form>
  );
}

function Found({ l }: { l: Line }) {
  const at = l.known && [l.known.client, l.known.site, l.known.point].filter(Boolean).join(" · ");
  return (
    <>
      {l.notes.map((n) => <div key={n} className="row-note">{t(`siteList.note.${n}` as MessageKey)}</div>)}
      <div className="muted">{[
        l.meter_number && !l.retyped && (!l.known ? t("siteList.new") : l.known.installed ? t("siteList.installedAt", { at: at! }) : t("siteList.registered")),
        l.model, l.firmware && t("siteList.firmware", { v: l.firmware })].filter(Boolean).join(" · ")}</div>
    </>
  );
}
