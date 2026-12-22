import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { useSession } from "../auth/session";
import { Button } from "../components/ui";
import { t, type MessageKey } from "../i18n";
import { GlobalSearch } from "./Search";

// Screens arrive step by step (plan §7); the ones not built yet are listed, not linked.
const NAV: { to?: string; label: MessageKey; permission?: string }[] = [
  { to: "/", label: "nav.home" },
  { to: "/clients", label: "nav.clients" },
  { to: "/meters", label: "nav.meters" },
  { to: "/exceptions", label: "nav.exceptions" },
  { to: "/messages", label: "nav.messages" },
  { to: "/gateways", label: "nav.gateways" },
  { to: "/integrations", label: "nav.integrations" },
  { to: "/decoders", label: "nav.decoders" },
  { label: "nav.reconciliation" },
  { to: "/users", label: "nav.users" },
  { to: "/settings/reporting", label: "nav.reporting" },
  { to: "/settings/exceptions", label: "nav.exceptionSettings" },
  { to: "/settings/sign-in", label: "nav.signInSettings", permission: "organization.manage" },
];

export function Shell() {
  const { me, signOut, can } = useSession();
  const navigate = useNavigate();
  if (!me) return null;
  return (
    <div className="shell">
      <nav aria-label="Main">
        <div className="brand">{t("app.name")}</div>
        {NAV.filter((n) => !n.permission || can(n.permission)).map((n) =>
          n.to ? (
            <NavLink key={n.label} to={n.to} end={n.to === "/"}>{t(n.label)}</NavLink>
          ) : (
            <span key={n.label} className="soon" title={t("nav.soon", { label: t(n.label) })}>{t(n.label)}</span>
          ),
        )}
      </nav>
      <main>
        <div className="topbar">
          <GlobalSearch />
          <span className="row">
            <span>{t("shell.signedInAs", { name: me.user.display_name, organization: me.organization.name })}</span>
            <Button onClick={() => navigate("/choose-organization")}>{t("shell.switch")}</Button>
            <Button onClick={async () => { await signOut(); navigate("/signin"); }}>{t("shell.signOut")}</Button>
          </span>
        </div>
        <div className="content"><Outlet /></div>
      </main>
    </div>
  );
}
