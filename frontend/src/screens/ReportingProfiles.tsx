import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, call } from "../api/client";
import type { ProfileSource, ReportingSettings } from "../api/types";
import { useSession } from "../auth/session";
import { STATES, StateTag, duration } from "../components/CommState";
import { Button, ErrorNotice, Field, Loading, Notice, Page, Select } from "../components/ui";
import { formatDate } from "../format";
import { t, type MessageKey } from "../i18n";

/** Reporting profiles (W2): which profile applies to whom, and the profiles themselves. Changing an assignment
 *  closes the current one and starts a new one, so earlier states keep the profile that applied then. */
export function ReportingProfiles() {
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const manage = can("catalog.manage");
  const [d, setD] = useState<ReportingSettings | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<string | null>(null);
  const [form, setForm] = useState({ code: "", name: "", expected: "24", offline: "72", basis: "configured", note: "" });

  const load = useCallback(() => {
    call<ReportingSettings>(api.GET("/api/reporting-profiles")).then(setD, setError);
  }, []);
  useEffect(load, [load]);

  async function assign(scope: ProfileSource, target: string | null, profile: string) {
    setError(null); setDone(null);
    try {
      await call(api.PUT("/api/reporting-profiles/assignment", { body: { scope, target_id: target, reporting_profile_id: profile || null } }));
      setDone(t("reporting.saved"));
      load();
    } catch (e) { setError(e); }
  }

  async function add(e: FormEvent) {
    e.preventDefault();
    setError(null); setDone(null);
    try {
      await call(api.POST("/api/reporting-profiles", { body: {
        code: form.code, name: form.name, basis: form.basis as "configured", note: form.note || null,
        expected_minutes: Math.round(Number(form.expected) * 60), offline_after_minutes: Math.round(Number(form.offline) * 60) } }));
      setForm({ ...form, code: "", name: "", note: "" });
      setDone(t("reporting.added"));
      load();
    } catch (err) { setError(err); }
  }

  if (!d) return <Page title={t("reporting.title")}>{error ? <ErrorNotice error={error} /> : <Loading />}</Page>;
  const active = d.profiles.filter((p) => p.active);
  const options = [{ value: "", label: t("reporting.none") }, ...active.map((p) => ({ value: p.id, label: p.name }))];
  const org = d.assignments.find((a) => a.scope === "organization");
  const modelAssignment = (id: string) => d.assignments.find((a) => a.scope === "meter_model" && a.meter_model_id === id);
  const overrides = d.assignments.filter((a) => a.scope === "meter");

  return (
    <Page title={t("reporting.title")}>
      <p className="muted">{t("reporting.intro")}</p>
      {done && <Notice kind="success">{done}</Notice>}
      <ErrorNotice error={error} />

      <h2>{t("reporting.byState")}</h2>
      <div className="tiles">
        {STATES.map((s) => (
          <div key={s} className="tile"><div className="tile-label"><StateTag state={s} /></div>
            <div className="tile-value"><Link to={`/meters?state=${s}`}>{d.meters_by_state[s]}</Link></div></div>
        ))}
      </div>

      <h2>{t("reporting.orgDefault")}</h2>
      {manage ? (
        <Select label={t("reporting.orgDefault")} value={org?.reporting_profile_id ?? ""} onChange={(e) => assign("organization", null, e.target.value)} options={options} />
      ) : <p>{org ? org.profile_name : t("reporting.none")}</p>}
      {org && <p className="muted small">{t("reporting.since", { at: formatDate(org.valid_from, tz) })}
        {org.basis === "provisional_default" && <> · <span className="tag tag-warning">{t("state.provisional")}</span> {t("state.provisionalHint")}</>}</p>}

      <h2>{t("reporting.modelDefaults")}</h2>
      <table className="data">
        <tbody>{d.meter_models.map((m) => {
          const a = modelAssignment(m.id);
          return (
            <tr key={m.id}>
              <td>{m.manufacturer} {m.model_code}</td>
              <td>{manage ? (
                <Select label={`${m.manufacturer} ${m.model_code}`} value={a?.reporting_profile_id ?? ""}
                  onChange={(e) => assign("meter_model", m.id, e.target.value)}
                  options={[{ value: "", label: t("reporting.inherit") }, ...active.map((p) => ({ value: p.id, label: p.name }))]} />
              ) : (a ? a.profile_name : t("reporting.inherit"))}</td>
            </tr>
          );
        })}</tbody>
      </table>

      <h2>{t("reporting.overrides")}</h2>
      {overrides.length === 0 ? <p className="muted">{t("reporting.noOverrides")}</p> : (
        <ul className="plain">{overrides.map((a) => (
          <li key={a.id}><Link to={`/meters/${a.meter_id}`}>{a.meter_number}</Link> · {a.profile_name}
            <span className="muted"> · {t("reporting.since", { at: formatDate(a.valid_from, tz) })}{a.set_by && ` · ${a.set_by}`}{a.reason && ` · ${a.reason}`}</span></li>
        ))}</ul>
      )}

      <h2>{t("reporting.profiles")}</h2>
      <table className="data">
        <thead><tr><th>{t("reporting.name")}</th><th>{t("reporting.expected")}</th><th>{t("reporting.offlineAfter")}</th>
          <th>{t("reporting.basis")}</th><th>{t("reporting.used")}</th></tr></thead>
        <tbody>{d.profiles.map((p) => (
          <tr key={p.id}>
            <td>{p.name}{p.shared && <span className="muted"> · {t("reporting.shared")}</span>}{!p.active && <span className="muted"> · inactive</span>}
              {p.note && <div className="muted small">{p.note}</div>}</td>
            <td className="nowrap">{duration(p.expected_seconds)}</td>
            <td className="nowrap">{duration(p.offline_after_seconds)}</td>
            <td>{t(`reporting.basis.${p.basis}` as MessageKey)}</td>
            <td>{p.meters}</td>
          </tr>
        ))}</tbody>
      </table>

      {manage && (
        <form onSubmit={add} className="stack" aria-label={t("reporting.add")}>
          <h2>{t("reporting.add")}</h2>
          <Field label={t("reporting.name")} value={form.name} required onChange={(e) => setForm({ ...form, name: e.target.value })} />
          <Field label={t("reporting.code")} value={form.code} required pattern="[a-z0-9][a-z0-9_\-]{0,63}" onChange={(e) => setForm({ ...form, code: e.target.value })} />
          <Field label={t("reporting.expectedHours")} type="number" min="0.25" step="0.25" value={form.expected} required onChange={(e) => setForm({ ...form, expected: e.target.value })} />
          <Field label={t("reporting.offlineHours")} type="number" min="0.25" step="0.25" value={form.offline} required onChange={(e) => setForm({ ...form, offline: e.target.value })} />
          <Select label={t("reporting.basis")} value={form.basis} onChange={(e) => setForm({ ...form, basis: e.target.value })}
            options={["configured", "inferred", "manufacturer_documented", "experimentally_verified"].map((b) => ({ value: b, label: t(`reporting.basis.${b}` as MessageKey) }))} />
          <Field label={t("reporting.note")} value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} />
          <Button type="submit" variant="primary">{t("reporting.add")}</Button>
        </form>
      )}
    </Page>
  );
}
