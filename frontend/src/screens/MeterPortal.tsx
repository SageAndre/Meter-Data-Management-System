// The tabs that make a meter's page a portal: everything about it at a glance, its usage per day and hour, what it
// sends as it arrives, and its photos and documents. Which alarms, measurements and hourly values appear depends
// only on what the meter's decoder definition produces; nothing here knows a manufacturer.
import { lazy, Suspense, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { ApiError, api, call, readCookie } from "../api/client";
import type { Communication, HistoryEvent, HourlyUsage, MeterFile, MeterOverview, MeterTrends, PointConsumption, ReportingSettings,
  TimelineMessage } from "../api/types";
import { useLoad } from "../api/useLoad";
import { useSession } from "../auth/session";
import { ProfileLine, StateEvidence, TILE_TONE, profileRule } from "../components/CommState";
import { DailyLine } from "../components/DailyLine";
import { HourGrid } from "../components/HourGrid";
import { locationSource } from "../components/Location";
import { MeterHistory } from "../components/MeterHistory";
import { Button, ErrorNotice, Field, Loading, Select } from "../components/ui";
import { UsageChart } from "../components/UsageChart";
import { dayKey, formatDate, formatDay, formatDecimal, formatInstant, formatTime, periodDays } from "../format";
import { t, type MessageKey } from "../i18n";
import { MeterExceptions } from "./Exceptions";
import { MeterJobs } from "./FieldJobs";
import { evidenceLabel } from "./MessageDetail";
import type { MeterTab } from "./MeterProfile";

const PlaceMap = lazy(() => import("../components/PlaceMap"));
const words = (code: string) => code.replace(/_/g, " ");

function Tile({ label, children, note, tone }: { label: string; children: ReactNode; note?: ReactNode; tone?: string }) {
  return (
    <div className={`tile${tone ? ` tile-${tone}` : ""}`}>
      <div className="tile-label">{label}</div>
      <div className="tile-value">{children}</div>
      {note && <div className="tile-note">{note}</div>}
    </div>
  );
}

/** Which reporting profile judged the state, and (with catalog.manage) a profile for this meter alone. */
function ReportingProfile({ c, meterId, onChanged }: { c: Communication; meterId: string; onChanged: () => void }) {
  const { can } = useSession();
  const manage = can("catalog.manage");
  const [settings, setSettings] = useState<ReportingSettings | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    if (manage) call<ReportingSettings>(api.GET("/api/reporting-profiles")).then(setSettings, setError);
  }, [manage]);
  const own = c.profile?.source === "meter" ? c.profile.id : "";

  async function choose(value: string) {
    setError(null);
    try {
      await call(api.PUT("/api/reporting-profiles/assignment", { body: { scope: "meter", target_id: meterId,
        reporting_profile_id: value || null } }));
      onChanged();
    } catch (e) { setError(e); }
  }

  return (
    <section className="reporting" aria-label={t("state.profile")}>
      <h2>{t("state.profile")}</h2>
      <p><ProfileLine c={c} /></p>
      <p className="muted small">{t("state.explain")}</p>
      {manage && settings && (
        <Select label={t("state.change")} value={own} onChange={(e) => choose(e.target.value)}
          options={[{ value: "", label: t("state.useInherited") },
            ...settings.profiles.filter((p) => p.active || p.id === own).map((p) => ({ value: p.id, label: `${p.name} (${profileRule(p)})` }))]} />
      )}
      <ErrorNotice error={error} />
    </section>
  );
}

function UsageTile({ label, u }: { label: string; u: { value: string | null; approximate?: string | null; unit: string; status: string; lower_bound: boolean; partial_day?: boolean } | null | undefined }) {
  const amount = u?.value ?? u?.approximate ?? null;
  return (
    <Tile label={label} note={u && [u.status !== "complete" || !u.partial_day ? t(`profile.usage.s.${u.status}` as MessageKey) : "", u.partial_day ? t("profile.usage.today") : ""].filter(Boolean).join(", ")}>
      {!u || amount === null ? t("common.noData") : <>{u.lower_bound && "≥ "}{u.value === null && "≈ "}{formatDecimal(amount)} <span className="unit">{u.unit}</span></>}
    </Tile>
  );
}

