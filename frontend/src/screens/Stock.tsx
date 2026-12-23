// Inventory & Supplies (R3): meters that are not installed and where they are kept, supplies counted per place,
// and the places themselves.
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { StockLocation, StockMeters, StockState, SupplyDetail, SupplyRow } from "../api/types";
import { useSession } from "../auth/session";
import { Button, ErrorNotice, Field, Loading, Notice, Select } from "../components/ui";
import { CloseDetail, SplitView, useKeepQuery } from "../components/workspace";
import { formatDecimal, formatInstant, toIso } from "../format";
import { t, type MessageKey } from "../i18n";

const STATES: StockState[] = ["in_stock", "unplaced", "installed", "retired"];
const KINDS: StockLocation["kind"][] = ["store", "vehicle", "person", "other"];
const PERMISSION = "meter.register";

function useLocations() {
  const [locations, setLocations] = useState<StockLocation[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const load = useCallback(() => call<{ locations: StockLocation[] }>(api.GET("/api/stock/locations")).then((r) => setLocations(r.locations), setError), []);
  useEffect(() => { load(); }, [load]);
  return { locations, open: (locations ?? []).filter((l) => l.active), error, load };
}
const placeOptions = (places: { id: string; name: string }[], empty: MessageKey) => [{ value: "", label: t(empty) }, ...places.map((l) => ({ value: l.id, label: l.name }))];

// -- meters ------------------------------------------------------------------------------------------------

export function StockMetersScreen() {
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const [params, setParams] = useSearchParams();
  const state = (params.get("state") ?? "in_stock") as StockState, place = params.get("place") ?? "", query = params.get("q") ?? "";
  const [q, setQ] = useState(query);
  const [data, setData] = useState<StockMeters | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [version, setVersion] = useState(0);
  const { locations, open, error: placesError, load: loadPlaces } = useLocations();
  useEffect(() => {
    let current = true;
    setPicked([]); setError(null);
    call<StockMeters>(api.GET("/api/stock/meters", { params: { query: { state, location_id: place || undefined, q: query || undefined } } }))
      .then((r) => current && setData(r), (e) => current && setError(e));
    return () => { current = false; };
  }, [state, place, query, version]);
  function set(changes: Record<string, string>) {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) if (v) next.set(k, v); else next.delete(k);
    setParams(next);
  }
  const movable = can(PERMISSION) && (state === "in_stock" || state === "unplaced");
  const rows = data?.meters ?? [];
  return (
    <section>
      <h1>{t("stock.meters.title")}</h1>
      <div className="segmented" role="group" aria-label={t("stock.where")}>
        {STATES.map((s) => <button key={s} type="button" aria-pressed={state === s} className={state === s ? "on" : ""}
          onClick={() => set({ state: s === "in_stock" ? "" : s, place: "" })}>{t(`stock.state.${s}` as MessageKey)}{data && ` (${data.counts[s]})`}</button>)}
      </div>
      <p className="muted">{t(`stock.explain.${state}` as MessageKey)}</p>
      <div className="row filters">
        {state === "in_stock" && <Select label={t("stock.place")} value={place} onChange={(e) => set({ place: e.target.value })} options={placeOptions(locations ?? [], "stock.anyPlace")} />}
        <form className="field" role="search" onSubmit={(e) => { e.preventDefault(); set({ q: q.trim() }); }}>
          <label htmlFor="stock-q">{t("stock.find")}</label><input id="stock-q" type="search" value={q} onChange={(e) => setQ(e.target.value)} />
        </form>
      </div>
      <ErrorNotice error={error ?? placesError} />
      {movable && locations && open.length === 0 && <Notice>{t("stock.noPlaces")} <Link to="/stock/places">{t("stock.addPlace")}</Link></Notice>}
      {movable && picked.length > 0 && <MoveMeters ids={picked} places={open}
        onDone={() => { setVersion((v) => v + 1); loadPlaces(); }} />}
      {!data ? (!error && <Loading />) : rows.length === 0 ? <p className="muted">{t("stock.none")}</p> : (
        <>
          <table className="data">
            <thead><tr>
              {movable && <th><input type="checkbox" aria-label={t("stock.pickAll")} checked={picked.length === rows.length}
                onChange={(e) => setPicked(e.target.checked ? rows.map((m) => m.meter_id) : [])} /></th>}
              <th>{t("meters.number")}</th><th>{t("meters.serial")}</th><th>{t("meters.model")}</th>
              {state !== "installed" && <th>{t(state === "in_stock" ? "stock.place" : state === "retired" ? "stock.reason" : "stock.removed")}</th>}
              {(state === "in_stock" || state === "retired") && <th>{t("stock.since")}</th>}</tr></thead>
            <tbody>{rows.map((m) => (
              <tr key={m.meter_id}>
                {movable && <td><input type="checkbox" aria-label={t("stock.pick", { meter: m.meter_number ?? m.serial })} checked={picked.includes(m.meter_id)}
                  onChange={(e) => setPicked((p) => (e.target.checked ? [...p, m.meter_id] : p.filter((x) => x !== m.meter_id)))} /></td>}
                <td><Link to={`/meters/${m.meter_id}`}>{m.meter_number ?? m.meter_id.slice(0, 8)}</Link></td><td>{m.serial}</td><td>{m.model}</td>
                {state === "in_stock" && <td>{m.location}{m.reference && <div className="muted small">{m.reference}</div>}</td>}
                {state === "retired" && <td>{m.note}</td>}
                {state === "unplaced" && <td>{m.removed_at ? formatInstant(m.removed_at, tz) : t("stock.neverPlaced")}</td>}
                {(state === "in_stock" || state === "retired") && <td className="nowrap">{m.moved_at && formatInstant(m.moved_at, tz)}</td>}
              </tr>))}</tbody>
          </table>
          {data.total > rows.length && <p className="muted">{t("stock.more", { shown: rows.length, total: data.total })}</p>}
        </>)}
    </section>
  );
}

