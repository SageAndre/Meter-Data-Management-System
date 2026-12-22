import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { MeterDetail as Detail } from "../api/types";
import { useSession } from "../auth/session";
import { ErrorNotice, Loading } from "../components/ui";
import { CloseDetail } from "../components/workspace";
import { formatDate, formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";

export function MeterDetail() {
  const { id } = useParams();
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const [d, setD] = useState<Detail | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    // A new selection replaces the old one; a late answer for a previous selection is ignored.
    let current = true;
    setD(null); setError(null);
    call<Detail>(api.GET("/api/meters/{meter_id}", { params: { path: { meter_id: id! } } }))
      .then((x) => current && setD(x), (e) => current && setError(e));
    return () => { current = false; };
  }, [id]);

  if (error) return <><div className="pane-head"><span /><CloseDetail to="/meters" /></div><ErrorNotice error={error} /></>;
  if (!d) return <Loading />;
  return (
    <article aria-label={d.meter.meter_number}>
      <div className="pane-head"><h1>{d.meter.meter_number}</h1><CloseDetail to="/meters" /></div>
      <p className="muted">{d.meter.manufacturer} {d.meter.model} · <span className="mono">{d.meter.serial}</span></p>
      <p><Link to={`/messages?meter_id=${d.meter.id}`}>{t("meters.detail.messages")}</Link></p>

      <h2>{t("meters.detail.readings")}</h2>
      {d.recent_readings.length === 0 ? <p className="muted">{t("meters.detail.noReadings")}</p> : (
        <table className="data">
          <thead><tr><th>{t("messages.detail.time")}</th><th>{t("meters.detail.register")}</th><th>{t("messages.detail.value")}</th><th>{t("meters.detail.quality")}</th><th /></tr></thead>
          <tbody>{d.recent_readings.map((r) => (
            <tr key={r.raw_message_id + r.register}>
              <td>{formatInstant(r.measured_at, tz)} <span className="muted">({t(`meters.basis.${r.measured_at_basis}` as MessageKey)})</span></td>
              <td>{r.register}</td>
              <td className="mono">{r.value} {r.unit}</td>
              <td>{r.quality_status}{r.clock_quality !== "ok" && <span className="tag">{r.clock_quality}</span>}</td>
              <td><Link to={`/messages/${r.raw_message_id}`}>{t("messages.detail.title")}</Link></td>
            </tr>))}</tbody>
        </table>
      )}

      <h2>{t("meters.detail.devices")}</h2>
      <table className="data">
        <thead><tr><th>{t("meters.model")}</th><th>{t("meters.identities")}</th><th>{t("meters.detail.basis")}</th><th>{t("integrations.since")}</th></tr></thead>
        <tbody>{d.devices.map((x) => (
          <tr key={x.link_id}>
            <td>{x.comm_model} <span className="muted">({x.technology})</span></td>
            <td>{x.identities.map((i) => <div key={i.id}><span className="muted">{i.namespace}</span> <span className="mono">{i.value}</span></div>)}</td>
            <td>{x.link_basis}</td>
            <td>{formatDate(x.valid_from, tz)}{x.valid_until && ` – ${formatDate(x.valid_until, tz)}`}</td>
          </tr>))}</tbody>
      </table>

      <h2>{t("meters.detail.registers")}</h2>
      <table className="data">
        <thead><tr><th>{t("meters.detail.register")}</th><th>{t("meters.detail.type")}</th><th>{t("meters.detail.unit")}</th><th>{t("meters.detail.multiplier")}</th></tr></thead>
        <tbody>{d.registers.map((r) => (
          <tr key={r.id}><td>{r.code}</td><td>{r.measurement_type}</td><td>{t("meters.detail.decimals", { unit: r.unit, n: r.decimals })}</td><td className="mono">{r.multiplier}</td></tr>))}</tbody>
      </table>

      <h2>{t("meters.detail.custody")}</h2>
      <ul>{d.custody.map((c) => <li key={c.valid_from}>{c.meter_number}: {formatDate(c.valid_from, tz)} – {c.valid_until ? formatDate(c.valid_until, tz) : t("meters.detail.now")}</li>)}</ul>
    </article>
  );
}
