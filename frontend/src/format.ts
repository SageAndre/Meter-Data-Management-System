// Dates in the organization's time zone (D-35: display only; stored instants are UTC).
export function formatInstant(iso: string | null | undefined, timeZone?: string): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("en-GB", { timeZone, year: "numeric", month: "short", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function formatDate(iso: string | null | undefined, timeZone?: string): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString("en-GB", { timeZone, year: "numeric", month: "short", day: "2-digit" });
}

/** Hex string split into bytes: "0A1B" -> ["0A", "1B"]. */
export function bytesOf(hex: string | null | undefined): string[] {
  return hex ? hex.match(/.{1,2}/g) ?? [] : [];
}

/** "3 h ago", "2 days ago": how long since an instant, for "last heard" (the instant itself is always shown too). */
export function formatAgo(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return "—";
  const s = Math.max(0, Math.round((now.getTime() - new Date(iso).getTime()) / 1000));
  if (s < 60) return `${s} s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 172800) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} days ago`;
}

/** The calendar day of an instant in the organization's time zone, as YYYY-MM-DD (for grouping). */
export function dayKey(iso: string, timeZone?: string): string {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date(iso));
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? "";
  return `${get("year")}-${get("month")}-${get("day")}`;
}

/** "Mon 21 Dec 2026" for a YYYY-MM-DD day (a calendar date, no time zone shift). */
export function formatDay(day: string): string {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-GB", { timeZone: "UTC", weekday: "short", day: "2-digit", month: "short", year: "numeric" }).replace(",", "");
}

export function formatTime(iso: string, timeZone?: string): string {
  return new Date(iso).toLocaleTimeString("en-GB", { timeZone, hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

/** An exact decimal string with thousands separators; the digits themselves are never rounded. */
export function formatDecimal(value: string | null | undefined): string {
  if (value == null) return "—";
  const [int, frac] = value.split(".");
  const sign = int.startsWith("-") ? "-" : "";
  const grouped = int.replace("-", "").replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return sign + grouped + (frac ? "." + frac : "");
}

/** The last n calendar days (in the given time zone), oldest first, as YYYY-MM-DD. */
export function periodDays(n: number, timeZone?: string): string[] {
  const out: string[] = [];
  for (let i = n - 1; i >= 0; i--) out.push(dayKey(new Date(Date.now() - i * 86400000).toISOString(), timeZone));
  return [...new Set(out)];
}

/** An instant as the value of a datetime-local input, in the browser's time, and back. */
export function localInput(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}
export const toIso = (local: string) => new Date(local).toISOString();