/** Put the ticked meters somewhere, or retire them. */
function MoveMeters({ ids, places, onDone }: { ids: string[]; places: StockLocation[]; onDone: () => void }) {
  const [action, setAction] = useState<"placed" | "retired">("placed");
  const [place, setPlace] = useState(""), [at, setAt] = useState(""), [reference, setReference] = useState(""), [note, setNote] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const retire = action === "retired";
  async function save(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      await call(api.POST("/api/stock/meter-movements", { body: { meter_ids: ids, action, location_id: retire ? null : place, moved_at: at ? toIso(at) : null,
        reference: reference.trim() || null, note: note.trim() || null } }));
      onDone();
    } catch (x) { setError(x); setBusy(false); }
  }
  return (
    <form className="form-card boxed" aria-label={t("stock.move")} onSubmit={save}>
      <p><strong>{t(ids.length === 1 ? "stock.pickedOne" : "stock.picked", { n: ids.length })}</strong></p>
      <div className="field-row">
        <Select label={t("stock.action")} value={action} onChange={(e) => setAction(e.target.value as "placed")}
          options={[{ value: "placed", label: t("stock.put") }, { value: "retired", label: t("stock.retire") }]} />
        {!retire && <Select label={t("stock.putIn")} required value={place} onChange={(e) => setPlace(e.target.value)} options={placeOptions(places, "layout.choose")} />}
        <Field label={t("stock.when")} hint={t("jobs.finishedHint")} type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} />
      </div>
      <div className="field-row">
        <Field label={t("stock.reference")} hint={t("stock.referenceHint")} maxLength={200} value={reference} onChange={(e) => setReference(e.target.value)} />
        <Field label={t(retire ? "stock.retireWhy" : "stock.note")} required={retire} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />
      </div>
      {retire && <Notice kind="warning">{t("stock.retireWarning")}</Notice>}
      <ErrorNotice error={error} />
      <Button type="submit" variant={retire ? "danger" : "primary"} disabled={busy || (retire ? !note.trim() : !place)}>{t(retire ? "stock.retire" : "stock.saveMove")}</Button>
    </form>
  );
}

// -- supplies ----------------------------------------------------------------------------------------------

export function Supplies() {
  return <SplitView list={<SupplyList />} />;
}

