"""Settings from the environment. Nothing secret has a default."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


OSM_TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
OSM_ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
ENTRA_AUTHORITY = "https://login.microsoftonline.com"


@dataclass(frozen=True)
class OidcSettings:
    """The sign-in application (D-51: Microsoft Entra ID by default, any standard OIDC provider works).

    Two modes:
    - **Multi-tenant** (``tenant_claim`` set, the Entra default): one application registration serves every
      customer. ``issuer`` is the provider's multi-tenant discovery address; each ID token's issuer must be
      the template filled with its own tenant claim, and the identity's provider key is
      ``<provider>:<tenant>``. Which tenants may sign in to which organization is data
      (``tenancy.organization_identity_provider``), never configuration.
    - **Single issuer** (``tenant_claim`` None): ``issuer`` is checked exactly and the provider key is
      ``provider``. For local development (for example Keycloak) or a customer's own OIDC provider.
    """

    provider: str
    issuer: str
    client_id: str
    redirect_uri: str
    client_secret: str | None = None
    scopes: str = "openid profile email"
    subject_claim: str = "sub"          # Entra: "oid" (stable for the user across apps in the tenant)
    email_claim: str = "email"          # Entra: "preferred_username" (the work account's sign-in name)
    tenant_claim: str | None = None     # Entra: "tid"
    # Binding an invited user by email requires email_verified=true in the ID token, unless the provider
    # is trusted to assert the email claim. For Entra this holds because the tenant is one the organization
    # registered and administers. See docs/design/api-implementation-notes.md, A2.
    trust_email_claim: bool = False
    allowed_algorithms: tuple[str, ...] = ("RS256", "PS256", "ES256")

    @classmethod
    def entra(cls, client_id: str, redirect_uri: str, client_secret: str | None = None,
              authority: str = ENTRA_AUTHORITY) -> "OidcSettings":
        """Microsoft Entra ID, one multi-tenant app registration for all customers."""
        return cls(provider="entra", issuer=f"{authority.rstrip('/')}/organizations/v2.0", client_id=client_id,
                   redirect_uri=redirect_uri, client_secret=client_secret, scopes="openid profile email",
                   subject_claim="oid", email_claim="preferred_username", tenant_claim="tid",
                   trust_email_claim=True, allowed_algorithms=("RS256",))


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
    storage: str | None = None            # documents (D-53): file:///dir for development, s3://bucket/prefix otherwise
    # Base map drawn under the meters. Browsers fetch the tiles, so the provider sees which area is viewed (never
    # meters or customers). OpenStreetMap's public tiles suit development and light use; its policy warns
    # commercial services that access can be withdrawn, so a deployment should name its own provider.
    map_tile_url: str | None = OSM_TILES  # MDMS_MAP_TILE_URL; "none" shows meters without a base map
    map_attribution: str = OSM_ATTRIBUTION
    map_max_zoom: int = 19
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> "Settings":
        url = os.environ.get("MDMS_DATABASE_URL")
        if not url:
            raise RuntimeError("MDMS_DATABASE_URL is not set")
        oidc = None
        if os.environ.get("MDMS_ENTRA_CLIENT_ID"):
            if not os.environ.get("MDMS_ENTRA_REDIRECT_URI"):
                raise RuntimeError("Entra sign-in is configured but MDMS_ENTRA_REDIRECT_URI is not set")
            oidc = OidcSettings.entra(os.environ["MDMS_ENTRA_CLIENT_ID"], os.environ["MDMS_ENTRA_REDIRECT_URI"],
                                      os.environ.get("MDMS_ENTRA_CLIENT_SECRET") or None,
                                      os.environ.get("MDMS_ENTRA_AUTHORITY", ENTRA_AUTHORITY))
        elif os.environ.get("MDMS_OIDC_ISSUER"):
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
        tiles = os.environ.get("MDMS_MAP_TILE_URL") or OSM_TILES
        attribution = os.environ.get("MDMS_MAP_ATTRIBUTION")
        if tiles not in (OSM_TILES, "none") and not attribution:
            raise RuntimeError("MDMS_MAP_TILE_URL is set but MDMS_MAP_ATTRIBUTION is not: map providers require it")
        return cls(
            database_url=url,
            pool_min=int(os.environ.get("MDMS_DB_POOL_MIN", "1")),
            pool_max=int(os.environ.get("MDMS_DB_POOL_MAX", "10")),
            secret_key=os.environ.get("MDMS_SECRET_KEY") or None,
            cookie_secure=_flag("MDMS_COOKIE_SECURE", True),
            session_hours=int(os.environ.get("MDMS_SESSION_HOURS", "8")),
            oidc=oidc,
            dev_login=_flag("MDMS_DEV_LOGIN", False),
            map_tile_url=None if tiles == "none" else tiles,
            map_attribution=attribution or OSM_ATTRIBUTION,
            map_max_zoom=int(os.environ.get("MDMS_MAP_MAX_ZOOM", "19")),
            storage=os.environ.get("MDMS_STORAGE") or None,
        )