const EVENT = { raised: { tone: "bad", sign: "!" }, cleared: { tone: "good", sign: "✓" }, momentary: { tone: "unknown", sign: "•" } } as const;

/** One tile per alarm or state this meter has ever reported, so what is fine shows as well as what is not. */
function AlarmTiles({ o, tz }: { o: MeterOverview; tz?: string }) {
  const events = [...(o.events ?? [])].sort((a, b) => Number(b.state === "raised") - Number(a.state === "raised"));
  return (
    <section aria-label={t("portal.alarms")}>
      <h2>{t("portal.alarms")}</h2>
      {events.length === 0 ? <p className="muted">{t("portal.noAlarms")}</p> : (
        <div className="tiles tiles-small">{events.map((e) => (
          <Tile key={e.code} label={words(e.code)} tone={EVENT[e.state].tone} note={e.state === "raised" && e.since
            ? t("profile.since", { at: formatInstant(e.since, tz) }) : t("portal.lastReported", { at: formatInstant(e.occurred_at, tz) })}>
            <span aria-hidden="true">{EVENT[e.state].sign}</span> {t(`portal.state.${e.state}` as MessageKey)}
          </Tile>))}</div>
      )}
    </section>
  );
}

export function OverviewTab({ o, onChanged, onOpen }: { o: MeterOverview; onChanged: () => void; onOpen: (tab: MeterTab) => void }) {
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const c = o.communication, meterId = o.meter.id;
  const source = (id?: string | null) => id && <> · <Link to={`/messages/${id}`}>{t("profile.sourceMessage")}</Link></>;
  return (
    <div className="portal-grid">
      <div className="portal-main">
        <section className="portal-card" aria-label={t("portal.now")}>
          <div className="tiles">
            <Tile label={t("profile.status")} tone={TILE_TONE[c.state]} note={<StateEvidence c={c} tz={tz} />}>{t(`state.${c.state}` as MessageKey)}</Tile>
            {o.installation && <UsageTile label={t("portal.usageToday")} u={o.daily_usage.at(-1)} />}
            {o.installation && <UsageTile label={t("portal.usageMonth")} u={o.usage_month} />}
            {o.last_readings.map((r) => (
              <Tile key={r.register} label={t("profile.register", { register: r.register })}
                note={<>{formatInstant(r.measured_at, tz)}{r.quality_status !== "accepted" && <> · {r.quality_status}</>}{source(r.raw_message_id)}</>}>
                {formatDecimal(r.value)} <span className="unit">{r.unit}</span>
              </Tile>))}
            {o.latest_measurements.map((x) => (
              <Tile key={x.type} label={words(x.type)} note={<>{formatInstant(x.measured_at, tz)}{source(x.raw_message_id)}</>}>
                {x.value === null ? t("common.noData") : <>{formatDecimal(x.value)} <span className="unit">{x.unit}</span></>}
              </Tile>))}
          </div>
          <AlarmTiles o={o} tz={tz} />
        </section>
        <section className="portal-card" aria-label={t("portal.hourly")}>
          <Hourly meterId={meterId} title={t("portal.hourlyLast", { n: 7 })} />
        </section>
        <section className="portal-card" aria-label={t("portal.daily")}>
          <h2>{t("profile.usage.title", { n: o.daily_usage.length || 14 })}</h2>
          {o.daily_usage.length === 0 ? <p className="muted">{t("profile.usage.none")}</p> : <UsageChart days={o.daily_usage} />}
          <p><button type="button" className="linklike" onClick={() => onOpen("usage")}>{t("portal.moreUsage")}</button></p>
        </section>
        <section className="portal-card" aria-label={t("portal.recent")}><RecentHistory meterId={meterId} onOpen={onOpen} /></section>
      </div>
      <aside className="portal-side" aria-label={t("portal.about")}>
        <section className="portal-card" aria-label={t("portal.connectivity")}>
          <h2>{t("portal.connectivity")}</h2>
          {!c.uplink_at ? <p className="muted">{t("profile.neverHeard")}</p> : (
            <dl className="facts">
              <dt>{t("profile.network.gateway")}</dt><dd>{c.gateway_ref ? <Link className="mono" to={`/gateways/${encodeURIComponent(c.gateway_ref)}`}>{c.gateway_ref}</Link> : t("common.none")}</dd>
              <dt className="verbatim">RSSI</dt><dd>{c.rssi != null ? `${c.rssi} dBm` : t("common.none")}</dd>
              <dt className="verbatim">SNR</dt><dd>{c.snr != null ? `${c.snr} dB` : t("common.none")}</dd>
              <dt>{t("portal.frequency")}</dt><dd>{c.frequency_hz ? `${(c.frequency_hz / 1e6).toFixed(1)} MHz` : t("common.none")}</dd>
              <dt>{t("portal.heardBy")}</dt><dd>{t("profile.messages.gateways", { n: c.gateway_count ?? 0 })}</dd>
              <dt>{t("portal.lastMessage")}</dt><dd>{c.raw_message_id
                ? <Link to={`/messages/${c.raw_message_id}`}>{formatInstant(c.last_received_at, tz)}</Link> : formatInstant(c.last_received_at, tz)}{c.fport != null && <span className="muted"> · {t("messages.fport")} {c.fport}</span>}</dd>
            </dl>)}
          <p><button type="button" className="linklike" onClick={() => onOpen("network")}>{t("portal.allGateways")}</button></p>
        </section>
        <Place o={o} tz={tz} />
        <section className="portal-card"><MeterExceptions items={o.exceptions ?? []} /></section>
        <section className="portal-card"><MeterJobs meterId={meterId} installed={!!o.installation} /></section>
        <Photos meterId={meterId} onOpen={onOpen} />
        <div className="portal-card"><ReportingProfile c={c} meterId={meterId} onChanged={onChanged} /></div>
      </aside>
    </div>
  );
}

