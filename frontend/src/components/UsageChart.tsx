// Daily usage as single-series bars (one hue, no legend). A day the usage calculation could not complete is
// never drawn as a full bar: partial or lower-bound days are hatched, days without a value show a gap marker,
// and the status is in the tooltip and the table view, so it never relies on colour alone.
import { useId, useState } from "react";
import type { DailyUsage } from "../api/types";
import { formatDay } from "../format";
import { t, type MessageKey } from "../i18n";

const W = 640, H = 180, PAD_L = 44, PAD_B = 28, PAD_T = 12;

/** The exact value, or the approximate one when the exact value has no finite decimal. */
const amount = (d: DailyUsage) => d.value ?? d.approximate ?? null;
const text = (d: DailyUsage) => (d.value === null && d.approximate ? `≈ ${d.approximate}` : d.value ?? t("common.none"));

function complete(d: DailyUsage) {
  return amount(d) !== null && (d.status === "complete" || d.status === "complete_with_flags") && !d.lower_bound;
}

export function UsageChart({ days }: { days: DailyUsage[] }) {
  const id = useId();
  const [hover, setHover] = useState<number | null>(null);
  const values = days.map((d) => (amount(d) === null ? null : Number(amount(d))));
  const max = Math.max(0, ...values.filter((v): v is number => v !== null));
  const top = max > 0 ? niceCeil(max) : 1;
  const plotW = W - PAD_L - 8, plotH = H - PAD_B - PAD_T;
  const slot = plotW / Math.max(days.length, 1);
  const barW = Math.max(4, Math.min(28, slot - 2));
  const y = (v: number) => PAD_T + plotH - (v / top) * plotH;
  const unit = days[0]?.unit ?? "";
  const h = hover !== null ? days[hover] : null;

  return (
    <figure className="usage-chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-labelledby={`${id}-t`} onMouseLeave={() => setHover(null)}>
        <title id={`${id}-t`}>{t("profile.usage.chartTitle", { n: days.length, unit })}</title>
        <defs>
          <pattern id={`${id}-hatch`} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width="6" height="6" fill="var(--color-chart-soft)" />
            <line x1="0" y1="0" x2="0" y2="6" stroke="var(--color-chart)" strokeWidth="2" />
          </pattern>
        </defs>
        {[0, 0.5, 1].map((f) => (
          <g key={f}>
            <line x1={PAD_L} x2={W - 8} y1={y(top * f)} y2={y(top * f)} className="grid" />
            <text x={PAD_L - 6} y={y(top * f) + 4} textAnchor="end" className="axis">{trim(top * f)}</text>
          </g>
        ))}
        {days.map((d, i) => {
          const x = PAD_L + i * slot + (slot - barW) / 2;
          const v = values[i];
          const label = i % Math.ceil(days.length / 7) === 0 || i === days.length - 1;
          return (
            <g key={d.day} onMouseEnter={() => setHover(i)}>
              <rect x={PAD_L + i * slot} y={PAD_T} width={slot} height={plotH} fill="transparent" />
              {v !== null && v > 0 ? (
                <path d={roundedTop(x, y(v), barW, PAD_T + plotH - y(v))}
                  fill={complete(d) ? "var(--color-chart)" : `url(#${id}-hatch)`}
                  stroke={complete(d) ? "none" : "var(--color-chart)"} strokeWidth={complete(d) ? 0 : 1}
                  opacity={hover === null || hover === i ? 1 : 0.55} />
              ) : (
                <line x1={x} x2={x + barW} y1={PAD_T + plotH - 1} y2={PAD_T + plotH - 1}
                  className={v === null ? "nodata" : "zero"} />
              )}
              {label && <text x={x + barW / 2} y={H - 8} textAnchor="middle" className="axis">{d.day.slice(8)}/{d.day.slice(5, 7)}</text>}
            </g>
          );
        })}
      </svg>
      <figcaption className="chart-tip" aria-live="polite">
        {h ? <>{formatDay(h.day)}: <strong>{text(h)}{amount(h) !== null && ` ${h.unit}`}</strong>{" · "}{dayStatus(h)}</>
           : <span className="muted">{t("profile.usage.legend")}</span>}
      </figcaption>
      <details>
        <summary>{t("profile.usage.table")}</summary>
        <table className="data">
          <thead><tr><th>{t("profile.usage.day")}</th><th>{t("profile.usage.value", { unit })}</th><th>{t("profile.usage.status")}</th></tr></thead>
          <tbody>{[...days].reverse().map((d) => (
            <tr key={d.day}><td>{formatDay(d.day)}</td><td className="mono">{text(d)}</td><td>{dayStatus(d)}</td></tr>))}</tbody>
        </table>
      </details>
    </figure>
  );
}

function dayStatus(d: DailyUsage): string {
  const parts = [t(`profile.usage.s.${d.status}` as MessageKey)];
  if (d.lower_bound) parts.push(t("profile.usage.lowerBound"));
  if (d.partial_day) parts.push(t("profile.usage.today"));
  return parts.join(", ");
}

function niceCeil(v: number): number {
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p;
  return 10 * p;
}

function trim(v: number): string {
  return Number(v.toPrecision(4)).toString();
}

/** A bar with 4 px rounded top corners, square at the baseline. */
function roundedTop(x: number, y: number, w: number, h: number): string {
  const r = Math.min(4, w / 2, h);
  return `M${x},${y + h} V${y + r} Q${x},${y} ${x + r},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h} Z`;
}
