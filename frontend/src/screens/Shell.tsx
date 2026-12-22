import { useEffect, useRef, useState, type MouseEvent } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { api, call } from "../api/client";
import type { ExceptionSummary } from "../api/types";
import { useSession } from "../auth/session";
import { Icon } from "../components/icons";
import { t } from "../i18n";
import { currentSection, NAV, onScreen, type NavScreen } from "../nav";
import { GlobalSearch } from "./Search";

const COLLAPSED_KEY = "mdms.nav.collapsed";

/** Icons only: as last chosen on this device; until someone chooses, on narrow screens. */
function useCollapsed(): [boolean, () => void] {
  const [collapsed, setCollapsed] = useState(() => {
    try {
      const kept = localStorage.getItem(COLLAPSED_KEY);
      if (kept) return kept === "yes";
    } catch { /* storage refused: use the screen width */ }
    return window.matchMedia?.("(max-width: 60rem)").matches ?? false;
  });
  const toggle = () => {
    const next = !collapsed;
    try { localStorage.setItem(COLLAPSED_KEY, next ? "yes" : "no"); } catch { /* nothing kept */ }
    setCollapsed(next);
  };
  return [collapsed, toggle];
}

/** Active exceptions for the menu, read again as people move between screens. */
function useExceptionCount(pathname: string): number | null {
  const [n, setN] = useState<number | null>(null);
  useEffect(() => {
    let live = true;
    call<ExceptionSummary>(api.GET("/api/exceptions/summary")).then((s) => live && setN(s.active), () => live && setN(null));
    return () => { live = false; };
  }, [pathname]);
  return n;
}

function AccountMenu() {
  const { me, signOut } = useSession();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const outside = (e: Event) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const escape = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); trigger.current?.focus(); } };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("pointerdown", outside); document.removeEventListener("keydown", escape); };
  }, [open]);
  if (!me) return null;
  const initials = me.user.display_name.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
  return (
    <div className="account" ref={box}>
      <button ref={trigger} type="button" className="account-button" aria-expanded={open} aria-label={t("shell.account")} onClick={() => setOpen(!open)}>
        <span className="avatar" aria-hidden="true">{initials}</span>
        <span className="account-name"><strong>{me.user.display_name}</strong><span>{me.organization.name}</span></span>
        <Icon name="chevron" />
      </button>
      {open && (
        <div className="account-panel">
          <p className="muted small">{t("shell.signedInAs", { name: me.user.display_name, organization: me.organization.name })}</p>
          <button type="button" onClick={() => navigate("/choose-organization")}>{t("shell.switch")}</button>
          <button type="button" onClick={async () => { await signOut(); navigate("/signin"); }}>{t("shell.signOut")}</button>
        </div>
      )}
    </div>
  );
}

/** A click anywhere on a table row opens the record its leading link names. The link itself stays the way in
 *  for keyboards and screen readers. */
function openRow(e: MouseEvent<HTMLElement>) {
  const target = e.target as HTMLElement;
  if (e.defaultPrevented || target.closest("a, button, input, select, textarea, label, summary")) return;
  const link = target.closest("table.data tbody tr")?.querySelector<HTMLAnchorElement>("td:nth-child(-n+2) a[href]");
  if (!link || window.getSelection()?.toString()) return;             // selecting text is not opening
  if (e.ctrlKey || e.metaKey) window.open(link.href, "_blank", "noopener");
  else link.click();
}

export function Shell() {
  const { me, can } = useSession();
  const { pathname } = useLocation();
  const [collapsed, toggle] = useCollapsed();
  const exceptions = useExceptionCount(pathname);
  if (!me) return null;
  const allowed = (s: NavScreen) => !s.permission || can(s.permission);
  const section = currentSection(pathname);
  const tabs = section?.screens.filter(allowed) ?? [];

  return (
    <div className={`shell${collapsed ? " nav-collapsed" : ""}`}>
      <nav aria-label={t("nav.main")} className="main-nav">
        <div className="brand">{collapsed ? t("app.short") : t("app.name")}</div>
        {NAV.map((g, i) => {
          const sections = g.sections.filter((s) => (!s.anyOf || s.anyOf.some(can)) && s.screens.some(allowed));
          if (sections.length === 0) return null;
          return (
            <div key={i} className="nav-group" role={g.label && "group"} aria-label={g.label && t(g.label)}>
              {g.label && <div className="nav-heading" aria-hidden="true">{t(g.label)}</div>}
              {sections.map((s) => {
                const n = s.count === "exceptions" ? exceptions : null;
                const name = n ? t("nav.withCount", { label: t(s.label), n }) : t(s.label);
                return (
                  <Link key={s.key} to={s.screens.find(allowed)!.to} className={s === section ? "active" : undefined}
                    aria-current={s === section ? "page" : undefined} aria-label={name} title={collapsed ? name : undefined}>
                    <Icon name={s.icon} />
                    <span className="nav-label">{t(s.label)}</span>
                    {n ? <span className="nav-count">{n > 99 ? "99+" : n}</span> : null}
                  </Link>
                );
              })}
            </div>
          );
        })}
        <button type="button" className="nav-toggle" onClick={toggle} aria-label={t(collapsed ? "nav.expand" : "nav.collapse")} title={t(collapsed ? "nav.expand" : "nav.collapse")}>
          <Icon name={collapsed ? "expand" : "collapse"} /><span className="nav-label">{t("nav.collapse")}</span>
        </button>
      </nav>
      <main>
        <div className="topbar"><GlobalSearch /><AccountMenu /></div>
        {tabs.length > 1 && (
          <nav className="section-tabs" aria-label={t(section!.label)}>
            {tabs.map((s) => <NavLink key={s.to} to={s.to} className={onScreen(s, pathname) ? "active" : ""}>{t(s.label)}</NavLink>)}
          </nav>
        )}
        <div className="content" onClick={openRow}><Outlet /></div>
      </main>
    </div>
  );
}