function SupplyList() {
  const { can } = useSession();
  const [params] = useSearchParams();
  const [rows, setRows] = useState<SupplyRow[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const keep = useKeepQuery();
  const selected = useMatch("/stock/supplies/:id")?.params.id;
  const version = params.get("v");
  useEffect(() => { call<{ supplies: SupplyRow[] }>(api.GET("/api/stock/supplies")).then((r) => setRows(r.supplies), setError); }, [version]);
  return (
    <>
      <div className="pane-head"><h1>{t("supplies.title")}</h1>
        {can(PERMISSION) && <Link className="btn btn-primary" to={keep("/stock/supplies/new")}>{t("supplies.new")}</Link>}</div>
      <p className="muted">{t("supplies.intro")}</p>
      <ErrorNotice error={error} />
      {!rows ? (!error && <Loading />) : rows.length === 0 ? <p className="muted">{t("supplies.none")}</p> : (
        <table className="data">
          <thead><tr><th>{t("supplies.item")}</th><th className="num">{t("supplies.onHand")}</th><th className="num">{t("supplies.reorderAt")}</th></tr></thead>
          <tbody>{rows.map((s) => (
            <tr key={s.id} className={s.id === selected ? "selected" : undefined} aria-selected={s.id === selected}>
              <td><Link to={keep(`/stock/supplies/${s.id}`)}>{s.name}</Link>{s.low && <> <span className="tag tag-warning">{t("supplies.low")}</span></>}
                {!s.active && <> <span className="tag tag-muted">{t("stock.closed")}</span></>}</td>
              <td className="num nowrap">{formatDecimal(s.on_hand)} <span className="unit">{s.unit}</span></td>
              <td className="num">{s.reorder_at ? formatDecimal(s.reorder_at) : t("common.none")}</td>
            </tr>))}</tbody>
        </table>)}
    </>
  );
}

export function NewSupply() {
  const navigate = useNavigate();
  const [name, setName] = useState(""), [unit, setUnit] = useState(""), [reorder, setReorder] = useState("");
  const [error, setError] = useState<unknown>(null);
  async function save(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const r = await call<{ id: string }>(api.POST("/api/stock/supplies", { body: { name, unit, reorder_at: reorder || null } }));
      navigate(`/stock/supplies/${r.id}?v=${Date.now()}`);
    } catch (x) { setError(x); }
  }
  return (
    <article aria-label={t("supplies.new")}>
      <div className="pane-head"><h1>{t("supplies.new")}</h1><CloseDetail to="/stock/supplies" /></div>
      <ErrorNotice error={error} />
      <form onSubmit={save}>
        <Field label={t("supplies.name")} required maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />
        <Field label={t("supplies.unit")} hint={t("supplies.unitHint")} required maxLength={50} value={unit} onChange={(e) => setUnit(e.target.value)} />
        <Field label={t("supplies.reorderAt")} hint={t("supplies.reorderHint")} type="number" min={0} step="any" value={reorder} onChange={(e) => setReorder(e.target.value)} />
        <Button type="submit" variant="primary">{t("supplies.create")}</Button>
      </form>
    </article>
  );
}

type SupplyAction = "received" | "used" | "moved" | "counted";
const ACTIONS: SupplyAction[] = ["received", "used", "moved", "counted"];

