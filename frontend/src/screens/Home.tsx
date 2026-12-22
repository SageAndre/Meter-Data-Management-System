import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { ClientFigures, HomeBody, Perspective } from "../api/types";
import { useSession } from "../auth/session";
import { ErrorNotice, Loading, Notice, Page } from "../components/ui";
import { formatAgo, formatDate, formatDecimal } from "../format";
import { t, type MessageKey } from "../i18n";
import { SeverityTag, typeLabel } from "./Exceptions";

const PERSPECTIVES: Perspective[] = ["operations", "technical", "management"];
const DEVICE_KEY = "mdms.perspective";

function deviceDefault(): Perspective | null {
  try {
    const v = localStorage.getItem(DEVICE_KEY);
    return PERSPECTIVES.includes(v as Perspective) ? (v as Perspective) : null;
  } catch {
    return null;
  }
}

/** The starting page (W6): one per perspective. A perspective is a starting point, never a permission. */
export function Home() {
  const { me } = useSession();
  const [params, setParams] = useSearchParams();
  const [device, setDevice] = useState<Perspective | null>(deviceDefault);
  const fromAddress = params.get("view") as Perspective | null;
  const roleDefault = me?.default_perspective?.perspective ?? "operations";
  const view: Perspective = fromAddress && PERSPECTIVES.includes(fromAddress) ? fromAddress : device ?? roleDefault;
  const [body, setBody] = useState<HomeBody | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    let live = true;
    setBody(null);
    setError(null);
    call<HomeBody>(api.GET("/api/home", { params: { query: { perspective: view } } }))
      .then((b) => { if (live) setBody(b); }).catch((e) => { if (live) setError(e); });
    return () => { live = false; };
  }, [view]);

  if (!me) return null;
  const tz = me.organization.time_zone;
  const choose = (p: Perspective) => { const next = new URLSearchParams(params); next.set("view", p); setParams(next); };
  const keepHere = () => { try { localStorage.setItem(DEVICE_KEY, view); } catch { /* storage refused: nothing kept */ } setDevice(view); };

  return (
    <Page title={t("home.title")}>
      <div className="row" style={{ alignItems: "center", flexWrap: "wrap" }}>
        <div className="segmented" role="tablist" aria-label={t("home.perspective")}>
          {PERSPECTIVES.map((p) => (
            <button key={p} type="button" role="tab" aria-selected={view === p} className={view === p ? "on" : ""} onClick={() => choose(p)}>
              {t(`home.perspective.${p}` as MessageKey)}
            </button>
          ))}
        </div>
        <span className="muted">
          {t(`home.perspective.hint.${view}` as MessageKey)}{" "}
          {device === view ? t("home.isDeviceDefault")
            : view === roleDefault && !device ? (me.default_perspective?.source === "role" ? t("home.defaultFromRole") : t("home.defaultGeneral"))
            : <a href="#" onClick={(e) => { e.preventDefault(); keepHere(); }}>{t("home.makeDefault")}</a>}
        </span>
      </div>
      {me.permissions.length === 0 && <Notice>{t("home.noPermissions")}</Notice>}
      <ErrorNotice error={error} />
      {!body ? (!error && <Loading />) : (
        <>
          <States body={body} />
          {view === "management" && <Clients clients={body.clients ?? []} tz={tz} />}
          <FocusExceptions body={body} tz={tz} />
          {view === "operations" && <Attention body={body} />}
          {view === "technical" && <Messages body={body} />}
          {view === "management" && <ExceptionBreakdown body={body} />}
        </>
      )}
    </Page>
  );
}

function States({ body }: { body: HomeBody }) {
  const s = body.states;
  const tiles: [keyof typeof s, string][] = [["online", "good"], ["delayed", "warn"], ["offline", "bad"], ["unknown", "unknown"]];
  return (
    <section aria-label={t("home.meters")}>
      <h2>{t("home.meters")} <span className="muted" style={{ fontWeight: 400, fontSize: "var(--font-size-sm)" }}>
        {t("home.metersNote", { installed: s.installed, registered: s.registered })}</span></h2>
      <div className="tiles">
        {tiles.map(([k, tone]) => (
          <div key={k} className={`tile tile-${tone}`}>
            <div className="tile-label">{t(`state.${k}` as MessageKey)}</div>
            <div className="tile-value"><Link to={`/meters?state=${k}`}>{s[k]}</Link></div>
          </div>
        ))}
      </div>
    </section>
  );
}

