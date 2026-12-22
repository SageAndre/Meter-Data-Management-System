import type { CommState, Communication } from "../api/types";
import { formatAgo, formatInstant } from "../format";
import { t, type MessageKey } from "../i18n";

// Communication state (W2, OW-P4). Always shown as a word beside its colour, and always with the evidence
// behind it: the last uplink time and the reporting profile that judged it.

export const STATES: CommState[] = ["online", "delayed", "offline", "unknown"];
const TONE: Record<CommState, string> = { online: "tag-good", delayed: "tag-warning", offline: "tag-danger", unknown: "tag-muted" };
export const TILE_TONE: Record<CommState, string> = { online: "good", delayed: "warn", offline: "bad", unknown: "unknown" };

export function StateTag({ state }: { state: CommState }) {
  return <span className={`tag ${TONE[state]}`}>{t(`state.${state}` as MessageKey)}</span>;
}

export function duration(seconds: number): string {
  // 24 h and 72 h read better than 1 d and 3 d; whole weeks and longer read as days.
  if (seconds % 86400 === 0 && seconds >= 7 * 86400) return t("duration.days", { n: seconds / 86400 });
  if (seconds % 3600 === 0) return t("duration.hours", { n: seconds / 3600 });
  return t("duration.minutes", { n: Math.round(seconds / 60) });
}

export function profileRule(p: { expected_seconds: number; offline_after_seconds: number }): string {
  return t("state.rule", { expected: duration(p.expected_seconds), offline: duration(p.offline_after_seconds) });
}

/** "Daily reporting · organization default · provisional" with the rule underneath. */
export function ProfileLine({ c }: { c: Communication }) {
  if (!c.profile) return <span className="muted">{t("state.noProfile")}</span>;
  const p = c.profile;
  return (
    <span>
      {p.name} <span className="muted">· {t(`state.source.${p.source}` as MessageKey)}</span>
      {p.basis === "provisional_default" && <> <span className="tag tag-warning" title={t("state.provisionalHint")}>{t("state.provisional")}</span></>}
      <br /><span className="muted">{profileRule(p)}</span>
    </span>
  );
}

/** Last heard, and when the state changes next if nothing arrives. */
export function StateEvidence({ c, tz }: { c: Communication; tz?: string }) {
  if (!c.last_uplink_at) return <span className="muted">{t("profile.neverHeard")}</span>;
  const next = c.state === "online" ? c.delayed_from && t("state.delayedFrom", { at: formatInstant(c.delayed_from, tz) })
    : c.state === "delayed" ? c.offline_from && t("state.offlineFrom", { at: formatInstant(c.offline_from, tz) })
    : c.state === "offline" && c.offline_from ? t("state.offlineSince", { at: formatInstant(c.offline_from, tz) }) : null;
  return (
    <>
      {t("profile.lastHeard", { ago: formatAgo(c.last_uplink_at) })}
      <br />{formatInstant(c.last_uplink_at, tz)}
      {next && <><br /><span className="muted">{next}</span></>}
    </>
  );
}