function Place({ o, tz }: { o: MeterOverview; tz?: string }) {
  const inst = o.installation;
  if (!inst) return null;
  const at = inst.location;
  return (
    <section className="portal-card" aria-label={t("location.title")}>
      <h2>{t("location.title")}</h2>
      {at && <Suspense fallback={<Loading />}>
        <PlaceMap latitude={at.latitude} longitude={at.longitude} state={o.communication.state} label={o.meter.meter_number} baseMap={o.base_map ?? null} /></Suspense>}
      <p className="small">{inst.address && <>{inst.address}<br /></>}
        <span className="muted">{t("profile.installedSince", { at: formatDate(inst.installed_latest, tz) })}{inst.uncertain && <> · {t("profile.installUncertain")}</>}</span><br />
        {at ? <>{at.latitude}, {at.longitude} <span className="muted">· {t("location.captured", { source: locationSource(at), who: at.captured_by, at: formatDate(at.captured_at, tz) })}</span>
          <br /><Link to={`/map?meter=${o.meter.id}`}>{t("map.show")}</Link></>
          : <span className="tag tag-warning">{t("location.none")}</span>}</p>
    </section>
  );
}

function RecentHistory({ meterId, onOpen }: { meterId: string; onOpen: (tab: MeterTab) => void }) {
  const { data, error } = useLoad(() => call<{ events: HistoryEvent[] }>(api.GET("/api/meters/{meter_id}/history", { params: { path: { meter_id: meterId } } })), [meterId]);
  return (
    <>
      <h2>{t("portal.recent")}</h2>
      <ErrorNotice error={error} />
      {!data ? (!error && <Loading />) : <MeterHistory events={data.events.slice(0, 5)} />}
      <p><button type="button" className="linklike" onClick={() => onOpen("history")}>{t("portal.allHistory")}</button></p>
    </>
  );
}

// -- usage --------------------------------------------------------------------------------------------------

/** Usage per hour, from the meter's own hourly values or from its register, never mixed. Hourly values whose hour
 *  isn't established are listed in the order they were sent. */
