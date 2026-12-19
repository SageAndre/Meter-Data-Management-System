"""Sign-in, organization choice, sign-out and CSRF protection (A2, UI-P2, D-51).

Flow: /api/auth/login redirects to the identity provider with state, nonce and a PKCE challenge kept in a
signed short-lived cookie. /api/auth/callback verifies the ID token, maps (provider, subject) to an
invited or active user with tenancy.resolve_identity (as mdms_auth) and opens a database session with
tenancy.open_session. The session token is set in an HttpOnly cookie and never reaches JavaScript.
A user with several organizations chooses one; switching opens a new session and ends the old one.
"""

from __future__ import annotations

import datetime as dt
import secrets
import uuid
from urllib.parse import urlencode

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel

from mdms.api.deps import database, session_token
from mdms.api.oidc import OidcClient, OidcError, pkce_pair
from mdms.api.signing import Signer

router = APIRouter(prefix="/api/auth", tags=["auth"])

FLOW_COOKIE = "mdms_oidc"
PENDING_COOKIE = "mdms_pending"
FLOW_MAX_AGE = 600
PENDING_MAX_AGE = 600
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


# -- helpers -------------------------------------------------------------------------------------------

def _settings(request: Request):
    return request.app.state.settings


def _signer(request: Request) -> Signer:
    signer = getattr(request.app.state, "signer", None)
    if signer is None:
        raise HTTPException(status_code=503, detail="sign_in_not_configured")
    return signer


def _oidc(request: Request) -> OidcClient:
    client = getattr(request.app.state, "oidc", None)
    if client is None:
        raise HTTPException(status_code=404, detail="oidc_not_configured")
    return client


def safe_return_to(value: str | None) -> str:
    """Only same-site absolute paths; anything else returns to the start page."""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value or "\n" in value:
        return "/"
    return value


def _cookie(response: Response, request: Request, name: str, value: str, max_age: int,
            samesite: str = "strict", httponly: bool = True, path: str = "/") -> None:
    response.set_cookie(name, value, max_age=max_age, path=path, httponly=httponly,
                        secure=_settings(request).cookie_secure, samesite=samesite)


def _clear(response: Response, request: Request, name: str, path: str = "/", samesite: str = "strict") -> None:
    response.delete_cookie(name, path=path, secure=_settings(request).cookie_secure,
                           httponly=True, samesite=samesite)


def _organizations(conn: psycopg.Connection, user_id) -> list[dict]:
    return [{"id": str(r["organization_id"]), "name": r["name"]}
            for r in conn.execute("SELECT * FROM tenancy.user_organizations(%s)", (user_id,))]


def _open_session(conn: psycopg.Connection, request: Request, user_id, organization_id) -> str:
    hours = _settings(request).session_hours
    return conn.execute("SELECT tenancy.open_session(%s, %s, %s) AS t",
                        (user_id, organization_id, dt.timedelta(hours=hours))).fetchone()["t"]


def _set_session(response: Response, request: Request, token: str) -> None:
    s = _settings(request)
    _cookie(response, request, s.session_cookie, token, s.session_hours * 3600)
    _clear(response, request, PENDING_COOKIE)


def _sign_in(request: Request, db, user_id) -> tuple[str | None, list[dict]]:
    """Open a session when the user has exactly one organization; otherwise return the choices."""
    with db.transaction("mdms_auth") as conn:
        orgs = _organizations(conn, user_id)
        if len(orgs) == 1:
            return _open_session(conn, request, user_id, orgs[0]["id"]), orgs
    return None, orgs


def _resolve(db, provider: str, subject: str, email: str | None):
    """tenancy.resolve_identity in its own transaction, so a binding is kept even if later steps fail."""
    with db.transaction("mdms_auth") as conn:
        return conn.execute("SELECT tenancy.resolve_identity(%s, %s, %s) AS u",
                            (provider, subject, email)).fetchone()["u"]


