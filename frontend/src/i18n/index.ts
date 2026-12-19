import { en, type MessageKey } from "./en";

const catalogs: Record<string, Record<string, string>> = { en };
let current: Record<string, string> = en;

export function setLanguage(lang: string): void {
  current = catalogs[lang] ?? en;
}

/** The message for a key, with {name} placeholders filled in. A missing key shows the key itself. */
export function t(key: MessageKey, vars: Record<string, string | number> = {}): string {
  const text = current[key] ?? en[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (m, name: string) => (name in vars ? String(vars[name]) : m));
}

/** Plain-language explanation for an API refusal code. */
export function errorText(code: string | undefined | null): string {
  const key = `error.${code}`;
  return key in current ? current[key] : (en as Record<string, string>)[key] ?? t("error.generic");
}

export type { MessageKey };