function Hourly({ meterId, title, first, last }: { meterId: string; title: string; first?: string; last?: string }) {
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const [choice, setChoice] = useState<"reported" | "calculated" | null>(null);
  const { data: d, error } = useLoad(() => call<HourlyUsage>(api.GET("/api/meters/{meter_id}/hourly",
    { params: { path: { meter_id: meterId }, query: { first, last } } })), [meterId, first, last]);
  const source = choice && d?.[choice] ? choice : d?.reported ? "reported" : "calculated";
  const shown = d?.[source];
  return (
    <>
      <div className="row portal-title"><h2>{title}</h2>
        {d?.reported && d.calculated && (
          <div className="segmented" role="group" aria-label={t("portal.source")}>
            {(["reported", "calculated"] as const).map((x) => <button key={x} type="button" aria-pressed={source === x} className={source === x ? "on" : ""}
              onClick={() => setChoice(x)}>{t(`portal.source.${x}`)}</button>)}</div>)}
      </div>
      <ErrorNotice error={error} />
      {!d ? (!error && <Loading />) : shown ? (
        <>
          <p className="muted small">{t(`portal.source.${source}.explain`)}{source === "reported" && d.reported!.evidence.map((e) => <span key={e}> <span className={`tag evidence-${e}`}>{evidenceLabel(e)}</span></span>)}</p>
          <HourGrid days={shown.days} unit={shown.unit} />
        </>
      ) : <p className="muted">{t("portal.noHourly")}</p>}
      {d && d.unplaced.length > 0 && (
        <details>
          <summary>{t("portal.unplaced", { n: d.unplaced.length })}</summary>
          <p className="muted small">{t("portal.unplacedExplain")}</p>
          <div className="hour-scroll"><table className="data small">
            <thead><tr><th>{t("messages.received")}</th>{(d.unplaced[0].values).map((_, i) => <th key={i}>{i + 1}</th>)}<th>{t("meters.detail.unit")}</th></tr></thead>
            <tbody>{d.unplaced.map((u) => (
              <tr key={u.raw_message_id}><td className="nowrap"><Link to={`/messages/${u.raw_message_id}`}>{formatInstant(u.received_at, tz)}</Link></td>
                {u.values.map((v, i) => <td key={i}>{v ?? t("common.none")}</td>)}<td>{u.unit ?? t("portal.noUnit")}</td></tr>))}</tbody>
          </table></div>
        </details>)}
    </>
  );
}

const shift = (day: string, days: number) => new Date(Date.parse(`${day}T00:00:00Z`) + days * 86400000).toISOString().slice(0, 10);

export function UsageTab({ o }: { o: MeterOverview }) {
  const { me } = useSession();
  const today = dayKey(new Date().toISOString(), me?.organization.time_zone);
  const [p, setP] = useState({ first: shift(today, -29), last: today });
  const hourFrom = shift(p.last, -30) > p.first ? shift(p.last, -30) : p.first;       // the grid holds at most 31 days
  const point = o.installation?.measurement_point_id;
  return (
    <>
      <div className="segmented" role="group" aria-label={t("consumption.period")}>
        {[7, 14, 30, 90].map((n) => { const first = shift(today, 1 - n), on = p.last === today && p.first === first;
          return <button key={n} type="button" aria-pressed={on} className={on ? "on" : ""} onClick={() => setP({ first, last: today })}>{t("consumption.days", { n })}</button>; })}
      </div>
      <div className="row filters">
        <Field label={t("consumption.first")} type="date" value={p.first} max={p.last} onChange={(e) => e.target.value && setP({ ...p, first: e.target.value })} />
        <Field label={t("consumption.last")} type="date" value={p.last} min={p.first} max={today} onChange={(e) => e.target.value && setP({ ...p, last: e.target.value })} />
      </div>
      {point ? <DailyUse pointId={point} first={p.first} last={p.last} /> : <p className="muted">{t("profile.usage.none")}</p>}
      <Hourly meterId={o.meter.id} first={hourFrom} last={p.last} title={t("portal.hourlyBetween", { first: formatDay(hourFrom), last: formatDay(p.last) })} />
      <Trends meterId={o.meter.id} />
    </>
  );
}