def _refusal_code(exc: psycopg.Error) -> str:
    from mdms.api.errors import db_error_code
    return db_error_code(exc) or "sign_in_refused"


def _signin_redirect(error: str) -> RedirectResponse:
    return RedirectResponse("/signin?" + urlencode({"error": error}), status_code=303)


# -- CSRF (double submit) ------------------------------------------------------------------------------

async def csrf_middleware(request: Request, call_next):
    """Every state-changing API request must echo the CSRF cookie in a header.

    The session cookie is already SameSite=Strict; this is defence in depth. A response sets the CSRF
    cookie when the browser has none, so the first GET (for example /api/auth/config) provides it.
    """
    s = request.app.state.settings
    cookie = request.cookies.get(s.csrf_cookie)
    if request.method in UNSAFE_METHODS and request.url.path.startswith("/api/"):
        header = request.headers.get(s.csrf_header)
        if not cookie or not header or not secrets.compare_digest(cookie, header):
            return JSONResponse(status_code=403, content={"error": "csrf_failed"})
    response = await call_next(request)
    if not cookie:
        response.set_cookie(s.csrf_cookie, secrets.token_urlsafe(32), path="/", httponly=False,
                            secure=s.cookie_secure, samesite="strict")
    return response


# -- routes --------------------------------------------------------------------------------------------

@router.get("/config")
def auth_config(request: Request) -> dict:
    """Which sign-in methods are available, for the sign-in screen."""
    s = _settings(request)
    return {"oidc": s.oidc is not None and getattr(request.app.state, "signer", None) is not None,
            "provider": s.oidc.provider if s.oidc else None,
            "multi_tenant": bool(s.oidc and s.oidc.tenant_claim), "dev_login": s.dev_login}


@router.get("/login")
def login(request: Request, return_to: str | None = None) -> RedirectResponse:
    """Start sign-in at the identity provider."""
    client, signer = _oidc(request), _signer(request)
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    verifier, challenge = pkce_pair()
    try:
        url = client.authorization_url(state, nonce, challenge)
    except OidcError as e:
        return _signin_redirect(str(e))
    response = RedirectResponse(url, status_code=303)
    flow = signer.dumps("oidc_flow", {"state": state, "nonce": nonce, "verifier": verifier,
                                      "return_to": safe_return_to(return_to)}, FLOW_MAX_AGE)
    # Lax: the provider's redirect back to the callback is a cross-site top-level navigation.
    _cookie(response, request, FLOW_COOKIE, flow, FLOW_MAX_AGE, samesite="lax", path="/api/auth")
    return response


@router.get("/callback")
def callback(request: Request, db=Depends(database), code: str | None = None, state: str | None = None,
             error: str | None = None) -> RedirectResponse:
    """The identity provider returns here. Errors go back to the sign-in screen as short codes."""
    client, signer = _oidc(request), _signer(request)
    flow = signer.loads("oidc_flow", request.cookies.get(FLOW_COOKIE))

    def done(response: RedirectResponse) -> RedirectResponse:
        _clear(response, request, FLOW_COOKIE, path="/api/auth", samesite="lax")
        return response

    if error:
        return done(_signin_redirect("provider_error"))
    if not flow or not state or not secrets.compare_digest(state, flow["state"]) or not code:
        return done(_signin_redirect("state_mismatch"))
    try:
        claims = client.verify(client.exchange(code, flow["verifier"]), flow["nonce"])
        subject, email = client.identity(claims)
    except OidcError as e:
        return done(_signin_redirect(str(e)))
    try:
        user_id = _resolve(db, client.provider_key(claims), subject, email)
        token, orgs = _sign_in(request, db, user_id)
    except psycopg.errors.InsufficientPrivilege as e:
        return done(_signin_redirect(_refusal_code(e)))
    if not orgs:
        return done(_signin_redirect("no_active_membership"))
    return_to = flow["return_to"]
    if token:
        response = RedirectResponse(return_to, status_code=303)
        _set_session(response, request, token)
        return done(response)
    response = RedirectResponse("/choose-organization?" + urlencode({"return_to": return_to}), status_code=303)
    _cookie(response, request, PENDING_COOKIE,
            signer.dumps("pending_org", {"user": str(user_id)}, PENDING_MAX_AGE), PENDING_MAX_AGE)
    return done(response)