export function SupplyPane() {
  const { id } = useParams();
  const { me, can } = useSession();
  const tz = me?.organization.time_zone;
  const [params, setParams] = useSearchParams();
  const [s, setS] = useState<SupplyDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [step, setStep] = useState<SupplyAction | null>(null);
  const [reorder, setReorder] = useState<string | null>(null);
  const { locations, open } = useLocations();
  const load = useCallback(() => call<SupplyDetail>(api.GET("/api/stock/supplies/{item_id}", { params: { path: { item_id: id! } } })).then(setS, setError), [id]);
  useEffect(() => { setS(null); setStep(null); setReorder(null); setError(null); load(); }, [load]);
  async function run(work: Promise<unknown>) {
    setError(null);
    try {
      await work;
      setStep(null); setReorder(null);
      await load();
      const next = new URLSearchParams(params); next.set("v", String(Date.now())); setParams(next, { replace: true });      // refresh the list beside it
    } catch (e) { setError(e); }
  }
  if (error && !s) return <><div className="pane-head"><span /><CloseDetail to="/stock/supplies" /></div><ErrorNotice error={error} /></>;
  if (!s) return <Loading />;
  const path = { params: { path: { item_id: s.id } } };
  return (
    <article aria-label={s.name}>
      <div className="pane-head"><h1>{s.name}</h1><CloseDetail to="/stock/supplies" /></div>
      <dl className="facts">
        <div className="fact"><dt>{t("supplies.onHand")}</dt><dd><strong>{formatDecimal(s.on_hand)}</strong> {s.unit}{s.low && <> <span className="tag tag-warning">{t("supplies.low")}</span></>}</dd></div>
        {s.places.map((p) => <div className="fact" key={p.id}><dt className="verbatim">{p.name}</dt><dd>{formatDecimal(p.on_hand)} {s.unit}</dd></div>)}
        <div className="fact"><dt>{t("supplies.reorderAt")}</dt><dd>{s.reorder_at ? `${formatDecimal(s.reorder_at)} ${s.unit}` : t("common.none")}</dd></div>
      </dl>
      <ErrorNotice error={error} />
      {can(PERMISSION) && locations && open.length === 0 && <Notice>{t("stock.noPlaces")} <Link to="/stock/places">{t("stock.addPlace")}</Link></Notice>}
      {can(PERMISSION) && open.length > 0 && (step ? <SupplyForm key={step} action={step} item={s} places={open} onCancel={() => setStep(null)}
        onSave={(body) => run(call(api.POST("/api/stock/supplies/{item_id}/movements", { ...path, body })))} />
        : reorder !== null ? (
          <form className="form-card boxed" onSubmit={(e) => { e.preventDefault(); run(call(api.PATCH("/api/stock/supplies/{item_id}", { ...path, body: { reorder_at: reorder || null } }))); }}>
            <Field label={t("supplies.reorderAt")} hint={t("supplies.reorderHint")} type="number" min={0} step="any" value={reorder} onChange={(e) => setReorder(e.target.value)} />
            <div className="row"><Button type="submit" variant="primary">{t("common.save")}</Button><Button onClick={() => setReorder(null)}>{t("common.cancel")}</Button></div>
          </form>
        ) : (
          <div className="row">{ACTIONS.map((a) => <Button key={a} onClick={() => setStep(a)}>{t(`supplies.do.${a}` as MessageKey)}</Button>)}
            <Button onClick={() => setReorder(s.reorder_at ?? "")}>{t("supplies.changeReorder")}</Button></div>))}
      <h2>{t("supplies.movements")}</h2>
      {s.movements.length === 0 ? <p className="muted">{t("supplies.noMovements")}</p> : (
        <table className="data">
          <thead><tr><th>{t("stock.when")}</th><th>{t("supplies.what")}</th><th>{t("stock.place")}</th><th className="num">{t("supplies.change")}</th></tr></thead>
          <tbody>{s.movements.map((m) => (
            <tr key={m.id}><td>{formatInstant(m.recorded_at, tz)}<div className="muted small">{m.recorded_by}</div></td>
              <td>{t(`supplies.did.${m.action}` as MessageKey)}{(m.reference || m.note) && <div className="muted small">{[m.reference, m.note].filter(Boolean).join(" · ")}</div>}</td>
              <td>{m.location}</td><td className="num nowrap">{m.quantity.startsWith("-") ? "" : "+"}{formatDecimal(m.quantity)}</td></tr>))}</tbody>
        </table>)}
    </article>
  );
}

type SupplyBody = { action: SupplyAction; location_id: string; to_location_id: string | null; quantity: string; reference: string | null; note: string | null };