function DailyUse({ pointId, first, last }: { pointId: string; first: string; last: string }) {
  const { data: d, error } = useLoad(() => call<PointConsumption>(api.GET("/api/consumption/{point_id}",
    { params: { path: { point_id: pointId }, query: { first, last } } })), [pointId, first, last]);
  if (error) return <ErrorNotice error={error} />;
  if (!d) return <Loading />;
  const amount = d.usage.value ?? d.usage.approximate;
  return (
    <section aria-label={t("portal.daily")}>
      <h2>{t("portal.daily")}</h2>
      <p>{t("consumption.between", { first: formatDay(d.first), last: formatDay(d.last) })}: {amount === null ? <span className="muted">{t("consumption.noValue")}</span>
        : <strong>{d.usage.lower_bound && `${t("consumption.atLeast")} `}{d.usage.value === null && "≈ "}{formatDecimal(amount)} {d.usage.unit}</strong>}
        <span className="muted"> · {t(`profile.usage.s.${d.usage.status}` as MessageKey)}</span></p>
      {d.daily ? <UsageChart days={d.daily} /> : <p className="muted">{t("consumption.dailyTooLong")}</p>}
      {d.segments.length > 1 && <p className="muted small">{t("portal.severalMeters")}</p>}
      <p><Link to={`/consumption/${pointId}?${new URLSearchParams({ first, last })}`}>{t("portal.howWorkedOut")}</Link></p>
    </section>
  );
}

function Trends({ meterId }: { meterId: string }) {
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const { data: d, error } = useLoad(() => call<MeterTrends>(api.GET("/api/meters/{meter_id}/trends", { params: { path: { meter_id: meterId } } })), [meterId]);
  if (error) return <ErrorNotice error={error} />;
  if (!d) return <Loading />;
  return (
    <section aria-label={t("portal.trends")}>
      <h2>{t("portal.trends")}</h2>
      <p className="muted small">{t("portal.trendsHint", { n: d.days })}</p>
      {d.series.length === 0 ? <p className="muted">{t("common.noData")}</p> : (
        <div className="trend-grid">{d.series.map((s) => (
          <div key={`${s.type}|${s.unit}`}>
            <h3>{words(s.type)}</h3>
            <DailyLine title={words(s.type)} unit={s.unit ?? ""} points={periodDays(d.days, tz).map((day) => {
              const p = s.points.find((x) => x.day === day);
              return { day, value: p ? Number(p.value) : null, note: p && formatTime(p.measured_at, tz) };
            })} />
          </div>))}</div>)}
    </section>
  );
}

// -- event log ------------------------------------------------------------------------------------------------

const EVERY_MS = 10000;
const valueText = (v: unknown): string => (Array.isArray(v) ? v.map((x) => x ?? "?").join(", ") : v !== null && typeof v === "object" ? JSON.stringify(v) : String(v ?? t("common.none")));

/** Messages as they are received, each with its bytes and every decoded field. It looks for new ones every ten
 *  seconds while it runs; stopping or clearing changes only this screen, never what is stored. */