function FocusExceptions({ body, tz }: { body: HomeBody; tz: string }) {
  const x = body.exceptions;
  const categories = x.focus.map((c) => t(`exceptions.category.${c}` as MessageKey)).join(", ");
  const tone = { critical: "bad", warning: "warn", information: "unknown" } as const;
  return (
    <section aria-label={t("home.focusExceptions")}>
      <h2>{t("home.focusExceptions")}</h2>
      <div className="tiles">
        {(["critical", "warning", "information"] as const).map((s) => (
          <div key={s} className={`tile tile-${tone[s]}`}>
            <div className="tile-label"><SeverityTag severity={s} /></div>
            <div className="tile-value"><Link to={`/exceptions?severity=${s}`}>{x.by_severity[s]}</Link></div>
          </div>
        ))}
      </div>
      <p className="muted">{t("home.focusNote", { n: x.focus_active, categories })} · <Link to="/exceptions">{t("home.allExceptions")} ({x.active})</Link></p>
      {x.top.length === 0 ? <p className="muted">{t("home.noFocusExceptions")}</p> : (
        <table className="data">
          <thead><tr><th>{t("exceptions.severity")}</th><th>{t("exceptionTypes.type")}</th><th>{t("exceptions.subject")}</th><th>{t("exceptions.detected")}</th></tr></thead>
          <tbody>
            {x.top.map((e) => (
              <tr key={e.id}>
                <td><SeverityTag severity={e.severity} /></td>
                <td><Link to={`/exceptions/${e.id}`}>{typeLabel(e.type_code)}</Link><div className="muted">{e.reason}</div></td>
                <td>{e.meter_id ? <Link to={`/meters/${e.meter_id}`}>{e.meter_number ?? e.meter_id}</Link> : "—"}</td>
                <td title={formatDate(e.detected_at, tz)}>{formatAgo(e.detected_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function ExceptionBreakdown({ body }: { body: HomeBody }) {
  const x = body.exceptions;
  return (
    <section aria-label={t("home.exceptions")} className="row" style={{ alignItems: "flex-start", gap: "var(--space-6)", flexWrap: "wrap" }}>
      <div>
        <h3>{t("home.byCategory")}</h3>
        <table className="data">
          <tbody>
            {Object.entries(x.by_category).map(([c, n]) => (
              <tr key={c}><td><Link to={`/exceptions?category=${c}`}>{t(`exceptions.category.${c}` as MessageKey)}</Link></td><td>{n}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
      <div>
        <h3>{t("home.byAge")}</h3>
        <table className="data">
          <tbody>
            {(["under_1_day", "days_1_to_7", "over_7_days"] as const).map((a) => (
              <tr key={a}><td>{t(`home.age.${a}` as MessageKey)}</td><td>{x.by_age[a]}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Attention({ body }: { body: HomeBody }) {
  const rows = body.clients_needing_attention ?? [];
  return (
    <section aria-label={t("home.attention")}>
      <h2>{t("home.attention")}</h2>
      {rows.length === 0 ? <p className="muted">{t("home.noAttention")}</p> : (
        <table className="data">
          <thead><tr><th>{t("clients.name")}</th><th>{t("state.offline")}</th><th>{t("state.delayed")}</th><th>{t("state.online")}</th><th>{t("state.unknown")}</th></tr></thead>
          <tbody>
            {rows.map((c) => (
              <tr key={c.id}>
                <td><Link to={`/clients/${c.id}`}>{c.name}</Link></td>
                <td>{c.meters_offline}</td><td>{c.meters_delayed}</td><td>{c.meters_online}</td><td>{c.meters_unknown}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function Messages({ body }: { body: HomeBody }) {
  const m = body.messages;
  if (!m) return null;
  const tiles: [string, number, string, string][] = [
    ["home.messages.received", m.received, "", "/messages"],
    ["home.messages.notResolved", m.not_resolved, m.not_resolved ? "warn" : "good", "/messages"],
    ["home.messages.decoded", m.decoded, "good", "/messages"],
    ["home.messages.warnings", m.decoded_with_warnings, m.decoded_with_warnings ? "warn" : "good", "/messages"],
    ["home.messages.notDecoded", m.not_decoded, m.not_decoded ? "bad" : "good", "/messages"],
    ["home.messages.gateways", m.gateways, "", "/gateways?days=1"],
  ];
  return (
    <section aria-label={t("home.messages")}>
      <h2>{t("home.messages")}</h2>
      <div className="tiles">
        {tiles.map(([key, n, tone, to]) => (
          <div key={key} className={`tile ${tone ? `tile-${tone}` : ""}`}>
            <div className="tile-label">{t(key as MessageKey)}</div>
            <div className="tile-value"><Link to={to}>{n}</Link></div>
          </div>
        ))}
      </div>
      <p className="muted">{m.last_received_at ? t("home.messages.last", { ago: formatAgo(m.last_received_at) }) : t("home.messages.none")}</p>
    </section>
  );
}

function usageText(c: ClientFigures): string {
  const u = c.usage_month_to_date;
  if (u.value == null) return t("home.usage.insufficient");
  const note = u.status === "complete" ? "" : ` (${t(`home.usage.${u.status}` as MessageKey)})`;
  return `${u.lower_bound ? "≥ " : ""}${formatDecimal(u.value)} ${u.unit}${note}`;
}

function Clients({ clients, tz }: { clients: ClientFigures[]; tz: string }) {
  return (
    <section aria-label={t("home.clients")}>
      <h2>{t("home.clients")}</h2>
      <p className="muted">{t("home.clientsHint")}</p>
      {clients.length === 0 ? <p className="muted">{t("home.noClients")}</p> : (
        <table className="data">
          <thead><tr><th>{t("clients.name")}</th><th>{t("home.usageMonth")}</th><th>{t("home.points")}</th><th>{t("home.reconciliation")}</th></tr></thead>
          <tbody>
            {clients.map((c) => {
              const r = c.reconciliation;
              return (
                <tr key={c.id}>
                  <td><Link to={`/clients/${c.id}`}>{c.name}</Link></td>
                  <td>{usageText(c)}</td>
                  <td>{c.usage_month_to_date.points.map((p) => p.name).join(", ") || "—"}</td>
                  <td>{!r ? <span className="muted">{t("home.noReconciliation")}</span> : (
                    <>
                      {t("home.difference")}: {formatDecimal(r.difference)} {r.unit}
                      {r.difference_percent != null && ` (${formatDecimal(r.difference_percent)} %)`}
                      {" · "}{t(`home.assessment.${r.assessment}` as MessageKey)}
                      <div className="muted">{r.template} · {formatDate(r.period_start, tz)} – {formatDate(r.period_end, tz)}</div>
                    </>
                  )}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}
