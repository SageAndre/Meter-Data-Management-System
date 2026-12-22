import { useCallback, useEffect, useState } from "react";
import { Link, useMatch, useSearchParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { Integration, MessageRow } from "../api/types";
import { useSession } from "../auth/session";
import { Button, ErrorNotice, Loading, Select } from "../components/ui";
import { SplitView, useKeepQuery } from "../components/workspace";
import { formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";

const OUTCOMES = ["resolved", "unresolved", "ambiguous", "outside_custody", "unprocessed"];

export function Messages() {
  return <SplitView list={<MessageList />} />;
}

function MessageList() {
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const [params, setParams] = useSearchParams();
  const [rows, setRows] = useState<MessageRow[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [integrations, setIntegrations] = useState<Integration[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [ref, setRef] = useState(params.get("device_ref") ?? "");
  const keep = useKeepQuery();
  const selected = useMatch("/messages/:id")?.params.id;

  // The list reloads when its filters change, not when a record is opened beside it.
  const listKey = ["integration_id", "meter_id", "device_ref", "outcome"].map((k) => params.get(k) ?? "").join("|");
  const filters = {
    integration_id: params.get("integration_id") || undefined,
    meter_id: params.get("meter_id") || undefined,
    device_ref: params.get("device_ref") || undefined,
    outcome: (params.get("outcome") || undefined) as "resolved" | undefined,
  };

  const load = useCallback(async (before?: string) => {
    setError(null);
    try {
      const r = await call<{ messages: MessageRow[]; next_cursor: string | null }>(
        api.GET("/api/messages", { params: { query: { ...filters, before } } }));
      setRows((prev) => (before && prev ? [...prev, ...r.messages] : r.messages));
      setCursor(r.next_cursor);
    } catch (e) { setError(e); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listKey]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    call<{ integrations: Integration[] }>(api.GET("/api/integrations")).then((r) => setIntegrations(r.integrations), () => {});
  }, []);

  function set(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value); else next.delete(key);
    setParams(next);
  }

  return (
    <>
      <div className="pane-head"><h1>{t("messages.title")}</h1></div>
      <p className="muted wide-only">{t("messages.intro")}</p>
      <div className="row filters">
        <Select label={t("messages.integration")} value={filters.integration_id ?? ""} onChange={(e) => set("integration_id", e.target.value)}
          options={[{ value: "", label: t("messages.filter.any") }, ...integrations.map((i) => ({ value: i.id, label: i.name }))]} />
        <Select label={t("messages.filter.outcome")} value={filters.outcome ?? ""} onChange={(e) => set("outcome", e.target.value)}
          options={[{ value: "", label: t("messages.filter.any") }, ...OUTCOMES.map((o) => ({ value: o, label: t(`outcome.${o}` as MessageKey) }))]} />
        <form onSubmit={(e) => { e.preventDefault(); set("device_ref", ref); }} className="field" role="search">
          <label htmlFor="msg-ref">{t("messages.device")}</label>
          <input id="msg-ref" className="mono" value={ref} onChange={(e) => setRef(e.target.value)} />
        </form>
        {filters.meter_id && <Button onClick={() => set("meter_id", "")}>{t("common.close")} ×</Button>}
      </div>
      <ErrorNotice error={error} />
      {!rows ? (!error && <Loading />) : rows.length === 0 ? <p className="muted">{t("messages.none")}</p> : (
        <>
          <table className="data">
            <thead><tr><th>{t("messages.received")}</th><th>{t("messages.device")}</th><th>{t("messages.fport")}</th>
              <th className="wide-only">{t("messages.payload")}</th><th>{t("messages.resolution")}</th><th className="wide-only">{t("messages.decoding")}</th></tr></thead>
            <tbody>{rows.map((m) => (
              <tr key={m.id} className={m.id === selected ? "selected" : undefined} aria-selected={m.id === selected}>
                <td className="nowrap"><Link to={keep(`/messages/${m.id}`)}>{formatInstant(m.received_at, tz)}</Link></td>
                <td className="mono">{m.external_device_ref}<div className="muted wide-only">{m.integration}</div></td>
                <td>{m.fport ?? t("common.none")}</td>
                <td className="mono hex-cell wide-only" title={m.payload_hex ?? m.payload_status}>{m.payload_hex ?? m.payload_status}</td>
                <td>{m.resolution === "resolved" && m.meter_id
                  ? <Link to={`/meters/${m.meter_id}`}>{m.meter_number}</Link>
                  : <span className="tag">{t(`outcome.${m.resolution ?? "unprocessed"}` as MessageKey)}</span>}
                  {m.correlation === "confirmed" && <span className="tag">{t("messages.detail.duplicate")}</span>}</td>
                <td className="wide-only">{m.decoding ?? t("common.none")}</td>
              </tr>))}</tbody>
          </table>
          {cursor && <p><Button onClick={() => load(cursor)}>{t("common.next")}</Button></p>}
        </>
      )}
    </>
  );
}
