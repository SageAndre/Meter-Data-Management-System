// The main menu (N1, 2026-12-22): organised by operational responsibility, not by module. Only sections with
// working screens are listed; Reports & Reconciliation joins
// when it is built. A section can hold several screens, shown as tabs above them.
import type { IconName } from "./components/icons";
import type { MessageKey } from "./i18n";

export type NavScreen = { to: string; label: MessageKey; permission?: string };
export type NavSection = {
  key: string; label: MessageKey; icon: IconName; screens: NavScreen[];
  /** Listed for people holding at least one of these; without it, for everyone. Hiding a section is a
   *  convenience: the API and the database decide what someone may do. */
  anyOf?: string[];
  count?: "exceptions";
};
export type NavGroup = { label?: MessageKey; sections: NavSection[] };

export const NAV: NavGroup[] = [
  { sections: [
    { key: "dashboard", label: "nav.dashboard", icon: "dashboard", screens: [{ to: "/", label: "nav.dashboard" }] },
    { key: "map", label: "nav.map", icon: "map", screens: [{ to: "/map", label: "nav.map" }] },
  ] },
  { label: "nav.group.business", sections: [
    { key: "customers", label: "nav.customers", icon: "customers", screens: [{ to: "/clients", label: "nav.customers" }] },
    { key: "metering", label: "nav.metering", icon: "meter", screens: [
      { to: "/meters", label: "nav.meters" }, { to: "/uploads", label: "nav.uploads", permission: "import.run" }] },
    { key: "stock", label: "nav.stock", icon: "box", screens: [
      { to: "/stock/meters", label: "nav.stockMeters" }, { to: "/stock/supplies", label: "nav.supplies" }, { to: "/stock/places", label: "nav.stockPlaces" }] },
    { key: "field", label: "nav.field", icon: "job", screens: [{ to: "/field-jobs", label: "nav.field" }] },
  ] },
  { label: "nav.group.data", sections: [
    { key: "consumption", label: "nav.consumptionSection", icon: "chart", screens: [
      { to: "/consumption", label: "nav.consumption" }, { to: "/readings", label: "nav.readings" }] },
  ] },
  { label: "nav.group.monitoring", sections: [
    { key: "exceptions", label: "nav.exceptions", icon: "alert", count: "exceptions", screens: [{ to: "/exceptions", label: "nav.exceptions" }] },
    { key: "communications", label: "nav.communications", icon: "signal", screens: [
      { to: "/gateways", label: "nav.gateways" }, { to: "/messages", label: "nav.messages" }] },
    { key: "technical", label: "nav.technical", icon: "tools",
      anyOf: ["integration.manage", "import.run", "decoder.author", "decoder.approve", "decoder.assign", "catalog.manage"],
      screens: [{ to: "/integrations", label: "nav.integrations" }, { to: "/decoders", label: "nav.decoders" }] },
  ] },
  { label: "nav.group.system", sections: [
    { key: "access", label: "nav.access", icon: "users", anyOf: ["user.manage", "organization.manage"], screens: [
      { to: "/users", label: "nav.users" }, { to: "/settings/sign-in", label: "nav.signInSettings", permission: "organization.manage" }] },
    { key: "configuration", label: "nav.configuration", icon: "settings", anyOf: ["organization.manage", "catalog.manage", "exception.manage"],
      screens: [{ to: "/settings/reporting", label: "nav.reporting" }, { to: "/settings/exceptions", label: "nav.exceptionSettings" }] },
  ] },
];

/** Whether a screen, or a record opened inside it, is what the address shows. */
export function onScreen(screen: NavScreen, pathname: string): boolean {
  return screen.to === "/" ? pathname === "/" : pathname === screen.to || pathname.startsWith(`${screen.to}/`);
}

export function currentSection(pathname: string): NavSection | undefined {
  return NAV.flatMap((g) => g.sections).find((s) => s.screens.some((x) => onScreen(x, pathname)));
}