function SupplyForm({ action, item, places, onSave, onCancel }: { action: SupplyAction; item: SupplyDetail; places: StockLocation[]; onSave: (b: SupplyBody) => void; onCancel: () => void }) {
  const [place, setPlace] = useState(places.length === 1 ? places[0]!.id : ""), [to, setTo] = useState("");
  const [n, setN] = useState(""), [reference, setReference] = useState(""), [note, setNote] = useState("");
  // Taking away is only possible where there is some.
  const from = action === "used" || action === "moved" ? item.places : places;
  const held = item.places.find((p) => p.id === place)?.on_hand ?? "0";
  return (
    <form className="form-card boxed" aria-label={t(`supplies.do.${action}` as MessageKey)} onSubmit={(e) => { e.preventDefault();
      onSave({ action, location_id: place, to_location_id: action === "moved" ? to : null, quantity: n, reference: reference.trim() || null, note: note.trim() || null }); }}>
      <div className="field-row">
        <Select label={t(action === "moved" ? "supplies.from" : "stock.place")} required value={from.some((p) => p.id === place) ? place : ""} onChange={(e) => setPlace(e.target.value)} options={placeOptions(from, "layout.choose")} />
        {action === "moved" && <Select label={t("supplies.to")} required value={to} onChange={(e) => setTo(e.target.value)} options={placeOptions(places.filter((p) => p.id !== place), "layout.choose")} />}
        <Field label={t(action === "counted" ? "supplies.counted" : "supplies.howMany", { unit: item.unit })} hint={place ? t("supplies.heldThere", { n: formatDecimal(held), unit: item.unit }) : undefined}
          required type="number" min={0} step="any" value={n} onChange={(e) => setN(e.target.value)} />
      </div>
      <div className="field-row">
        <Field label={t("stock.reference")} hint={t("stock.referenceHint")} maxLength={200} value={reference} onChange={(e) => setReference(e.target.value)} />
        <Field label={t("stock.note")} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />
      </div>
      <div className="row"><Button type="submit" variant="primary">{t("common.save")}</Button><Button onClick={onCancel}>{t("common.cancel")}</Button></div>
    </form>
  );
}

// -- places ------------------------------------------------------------------------------------------------

export function StockPlaces() {
  const { can } = useSession();
  const { locations, error: loadError, load } = useLocations();
  const [name, setName] = useState(""), [kind, setKind] = useState<StockLocation["kind"]>("store");
  const [error, setError] = useState<unknown>(null);
  async function run(work: Promise<unknown>, after?: () => void) {
    setError(null);
    try { await work; after?.(); await load(); } catch (e) { setError(e); }
  }
  return (
    <section>
      <h1>{t("places.title")}</h1>
      <p className="muted">{t("places.intro")}</p>
      <ErrorNotice error={error ?? loadError} />
      {can(PERMISSION) && (
        <form className="form-card boxed" aria-label={t("stock.addPlace")} onSubmit={(e) => { e.preventDefault(); run(call(api.POST("/api/stock/locations", { body: { name, kind } })), () => setName("")); }}>
          <div className="field-row">
            <Field label={t("places.name")} required maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />
            <Select label={t("places.kind")} value={kind} onChange={(e) => setKind(e.target.value as StockLocation["kind"])} options={KINDS.map((k) => ({ value: k, label: t(`places.kind.${k}` as MessageKey) }))} />
          </div>
          <Button type="submit" variant="primary">{t("stock.addPlace")}</Button>
        </form>)}
      {!locations ? (!loadError && <Loading />) : locations.length === 0 ? <p className="muted">{t("places.none")}</p> : (
        <table className="data">
          <thead><tr><th>{t("places.name")}</th><th>{t("places.kind")}</th><th className="num">{t("places.meters")}</th><th className="num">{t("places.supplies")}</th><th /></tr></thead>
          <tbody>{locations.map((l) => (
            <tr key={l.id}><td>{l.name}{!l.active && <> <span className="tag tag-muted">{t("stock.closed")}</span></>}</td><td>{t(`places.kind.${l.kind}` as MessageKey)}</td>
              <td className="num">{l.meters ? <Link to={`/stock/meters?place=${l.id}`}>{l.meters}</Link> : 0}</td><td className="num">{l.supplies}</td>
              <td>{can(PERMISSION) && (l.active ? l.meters === 0 && l.supplies === 0 : true) && <Button
                onClick={() => run(call(api.PATCH("/api/stock/locations/{location_id}", { params: { path: { location_id: l.id } }, body: { active: !l.active } })))}>
                {t(l.active ? "places.close" : "places.reopen")}</Button>}</td></tr>))}</tbody>
        </table>)}
    </section>
  );
}
