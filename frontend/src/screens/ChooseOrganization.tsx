import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, ApiError, call } from "../api/client";
import type { Organization } from "../api/types";
import { useSession } from "../auth/session";
import { Button, ErrorNotice, Loading, Notice } from "../components/ui";
import { t } from "../i18n";

export function ChooseOrganization() {
  const [params] = useSearchParams();
  const [orgs, setOrgs] = useState<Organization[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const { me, refresh } = useSession();
  const navigate = useNavigate();
  const returnTo = params.get("return_to") ?? "/";

  useEffect(() => {
    call<{ organizations: Organization[] }>(api.GET("/api/auth/organizations")).then((r) => setOrgs(r.organizations), setError);
  }, []);

  async function choose(id: string) {
    setError(null);
    try {
      await call(api.POST("/api/auth/session", { body: { organization_id: id } }));
      await refresh();
      navigate(returnTo);
    } catch (e) {
      setError(e);
    }
  }

  const expired = error instanceof ApiError && error.status === 401;
  return (
    <div className="centered">
      <div className="card">
        <h1>{t("choose.title")}</h1>
        {expired ? (
          <Notice kind="warning">{t("choose.expired")} <Link to="/signin">{t("signin.title")}</Link></Notice>
        ) : (
          <ErrorNotice error={error} />
        )}
        {!orgs && !error && <Loading />}
        {orgs && (
          <>
            <p className="muted">{t("choose.intro")}</p>
            <div className="row" style={{ flexDirection: "column", alignItems: "stretch" }}>
              {orgs.map((o) => (
                <Button key={o.id} variant={me?.organization.id === o.id ? "primary" : "default"} onClick={() => choose(o.id)}>
                  {o.name}
                </Button>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