export function EventLogTab({ meterId }: { meterId: string }) {
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  const [rows, setRows] = useState<TimelineMessage[]>([]);
  const [running, setRunning] = useState(true);
  const [raw, setRaw] = useState(true);
  const [checked, setChecked] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const cleared = useRef(new Set<string>());
  useEffect(() => {
    if (!running) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    async function look() {
      if (!document.hidden) try {
        const r = await call<{ messages: TimelineMessage[] }>(api.GET("/api/meters/{meter_id}/timeline",
          { params: { path: { meter_id: meterId }, query: { limit: 25, detail: true } } }));
        if (!live) return;
        setRows((old) => {
          const got = new Set(r.messages.map((m) => m.id));
          return [...r.messages.filter((m) => !cleared.current.has(m.id)), ...old.filter((m) => !got.has(m.id))].slice(0, 200);
        });
        setChecked(new Date().toISOString()); setError(null);
      } catch (e) { if (live) setError(e); }
      if (live) timer = setTimeout(look, EVERY_MS);
    }
    look();
    return () => { live = false; clearTimeout(timer); };
  }, [meterId, running]);
  function clear() {
    rows.forEach((m) => cleared.current.add(m.id));
    setRows([]);
  }
  return (
    <>
      <p className="muted">{t("log.intro")}</p>
      <div className="row">
        <Button variant={running ? "default" : "primary"} onClick={() => setRunning(!running)}>{t(running ? "log.stop" : "log.start")}</Button>
        <Button onClick={clear} disabled={rows.length === 0}>{t("log.clear")}</Button>
        <label className="check"><input type="checkbox" checked={raw} onChange={(e) => setRaw(e.target.checked)} /> {t("log.raw")}</label>
        <span className="muted small">{running ? t("log.running") : t("log.stopped")}{checked && ` · ${t("log.checked", { at: formatTime(checked, tz) })}`}</span>
      </div>
      <ErrorNotice error={error} />
      {rows.length === 0 ? (checked && <p className="muted">{t("log.none")}</p>) : (
        <ol className="event-log" aria-label={t("profile.tab.log")}>{rows.map((m) => (
          <li key={m.id}>
            <div className="row"><Link to={`/messages/${m.id}`} className="tl-time">{formatInstant(m.received_at, tz)}</Link>
              <span className="tag">{t("messages.fport")} {m.fport ?? t("common.none")}</span>
              {m.frame_counter !== null && <span className="muted small">fCnt {m.frame_counter}</span>}
              {m.correlation && m.correlation !== "rejected" && !m.is_representative && <span className="tag">{t("messages.detail.duplicate")}</span>}
              <span className={`tag ${m.decoding?.startsWith("decoded") ? "tag-good" : "tag-danger"}`}>{m.decoding ? words(m.decoding) : t("profile.messages.notDecoded")}</span>
              <span className="muted small">{t("profile.messages.gateways", { n: m.gateways })}</span></div>
            {raw && <code className="break">{m.payload_hex ?? t("log.noPayload")}</code>}
            {!!m.fields?.length && <dl className="facts">{m.fields.map((x) => (
              <div key={x.name} className="fact"><dt>{words(x.name)}</dt><dd>{valueText(x.value)}{x.unit && ` ${x.unit}`}
                {x.evidence_basis === "unverified" && <> <span className="tag evidence-unverified">{evidenceLabel(x.evidence_basis)}</span></>}</dd></div>))}</dl>}
          </li>))}</ol>)}
    </>
  );
}

// -- photos and documents ---------------------------------------------------------------------------------------

const useFiles = (meterId: string, version = 0) =>
  useLoad(() => call<{ files: MeterFile[] }>(api.GET("/api/meters/{meter_id}/files", { params: { path: { meter_id: meterId } } })), [meterId, version]);
const contentUrl = (meterId: string, f: MeterFile) => `/api/meters/${meterId}/files/${f.id}/content`;
const isImage = (f: MeterFile) => f.media_type.startsWith("image/");

function Photos({ meterId, onOpen }: { meterId: string; onOpen: (tab: MeterTab) => void }) {
  const { data } = useFiles(meterId);
  const photos = data?.files.filter(isImage) ?? [];
  return (
    <section className="portal-card" aria-label={t("files.photos")}>
      <h2>{t("files.photos")}</h2>
      {photos.length > 0 ? <div className="photo-strip">{photos.slice(0, 4).map((f) => (
        <a key={f.id} href={contentUrl(meterId, f)} target="_blank" rel="noopener"><img src={contentUrl(meterId, f)} alt={f.title} loading="lazy" /></a>))}</div>
        : data && <p className="muted">{t("files.noPhotos")}</p>}
      <p><button type="button" className="linklike" onClick={() => onOpen("files")}>{t("files.open")}</button></p>
    </section>
  );
}

