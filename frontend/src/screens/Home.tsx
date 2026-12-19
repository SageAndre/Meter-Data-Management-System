import { useSession } from "../auth/session";
import { Page } from "../components/ui";
import { t } from "../i18n";

export function Home() {
  const { me } = useSession();
  if (!me) return null;
  return (
    <Page title={t("home.title")}>
      <p>{t("home.welcome", { name: me.user.display_name })}</p>
      <p className="muted">{t("home.timeZone", { zone: me.organization.time_zone })}</p>
      <h2>{t("home.permissions")}</h2>
      {me.permissions.length === 0 ? (
        <p className="muted">{t("home.noPermissions")}</p>
      ) : (
        <p>{me.permissions.map((p) => <span key={p} className="tag mono">{p}</span>)}</p>
      )}
    </Page>
  );
}