class DevLogin(BaseModel):
    identity_provider: str
    subject: str


@router.post("/dev-login")
def dev_login(body: DevLogin, request: Request, db=Depends(database)) -> JSONResponse:
    """Local development only (MDMS_DEV_LOGIN): sign in as an existing, already bound user.

    It never binds an invitation and never creates a user. Without the flag the route does not exist.
    """
    if not _settings(request).dev_login:
        raise HTTPException(status_code=404, detail="not_found")
    user_id = _resolve(db, body.identity_provider, body.subject, None)
    token, orgs = _sign_in(request, db, user_id)
    if not orgs:
        raise HTTPException(status_code=403, detail="no_active_membership")
    if token:
        response = JSONResponse({"signed_in": True, "organization_id": orgs[0]["id"]})
        _set_session(response, request, token)
        return response
    response = JSONResponse({"signed_in": False, "choose_organization": orgs})
    _cookie(response, request, PENDING_COOKIE,
            _signer(request).dumps("pending_org", {"user": str(user_id)}, PENDING_MAX_AGE), PENDING_MAX_AGE)
    return response


def _chooser(request: Request, db, token: str | None) -> tuple[uuid.UUID, bool]:
    """The user choosing an organization: from the pending cookie, or from the current session."""
    signer = getattr(request.app.state, "signer", None)
    pending = signer.loads("pending_org", request.cookies.get(PENDING_COOKIE)) if signer else None
    if pending:
        return uuid.UUID(pending["user"]), False
    if token:
        with db.transaction("mdms_app", token) as conn:
            uid = conn.execute("SELECT tenancy.current_user_id() AS u").fetchone()["u"]
        if uid:
            return uid, True
    raise HTTPException(status_code=401, detail="not_signed_in")


@router.get("/organizations")
def organizations(request: Request, db=Depends(database), token: str | None = Depends(session_token)) -> dict:
    """The organizations the user may work in now."""
    user_id, _ = _chooser(request, db, token)
    with db.transaction("mdms_auth") as conn:
        return {"organizations": _organizations(conn, user_id)}


class ChooseOrganization(BaseModel):
    organization_id: uuid.UUID


@router.post("/session")
def choose_organization(body: ChooseOrganization, request: Request, db=Depends(database),
                        token: str | None = Depends(session_token)) -> JSONResponse:
    """Open a session in the chosen organization. When switching, the previous session ends."""
    user_id, switching = _chooser(request, db, token)
    with db.transaction("mdms_auth") as conn:
        new_token = _open_session(conn, request, user_id, body.organization_id)
    if switching:
        with db.transaction("mdms_app", token) as conn:
            conn.execute("SELECT tenancy.end_current_session('switched_organization')")
    response = JSONResponse({"signed_in": True, "organization_id": str(body.organization_id)})
    _set_session(response, request, new_token)
    return response


@router.post("/logout")
def logout(request: Request, db=Depends(database), token: str | None = Depends(session_token)) -> JSONResponse:
    """Sign out: ends all of the user's sessions (UI-P2) and clears the cookies."""
    revoked = 0
    if token:
        with db.transaction("mdms_app", token) as conn:
            uid = conn.execute("SELECT tenancy.current_user_id() AS u").fetchone()["u"]
            if uid:
                revoked = conn.execute("SELECT tenancy.revoke_sessions(%s, 'signed_out') AS n",
                                       (uid,)).fetchone()["n"]
    response = JSONResponse({"signed_out": True, "sessions_ended": revoked})
    _clear(response, request, _settings(request).session_cookie)
    _clear(response, request, PENDING_COOKIE)
    return response
