"""Settings from the environment. Nothing secret has a default."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class OidcSettings:
    """One OpenID Connect provider (D-51: Microsoft Entra ID preferred, any standard provider works).

    ``provider`` is the key stored in ``app_user.identity_provider`` and used when inviting users.
    ``issuer`` must be tenant-specific (for Entra: https://login.microsoftonline.com/<tenant id>/v2.0),
    never a multi-tenant alias, because the issuer is what limits who can sign in.
    """

    provider: str
    issuer: str
    client_id: str
    redirect_uri: str
    client_secret: str | None = None
    scopes: str = "openid profile email"
    subject_claim: str = "sub"          # Entra: "oid" (stable across apps in the tenant)
    email_claim: str = "email"          # Entra: "preferred_username" for a single-tenant issuer
    # Binding an invited user by email requires email_verified=true in the ID token, unless the provider
    # is trusted to assert the email claim (a tenant-specific Entra issuer whose usernames the tenant
    # administers). See docs/design/api-implementation-notes.md, A2.
    trust_email_claim: bool = False
    allowed_algorithms: tuple[str, ...] = ("RS256", "PS256", "ES256")


@dataclass(frozen=True)
class Settings:
    database_url: str
    pool_min: int = 1
    pool_max: int = 10
    session_cookie: str = "mdms_session"
    csrf_cookie: str = "mdms_csrf"
    csrf_header: str = "X-CSRF-Token"
    # The API must connect as a login role that is a member of mdms_app / mdms_auth / mdms_ingest and
    # neither superuser nor BYPASSRLS. Only tests of this guard may relax it.
    allow_privileged_login: bool = False
    secret_key: str | None = None         # HMAC key for short-lived sign-in cookies; required for sign-in
    cookie_secure: bool = True            # only local plain-HTTP development may turn this off
    session_hours: int = 8                # the database caps sessions at 24 hours
    oidc: OidcSettings | None = None
    dev_login: bool = False               # local development only: sign in as an existing bound user
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> "Settings":
        url = os.environ.get("MDMS_DATABASE_URL")
        if not url:
            raise RuntimeError("MDMS_DATABASE_URL is not set")
        oidc = None
        if os.environ.get("MDMS_OIDC_ISSUER"):
            missing = [n for n in ("MDMS_OIDC_PROVIDER", "MDMS_OIDC_CLIENT_ID", "MDMS_OIDC_REDIRECT_URI")
                       if not os.environ.get(n)]
            if missing:
                raise RuntimeError(f"OIDC is configured but {', '.join(missing)} not set")
            oidc = OidcSettings(
                provider=os.environ["MDMS_OIDC_PROVIDER"],
                issuer=os.environ["MDMS_OIDC_ISSUER"],
                client_id=os.environ["MDMS_OIDC_CLIENT_ID"],
                redirect_uri=os.environ["MDMS_OIDC_REDIRECT_URI"],
                client_secret=os.environ.get("MDMS_OIDC_CLIENT_SECRET") or None,
                scopes=os.environ.get("MDMS_OIDC_SCOPES", "openid profile email"),
                subject_claim=os.environ.get("MDMS_OIDC_SUBJECT_CLAIM", "sub"),
                email_claim=os.environ.get("MDMS_OIDC_EMAIL_CLAIM", "email"),
                trust_email_claim=_flag("MDMS_OIDC_TRUST_EMAIL_CLAIM", False),
            )
        return cls(
            database_url=url,
            pool_min=int(os.environ.get("MDMS_DB_POOL_MIN", "1")),
            pool_max=int(os.environ.get("MDMS_DB_POOL_MAX", "10")),
            secret_key=os.environ.get("MDMS_SECRET_KEY") or None,
            cookie_secure=_flag("MDMS_COOKIE_SECURE", True),
            session_hours=int(os.environ.get("MDMS_SESSION_HOURS", "8")),
            oidc=oidc,
            dev_login=_flag("MDMS_DEV_LOGIN", False),
        )
