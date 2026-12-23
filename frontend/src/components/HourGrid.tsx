// Usage per hour as a grid: a row per day, a column per hour, darker for more. It is a real table, so every value
// can be read by a screen reader, and "Show the numbers" writes them in the cells. An hour nothing is known about
// stays empty and is never shown as zero.
import { useState } from "react";
import type { HourDay } from "../api/types";
import { formatDay, formatDecimal } from "../format";
import { t } from "../i18n";

const STEPS = 5;
const HOURS = Array.from({ length: 24 }, (_, h) => h);
const span = (h: number) => `${String(h).padStart(2, "0")}:00–${String(h + 1).padStart(2, "0")}:00`;

export function HourGrid({ days, unit }: { days: HourDay[]; unit: string | null }) {
  const [at, setAt] = useState<{ day: string; hour: number; value: string | null } | null>(null);
  const [numbers, setNumbers] = useState(false);
  const max = Math.max(0, ...days.flatMap((d) => d.hours.map((v) => Number(v ?? 0))));
  const step = (v: string | null) => (v === null ? "none" : Number(v) <= 0 ? "0" : String(Math.max(1, Math.ceil((Number(v) / max) * STEPS))));
  const says = (v: string | null) => (v === null ? t("common.noData") : `${formatDecimal(v)} ${unit ?? t("portal.noUnit")}`);
  return (
    <figure className={`hour-grid${numbers ? " with-numbers" : ""}`}>
      <div className="hour-scroll">
        <table aria-label={t("portal.hourly")} onMouseLeave={() => setAt(null)}>
          <thead><tr><th scope="col">{t("chart.day")}</th>{HOURS.map((h) => <th key={h} scope="col" aria-label={span(h)}>{numbers || h % 3 === 0 ? String(h).padStart(2, "0") : ""}</th>)}</tr></thead>
          <tbody>{[...days].reverse().map((d) => (
            <tr key={d.day}><th scope="row">{formatDay(d.day).replace(/ \d{4}$/, "")}</th>
              {d.hours.map((v, h) => (
                <td key={h} data-step={step(v)} onMouseEnter={() => setAt({ day: d.day, hour: h, value: v })}>
                  <span className={numbers ? undefined : "visually-hidden"}>{v === null ? (numbers ? "" : t("common.noData")) : formatDecimal(v)}</span></td>))}
            </tr>))}</tbody>
        </table>
      </div>
      <figcaption>
        <span className="chart-tip" aria-live="polite">{at
          ? <>{formatDay(at.day)}, {span(at.hour)}: <strong>{says(at.value)}</strong></>
          : <span className="muted">{t("portal.hourlyHint")}</span>}</span>
        <span className="hour-scale" aria-hidden="true">0 {["0", "1", "2", "3", "4", "5"].map((s) => <i key={s} data-step={s} />)} {formatDecimal(String(max))} {unit}
          <i data-step="none" /> {t("common.noData")}</span>
        <label className="check"><input type="checkbox" checked={numbers} onChange={(e) => setNumbers(e.target.checked)} /> {t("portal.showNumbers")}</label>
      </figcaption>
    </figure>
  );
}
