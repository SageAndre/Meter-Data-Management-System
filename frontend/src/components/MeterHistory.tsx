// What happened to a meter, newest first, each entry with who recorded it.
import { Link } from "react-router-dom";
import type { HistoryEvent } from "../api/types";
import { useSession } from "../auth/session";
import { formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";
import { SeverityTag, typeLabel } from "../screens/Exceptions";
import { locationSource } from "./Location";

function who(by: HistoryEvent["by"]): string {
  if (!by) return "";
  return by.name ?? (by.kind === "system" ? t("profile.history.system") : t("profile.history.someone"));
}

export function MeterHistory({ events }: { events: HistoryEvent[] }) {
  const { me } = useSession();
  const tz = me?.organization.time_zone;
  if (events.length === 0) return <p className="muted">{t("profile.history.none")}</p>;
  return (
    <ol className="history">
      {events.map((e, i) => (
        <li key={i} className={e.superseded ? "superseded" : undefined}>
          <div className="when">{formatInstant(e.at, tz)}</div>
          <div className="what">
            <strong>{e.exception_id
              ? <Link to={`/exceptions/${e.exception_id}`}>{t(`profile.history.${e.kind}` as MessageKey, describe(e))}</Link>
              : t(`profile.history.${e.kind}` as MessageKey, describe(e))}</strong>
            {e.severity && <> <SeverityTag severity={e.severity} /></>}
            {e.client_id && <> · <Link to={`/clients/${e.client_id}`}>{t("profile.history.openClient")}</Link></>}
            {(e.earliest && e.latest && e.earliest !== e.latest) && (
              <div className="muted">{t("profile.history.between", { from: formatInstant(e.earliest, tz), to: formatInstant(e.latest, tz) })}</div>)}
            {e.reported && <div className="muted">{t("profile.history.reported", { text: e.reported })}</div>}
            {e.reason && <div className="muted">{t("profile.history.reason", { text: e.reason })}</div>}
            {(e.superseded || e.correction) && <div><span className="tag">{e.superseded ? t("profile.history.corrected") : t("profile.history.correction")}</span></div>}
            {e.by && <div className="muted small">{t("profile.history.by", { who: who(e.by), at: formatInstant(e.by.recorded_at, tz) })}</div>}
          </div>
        </li>
      ))}
    </ol>
  );
}

function describe(e: HistoryEvent): Record<string, string> {
  return {
    number: e.meter_number ?? "", model: e.comm_model ?? "", technology: e.technology ?? "", basis: e.link_basis ?? "",
    namespace: e.namespace ?? "", value: e.value ?? "", client: e.client ?? t("profile.history.noClient"), site: e.site ?? "",
    point: e.measurement_point ?? "", action: e.action ?? "", type: e.exception_type ? typeLabel(e.exception_type) : "",
    title: e.title ?? "", who: e.captured_by ?? "", place: e.place ?? "", lat: e.latitude ?? "", lon: e.longitude ?? "", source: e.kind === "located" ? locationSource({
      capture_method: e.capture_method === "device" ? "device" : "manual", accuracy_m: e.accuracy_m ?? null }) : "",
  };
}

