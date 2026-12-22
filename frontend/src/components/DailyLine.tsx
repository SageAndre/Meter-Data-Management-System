// One measure per day as a single line (one hue, no legend): used for signal over time. Days with no
// receptions break the line instead of dropping to zero. Hovering a day shows its value and note below the
// chart, and the same numbers are in the table view.
import { useId, useState } from "react";
import { formatDay } from "../format";
import { t } from "../i18n";

export type DailyPoint = { day: string; value: number | null; note?: string };

const W = 640, H = 170, PAD_L = 48, PAD_B = 28, PAD_T = 12, PAD_R = 10;

export function DailyLine({ points, title, unit }: { points: DailyPoint[]; title: string; unit: string }) {
  const id = useId();
  const [hover, setHover] = useState<number | null>(null);
  const vals = points.map((p) => p.value).filter((v): v is number => v !== null);
  if (!vals.length) return <p className="muted">{t("common.noData")}</p>;
  let lo = Math.floor(Math.min(...vals) / 5) * 5, hi = Math.ceil(Math.max(...vals) / 5) * 5;
  if (lo === hi) { lo -= 5; hi += 5; }
  const plotW = W - PAD_L - PAD_R, plotH = H - PAD_T - PAD_B;
  const slot = plotW / Math.max(points.length, 1);
  const x = (i: number) => PAD_L + slot * i + slot / 2;
  const y = (v: number) => PAD_T + plotH - ((v - lo) / (hi - lo)) * plotH;
  // Line segments over consecutive days that have a value.
  const segs: string[] = [];
  let cur = "";
  points.forEach((p, i) => {
    if (p.value === null) { if (cur) segs.push(cur); cur = ""; return; }
    cur += `${cur ? "L" : "M"}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`;
  });
  if (cur) segs.push(cur);
  const h = hover !== null ? points[hover] : null;
  const every = Math.ceil(points.length / 7);
  return (
    <figure className="usage-chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-labelledby={`${id}-t`} onMouseLeave={() => setHover(null)}>
        <title id={`${id}-t`}>{title}</title>
        {[0, 0.5, 1].map((f) => {
          const v = lo + (hi - lo) * f;
          return (
            <g key={f}>
              <line x1={PAD_L} x2={W - PAD_R} y1={y(v)} y2={y(v)} className="grid" />
              <text x={PAD_L - 6} y={y(v) + 4} textAnchor="end" className="axis">{Math.round(v)}</text>
            </g>
          );
        })}
        {hover !== null && <line x1={x(hover)} x2={x(hover)} y1={PAD_T} y2={PAD_T + plotH} className="grid" strokeDasharray="3 3" />}
        {segs.map((d, i) => <path key={i} d={d} fill="none" stroke="var(--color-chart)" strokeWidth={2} strokeLinejoin="round" />)}
        {points.map((p, i) => (
          <g key={p.day} onMouseEnter={() => setHover(i)}>
            <rect x={PAD_L + slot * i} y={PAD_T} width={slot} height={plotH} fill="transparent" />
            {p.value !== null && <circle cx={x(i)} cy={y(p.value)} r={hover === i ? 5 : 4} fill="var(--color-chart)"
              stroke="var(--color-surface)" strokeWidth={2} />}
            {(i % every === 0 || i === points.length - 1) &&
              <text x={x(i)} y={H - 8} textAnchor="middle" className="axis">{p.day.slice(8)}/{p.day.slice(5, 7)}</text>}
          </g>
        ))}
      </svg>
      <figcaption className="chart-tip" aria-live="polite">
        {h ? <>{formatDay(h.day)}: <strong>{h.value ?? t("common.none")}{h.value !== null && ` ${unit}`}</strong>{h.note && <> · {h.note}</>}</>
           : <span className="muted">{title}</span>}
      </figcaption>
      <details>
        <summary>{t("chart.table")}</summary>
        <table className="data">
          <thead><tr><th>{t("chart.day")}</th><th>{title}</th><th /></tr></thead>
          <tbody>{points.map((p) => <tr key={p.day}><td>{formatDay(p.day)}</td><td>{p.value ?? t("common.none")}</td><td className="muted">{p.note}</td></tr>)}</tbody>
        </table>
      </details>
    </figure>
  );
}
