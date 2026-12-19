import { useEffect, useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, call } from "../api/client";
import type { AuthConfig, Organization } from "../api/types";
import { useSession } from "../auth/session";
import { Button, ErrorNotice, Field, Loading, Notice } from "../components/ui";
import { errorText, t } from "../i18n";

export function SignIn() {
  const [params] = useSearchParams();
  const [config, setConfig] = useState<AuthConfig | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [devProvider, setDevProvider] = useState("");
  const [devSubject, setDevSubject] = useState("");
  const { refresh } = useSession();
  const navigate = useNavigate();
  const returnTo = params.get("return_to") ?? "/";
  const providerError = params.get("error");

  useEffect(() => {
    call<AuthConfig>(api.GET("/api/auth/config")).then(setConfig, setError);
  }, []);

  async function devSignIn(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const r = await call<{ signed_in: boolean; choose_organization?: Organization[] }>(
        api.POST("/api/auth/dev-login", { body: { identity_provider: devProvider, subject: devSubject } }));
      if (r.signed_in) {
        await refresh();
        navigate(returnTo);
      } else {
        navigate(`/choose-organization?return_to=${encodeURIComponent(returnTo)}`);
      }
    } catch (err) {
      setError(err);
    }
  }

  const loginUrl = `/api/auth/login?return_to=${encodeURIComponent(returnTo)}`;
  return (
    <div className="centered">
      <div className="card">
        <h1>{t("signin.title")}</h1>
        {providerError && <Notice kind="error">{errorText(providerError)}</Notice>}
        <ErrorNotice error={error} />
        {!config && !error && <Loading />}
        {config && (
          <>
            <p className="muted">{t("signin.intro")}</p>
            {config.oidc ? (
              <a className="btn btn-primary" href={loginUrl}>
                {config.provider === "entra" ? t("signin.microsoft") : t("signin.oidc", { provider: config.provider ?? "" })}
              </a>
            ) : (
              <Notice kind="warning">{t("signin.notConfigured")}</Notice>
            )}
            {config.dev_login && (
              <form onSubmit={devSignIn} aria-label={t("signin.dev.title")}>
                <h2>{t("signin.dev.title")}</h2>
                <p className="muted">{t("signin.dev.hint")}</p>
                <Field label={t("signin.dev.provider")} value={devProvider} onChange={(e) => setDevProvider(e.target.value)} required />
                <Field label={t("signin.dev.subject")} value={devSubject} onChange={(e) => setDevSubject(e.target.value)} required />
                <Button type="submit">{t("signin.dev.submit")}</Button>
              </form>
            )}
          </>
        )}
      </div>
    </div>
  );
}
