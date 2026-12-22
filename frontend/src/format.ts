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