async function uploadFile(meterId: string, file: File, title: string) {
  const form = new FormData();
  form.append("file", file);
  form.append("title", title);
  let r: Response;
  try {
    r = await globalThis.fetch(`/api/meters/${meterId}/files`, { method: "POST", body: form, credentials: "same-origin",
      headers: { "X-CSRF-Token": decodeURIComponent(readCookie("mdms_csrf") ?? "") } });
  } catch { throw new ApiError(0, "network"); }
  if (!r.ok) throw new ApiError(r.status, (await r.json().catch(() => ({}))).error ?? "generic");
}

export function FilesTab({ meterId }: { meterId: string }) {
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const manage = can("installation.manage");
  const [version, setVersion] = useState(0);
  const { data, error } = useFiles(meterId, version);
  const [failed, setFailed] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [title, setTitle] = useState("");
  const [removing, setRemoving] = useState<{ id: string; reason: string } | null>(null);
  const picked = useRef<HTMLInputElement>(null);

  async function run(e: FormEvent, work: () => Promise<unknown>, after: () => void) {
    e.preventDefault();
    setFailed(null); setBusy(true);
    try { await work(); after(); setVersion((v) => v + 1); } catch (err) { setFailed(err); } finally { setBusy(false); }
  }
  return (
    <>
      <p className="muted">{t("files.intro")}</p>
      <ErrorNotice error={error ?? failed} />
      {!data ? (!error && <Loading />) : data.files.length === 0 ? <p className="muted">{t("files.none")}</p> : (
        <ul className="file-grid" aria-label={t("profile.tab.files")}>{data.files.map((f) => (
          <li key={f.id}>
            <a href={contentUrl(meterId, f)} target="_blank" rel="noopener">{isImage(f) ? <img src={contentUrl(meterId, f)} alt="" loading="lazy" />
              : <span className="file-kind">{f.media_type.split("/")[1].toUpperCase()}</span>}<strong>{f.title}</strong></a>
            <span className="muted small">{t("files.addedBy", { who: f.uploaded_by ?? t("profile.history.someone"), at: formatDate(f.uploaded_at, tz) })}
              {f.site && <><br />{f.site} · {f.measurement_point}</>}</span>
            {manage && (removing?.id === f.id ? (
              <form aria-label={t("files.removeOf", { title: f.title })} onSubmit={(e) => run(e, () => call(api.POST("/api/meters/{meter_id}/files/{file_id}/remove",
                { params: { path: { meter_id: meterId, file_id: f.id } }, body: { reason: removing.reason } })), () => setRemoving(null))}>
                <Field label={t("files.removeReason")} required minLength={3} hint={t("files.removeHint")} value={removing.reason} onChange={(e) => setRemoving({ id: f.id, reason: e.target.value })} />
                <div className="row"><Button type="submit" variant="danger" disabled={busy}>{t("files.remove")}</Button><Button onClick={() => setRemoving(null)}>{t("common.cancel")}</Button></div>
              </form>) : <button type="button" className="linklike small" aria-label={t("files.removeOf", { title: f.title })} onClick={() => setRemoving({ id: f.id, reason: "" })}>{t("files.remove")}</button>)}
          </li>))}</ul>)}
      {manage && (
        <form className="form-card boxed" aria-label={t("files.add")} onSubmit={(e) => { const file = picked.current?.files?.[0];
          run(e, () => (file ? uploadFile(meterId, file, title.trim()) : Promise.reject(new ApiError(0, "file_required"))),
            () => { setTitle(""); if (picked.current) picked.current.value = ""; }); }}>
          <h2>{t("files.add")}</h2>
          <div className="field"><label htmlFor="meter-file">{t("files.file")}</label>
            <input id="meter-file" ref={picked} type="file" accept="image/jpeg,image/png,image/webp,application/pdf" />
            <span className="hint">{t("figures.uploadHint")}</span></div>
          <Field label={t("files.title")} required maxLength={200} value={title} placeholder={t("files.titleExample")} onChange={(e) => setTitle(e.target.value)} />
          <Button type="submit" variant="primary" disabled={busy}>{t("files.add")}</Button>
        </form>)}
    </>
  );
}
