import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { DecodedField, MessageDetail as Detail } from "../api/types";
import { useSession } from "../auth/session";
import { ErrorNotice, Loading } from "../components/ui";
import { CloseDetail } from "../components/workspace";
import { bytesOf, formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";

export function evidenceLabel(basis: string): string {
  const key = `evidence.${basis}` as MessageKey;
  const text = t(key);
  return text === key ? basis : text;
}

/** Payload bytes with offsets; bytes of the selected field are highlighted. */
export function PayloadBytes({ hex, highlight }: { hex: string | null; highlight: [number, number] | null }) {
  const bytes = bytesOf(hex);
  if (!bytes.length) return <p className="muted">{t("common.none")}</p>;
  return (
    <div className="bytes" role="list" aria-label={t("messages.detail.payload")}>
      {bytes.map((b, i) => {
        const on = highlight && i >= highlight[0] && i < highlight[1];
        return (
          <span key={i} role="listitem" className={`byte${on ? " byte-on" : ""}`} title={`offset ${i}`}>
            <span className="byte-offset">{i}</span>
            <span className="mono">{b}</span>
          </span>
        );
      })}
    </div>
  );
}

export function FieldsTable({ fields, onPick, picked }: { fields: DecodedField[]; onPick: (f: DecodedField | null) => void; picked: string | null }) {
  return (
    <table className="data">
      <thead><tr><th>{t("messages.detail.field")}</th><th>{t("messages.detail.bytes")}</th><th>{t("messages.detail.raw")}</th>
        <th>{t("messages.detail.value")}</th><th>{t("messages.detail.evidence")}</th></tr></thead>
      <tbody>{fields.map((f) => (
        <tr key={f.name} className={picked === f.name ? "row-on" : undefined}
          onMouseEnter={() => onPick(f)} onFocus={() => onPick(f)} tabIndex={0}>
          <td className="mono">{f.name}</td>
          <td className="mono">{!f.byte_range ? t("common.none") : f.byte_range[1] - f.byte_range[0] === 1 ? f.byte_range[0] : `${f.byte_range[0]}–${f.byte_range[1] - 1}`}</td>
          <td className="mono">{f.raw_hex?.toUpperCase() ?? t("common.none")}</td>
          <td className="mono">{f.presence === "present" ? `${JSON.stringify(f.value)}${f.unit ? " " + f.unit : ""}` : f.presence}</td>
          <td><span className={`tag evidence-${f.evidence_basis}`}>{evidenceLabel(f.evidence_basis)}</span>
            {f.warnings.map((w) => <span key={w} className="tag">{w}</span>)}</td>
        </tr>))}</tbody>
    </table>
  );
}

export function MessageDetail() {
  const { id } = useParams();
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const [d, setD] = useState<Detail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [picked, setPicked] = useState<DecodedField | null>(null);

  useEffect(() => {
    let current = true;
    setD(null); setError(null); setPicked(null);
    call<Detail>(api.GET("/api/messages/{message_id}", { params: { path: { message_id: id! } } }))
      .then((x) => current && setD(x), (e) => current && setError(e));
    return () => { current = false; };
  }, [id]);

  if (error) return <><div className="pane-head"><span /><CloseDetail to="/messages" /></div><ErrorNotice error={error} /></>;
  if (!d) return <Loading />;
  const m = d.message;
  const current = d.decodings.find((x) => x.is_current);
  const fields = current?.output.fields ?? [];
  const obs = d.observations;

  return (
    <article aria-label={t("messages.detail.title")}>
      <div className="pane-head"><h1>{t("messages.detail.title")} · <span className="mono">{m.external_device_ref}</span></h1><CloseDetail to="/messages" /></div>
      <p className="muted">{formatInstant(m.received_at, tz)} · {m.integration}
        {m.fport !== null && <> · {t("messages.fport")} {m.fport}</>}{m.frame_counter !== null && <> · fCnt {m.frame_counter}</>}</p>

      <h2>{t("messages.detail.payload")}</h2>
      <PayloadBytes hex={m.payload_hex} highlight={picked?.byte_range ?? null} />
      <p className="muted mono">{t("messages.detail.bytesCount", { status: m.payload_status, n: m.payload_length ?? 0 })} · sha256 {m.payload_sha256 ?? t("common.none")}</p>

      <h2>{t("messages.detail.fields")}</h2>
      {current ? (
        <>
          <p className="muted">{current.decoder_name ?? current.decoder_key ?? t("common.none")} {current.decoder_version}
            {current.frame_id && <> · {t("messages.detail.frame")} <span className="mono">{current.frame_id}</span></>} · {current.outcome}</p>
          {fields.length > 0 && <FieldsTable fields={fields} onPick={setPicked} picked={picked?.name ?? null} />}
        </>
      ) : <p className="muted">{t("messages.detail.noDecoding")}</p>}

      <h2>{t("messages.detail.observations")}</h2>
      {obs.readings.length + obs.measurements.length + obs.events.length === 0 ? <p className="muted">{t("common.none")}</p> : (
        <ul className="plain">
          {obs.readings.map((r) => <li key={"r" + r.output_ref}><span className="mono">{r.register}</span> = <span className="mono">{r.value} {r.unit}</span> · {formatInstant(r.measured_at, tz)} ({t(`meters.basis.${r.measured_at_basis}` as MessageKey)}) · {r.quality_status}{r.superseded && <span className="tag">{t("messages.detail.superseded")}</span>}</li>)}
          {obs.measurements.map((x) => <li key={"m" + x.output_ref}><span className="mono">{x.measurement_type}</span> = <span className="mono">{x.value}{x.unit ? " " + x.unit : ""}</span>{x.superseded && <span className="tag">{t("messages.detail.superseded")}</span>}</li>)}
          {obs.events.map((e) => <li key={"e" + e.output_ref}><span className="mono">{e.event_type}</span> {e.state} · {formatInstant(e.occurred_at, tz)}</li>)}
        </ul>
      )}

      <h2>{t("messages.detail.resolution")}</h2>
      <ul className="plain">{d.resolutions.map((r) => (
        <li key={r.id}>{t(`outcome.${r.outcome}` as MessageKey)}
          {r.meter_id && <> → <Link to={`/meters/${r.meter_id}`}>{r.meter_number ?? r.meter_id}</Link></>}
          {r.reason && <span className="muted"> · {r.reason}</span>}
          {r.event_time && <span className="muted"> · {formatInstant(r.event_time, tz)} ({r.event_time_basis})</span>}
          <span className="tag">{r.superseded ? t("messages.detail.superseded") : t("messages.detail.current")}</span></li>))}
        {d.resolutions.length === 0 && <li className="muted">{t("outcome.unprocessed")}</li>}
      </ul>

      <h2>{t("messages.detail.correlation")}</h2>
      <ul className="plain">{d.correlation.map((c) => (
        <li key={c.physical_transmission_id + c.rule_code}><span className="tag">{c.correlation_status}</span> <span className="mono">{c.rule_code}</span>
          <span className="muted"> · {t("messages.detail.members", { n: c.members })}</span>{c.is_representative && <span className="tag">{t("messages.detail.representative")}</span>}</li>))}
        {d.correlation.length === 0 && <li className="muted">{t("common.none")}</li>}
      </ul>

      <h2>{t("messages.detail.receptions")}</h2>
      <table className="data">
        <thead><tr><th>{t("messages.detail.gateway")}</th><th>{t("messages.detail.time")}</th><th>RSSI</th><th>SNR</th><th>Hz</th></tr></thead>
        <tbody>{d.receptions.map((g, i) => (
          <tr key={i}><td className="mono"><Link to={`/gateways/${encodeURIComponent(g.gateway_ref)}`}>{g.gateway_ref}</Link></td><td>{formatInstant(g.gateway_time, tz)}</td><td>{g.rssi ?? "—"}</td>
            <td>{g.snr ?? "—"}</td><td>{g.frequency_hz ?? "—"}</td></tr>))}</tbody>
      </table>

      <h2>{t("messages.detail.decodings")}</h2>
      <ul className="plain">{d.decodings.map((x) => (
        <li key={x.id}>{formatInstant(x.decoded_at, tz)} · {x.outcome} · {x.decoder_key ?? t("common.none")} {x.decoder_version} · <span className="mono">{x.engine_version}</span>
          <span className="tag">{x.is_current ? t("messages.detail.current") : t("messages.detail.superseded")}</span></li>))}
        {d.decodings.length === 0 && <li className="muted">{t("messages.detail.noDecoding")}</li>}
      </ul>

      <details>
        <summary>{t("messages.detail.envelope")} ({m.envelope_format}, {m.parse_status})</summary>
        <pre className="envelope mono">{JSON.stringify(m.envelope_json, null, 2)}</pre>
      </details>
    </article>
  );
}
