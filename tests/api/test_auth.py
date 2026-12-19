"""A2: OIDC sign-in, invitation binding, organization choice, sign-out, CSRF, dev login, users API."""

from __future__ import annotations

import time
import uuid

import httpx
import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from mdms.api.app import create_app
from mdms.api.auth import safe_return_to
from mdms.api.config import OidcSettings, Settings
from mdms.api.signing import Signer

from .conftest import signed_in
from .fake_idp import CLIENT_ID, ISSUER, FakeIdP, query

SECRET = "x" * 40
PROVIDER = "test"           # the world fixture's users use this identity provider key


@pytest.fixture(scope="module")
def idp():
    return FakeIdP()


@pytest.fixture(scope="module")
def auth_client(api_dsn, idp):
    settings = Settings(
        database_url=api_dsn, pool_min=1, pool_max=4, secret_key=SECRET, cookie_secure=False, dev_login=True,
        oidc=OidcSettings(provider=PROVIDER, issuer=ISSUER, client_id=CLIENT_ID,
                          redirect_uri="http://testserver/api/auth/callback", client_secret="s3cret"))
    app = create_app(settings, oidc_http=httpx.Client(transport=idp.transport()))
    with TestClient(app) as c:
        yield c


def csrf(c: TestClient) -> dict:
    if "mdms_csrf" not in c.cookies:
        c.get("/api/auth/config")
    return {"X-CSRF-Token": c.cookies["mdms_csrf"]}


def fresh(c: TestClient) -> TestClient:
    c.cookies.clear()
    return c


def sign_in(c: TestClient, idp: FakeIdP, claims: dict, return_to: str = "/meters", tamper=None):
    """Run the browser side of the flow; returns the callback response (not followed)."""
    r = c.get("/api/auth/login", params={"return_to": return_to}, follow_redirects=False)
    assert r.status_code == 303
    q = query(r.headers["location"])
    assert q["code_challenge_method"] == "S256" and q["client_id"] == CLIENT_ID
    full = {"nonce": q["nonce"], **claims}
    if tamper:
        full = tamper(full, q)
    code = idp.issue_code(full)
    return c.get("/api/auth/callback", params={"code": code, "state": q["state"]}, follow_redirects=False)


def invite(c: TestClient, world_token: str, email: str, roles=("decoder_author",)) -> str:
    with signed_in(c, world_token):
        r = c.post("/api/users", json={"email": email, "display_name": email.split("@")[0], "roles": list(roles)},
                   headers=csrf(c))
        assert r.status_code == 201, r.text
        return r.json()["id"]


def error_of(r) -> str:
    return query(r.headers["location"]).get("error")


# -- units ---------------------------------------------------------------------------------------------

def test_return_to_only_allows_local_paths():
    assert safe_return_to("/meters?x=1") == "/meters?x=1"
    for bad in (None, "", "https://evil.test/", "//evil.test", "/\\evil.test", "meters", "/a\nb"):
        assert safe_return_to(bad) == "/"


def test_signed_values_reject_tampering_other_purposes_and_expiry():
    s = Signer(SECRET)
    v = s.dumps("a", {"k": 1}, 60)
    assert s.loads("a", v)["k"] == 1
    assert s.loads("b", v) is None
    assert s.loads("a", v[:-2] + "xx") is None
    assert Signer("y" * 40).loads("a", v) is None
    assert s.loads("a", s.dumps("a", {"k": 1}, -1)) is None
    with pytest.raises(RuntimeError):
        Signer("short")


# -- OIDC flow -----------------------------------------------------------------------------------------

def test_auth_config(auth_client, client):
    assert auth_client.get("/api/auth/config").json() == {"oidc": True, "provider": PROVIDER, "dev_login": True}
    assert client.get("/api/auth/config").json() == {"oidc": False, "provider": None, "dev_login": False}


def test_invited_user_is_bound_on_first_sign_in(auth_client, idp, world):
    c = fresh(auth_client)
    uid = invite(c, world.a.tokens["admin"], "first.signin@alpha.test")
    c = fresh(auth_client)
    r = sign_in(c, idp, {"sub": "subj-first", "email": "First.Signin@alpha.test", "email_verified": True})
    assert r.status_code == 303 and r.headers["location"] == "/meters"
    cookie = r.headers.get_list("set-cookie")
    session = [h for h in cookie if h.startswith("mdms_session=")][0]
    assert "HttpOnly" in session and "samesite=strict" in session.lower()
    me = c.get("/api/me").json()
    assert me["user"]["id"] == uid and me["organization"]["id"] == str(world.a.org_id)
    assert me["permissions"] == ["decoder.author"]
    # PKCE verifier and client secret went to the token endpoint
    last = idp.token_requests[-1]
    assert last["code_verifier"] and last["redirect_uri"] == "http://testserver/api/auth/callback"
    with psycopg.connect(world.dsn) as db:
        row = db.execute("SELECT u.identity_provider_subject, u.status, m.status FROM tenancy.app_user u "
                         "JOIN tenancy.membership m ON m.user_id = u.id WHERE u.id = %s", (uid,)).fetchone()
        assert row == ("subj-first", "active", "active")
        assert db.execute("SELECT count(*) FROM audit.audit_log WHERE action = 'user.bind_identity' "
                          "AND entity_id = %s", (uid,)).fetchone()[0] == 1
    # The next sign-in finds the user by subject alone.
    c = fresh(auth_client)
    r = sign_in(c, idp, {"sub": "subj-first"})
    assert r.status_code == 303 and r.headers["location"] == "/meters"


def test_unverified_email_never_binds(auth_client, idp, world):
    c = fresh(auth_client)
    invite(c, world.a.tokens["admin"], "unverified@alpha.test")
    c = fresh(auth_client)
    r = sign_in(c, idp, {"sub": "subj-unverified", "email": "unverified@alpha.test"})
    assert error_of(r) == "not_invited"
    r = sign_in(c, idp, {"sub": "subj-unverified", "email": "unverified@alpha.test", "email_verified": "true"})
    assert error_of(r) == "not_invited"          # only the JSON boolean true counts


def test_unknown_person_is_refused(auth_client, idp):
    r = sign_in(fresh(auth_client), idp, {"sub": "stranger", "email": "stranger@else.test", "email_verified": True})
    assert error_of(r) == "not_invited" and "mdms_session" not in auth_client.cookies


def test_email_of_a_bound_user_cannot_be_claimed_by_another_subject(auth_client, idp, world):
    # alpha's admin is bound to subject 'alpha-admin'
    r = sign_in(fresh(auth_client), idp, {"sub": "attacker", "email": "admin@alpha.test", "email_verified": True})
    assert error_of(r) == "identity_conflict"


def test_disabled_user_is_refused(auth_client, idp, world):
    c = fresh(auth_client)
    uid = invite(c, world.a.tokens["admin"], "soon.disabled@alpha.test")
    r = sign_in(fresh(auth_client), idp, {"sub": "subj-dis", "email": "soon.disabled@alpha.test", "email_verified": True})
    assert r.status_code == 303 and r.headers["location"] == "/meters"
    with psycopg.connect(world.dsn) as db:
        db.execute("UPDATE tenancy.app_user SET status = 'disabled' WHERE id = %s", (uid,))
    assert fresh(auth_client).get("/api/me").status_code == 401
    r = sign_in(auth_client, idp, {"sub": "subj-dis"})
    assert error_of(r) == "user_disabled"


@pytest.mark.parametrize("case", ["nonce", "audience", "issuer", "expired", "foreign_key", "alg_none", "state"])
def test_tokens_that_do_not_verify_are_refused(auth_client, idp, case):
    c = fresh(auth_client)
    if case == "state":
        r = c.get("/api/auth/login", follow_redirects=False)
        code = idp.issue_code({"sub": "alpha-admin", "nonce": query(r.headers["location"])["nonce"]})
        r = c.get("/api/auth/callback", params={"code": code, "state": "forged"}, follow_redirects=False)
        assert error_of(r) == "state_mismatch"
        return
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def tamper(claims, q):
        if case == "nonce":
            return {**claims, "nonce": "wrong"}
        if case == "audience":
            return {**claims, "aud": "someone-else"}
        if case == "issuer":
            return {**claims, "iss": "https://idp.example.test/other-tenant/v2.0"}
        if case == "expired":
            return {**claims, "exp": int(time.time()) - 3600, "iat": int(time.time()) - 7200}
        if case == "foreign_key":
            return {**claims, "_raw_id_token": idp.id_token(claims, key=other)}
        if case == "alg_none":
            import jwt
            return {**claims, "_raw_id_token": jwt.encode({"iss": ISSUER, "aud": CLIENT_ID, "exp": 9999999999,
                                                           "iat": 1, **claims}, None, algorithm="none")}
    r = sign_in(c, idp, {"sub": "alpha-admin"}, tamper=tamper)
    expected = {"nonce": "nonce_mismatch", "audience": "id_token_invalid", "issuer": "id_token_invalid",
                "expired": "id_token_invalid", "foreign_key": "id_token_invalid", "alg_none": "algorithm_not_allowed"}
    assert error_of(r) == expected[case]
    assert "mdms_session" not in c.cookies


def test_callback_without_flow_cookie_is_refused(auth_client, idp):
    c = fresh(auth_client)
    r = c.get("/api/auth/callback", params={"code": "x", "state": "y"}, follow_redirects=False)
    assert error_of(r) == "state_mismatch"
    r = c.get("/api/auth/callback", params={"error": "access_denied"}, follow_redirects=False)
    assert error_of(r) == "provider_error"


# -- several organizations -----------------------------------------------------------------------------

def test_user_in_two_organizations_chooses_and_switches(auth_client, idp, world):
    c = fresh(auth_client)
    uid = invite(c, world.a.tokens["admin"], "two.orgs@example.test")
    c = fresh(auth_client)
    assert invite(c, world.b.tokens["admin"], "Two.Orgs@example.test") == uid     # one person, one identity
    c = fresh(auth_client)
    r = sign_in(c, idp, {"sub": "subj-two", "email": "two.orgs@example.test", "email_verified": True},
                return_to="/clients")
    assert r.headers["location"] == "/choose-organization?return_to=%2Fclients"
    assert "mdms_session" not in c.cookies
    orgs = c.get("/api/auth/organizations").json()["organizations"]
    assert {o["id"] for o in orgs} == {str(world.a.org_id), str(world.b.org_id)}
    # cannot pick an organization they do not belong to
    r = c.post("/api/auth/session", json={"organization_id": str(uuid.uuid4())}, headers=csrf(c))
    assert r.status_code == 403 and r.json()["error"] == "no_active_membership"
    r = c.post("/api/auth/session", json={"organization_id": str(world.b.org_id)}, headers=csrf(c))
    assert r.status_code == 200
    assert c.get("/api/me").json()["organization"]["id"] == str(world.b.org_id)
    first_token = c.cookies["mdms_session"]
    # switching opens a new session and ends the previous one only
    r = c.post("/api/auth/session", json={"organization_id": str(world.a.org_id)}, headers=csrf(c))
    assert r.status_code == 200
    assert c.get("/api/me").json()["organization"]["id"] == str(world.a.org_id)
    with signed_in(fresh(auth_client), first_token):
        assert auth_client.get("/api/me").status_code == 401


def test_organizations_requires_a_pending_choice_or_session(auth_client):
    c = fresh(auth_client)
    assert c.get("/api/auth/organizations").status_code == 401
    c.cookies.set("mdms_pending", Signer("z" * 40).dumps("pending_org", {"user": str(uuid.uuid4())}, 60))
    assert c.get("/api/auth/organizations").status_code == 401      # forged with another key


# -- sign-out, CSRF, dev login -------------------------------------------------------------------------

def test_sign_out_ends_all_sessions(auth_client, idp, world):
    c = fresh(auth_client)
    invite(c, world.a.tokens["admin"], "signout@alpha.test")
    c = fresh(auth_client)
    sign_in(c, idp, {"sub": "subj-out", "email": "signout@alpha.test", "email_verified": True})
    token_one = c.cookies["mdms_session"]
    c = fresh(auth_client)
    sign_in(c, idp, {"sub": "subj-out"})
    r = c.post("/api/auth/logout", headers=csrf(c))
    assert r.status_code == 200 and r.json()["sessions_ended"] == 2
    assert c.get("/api/me").status_code == 401
    with signed_in(fresh(auth_client), token_one):
        assert auth_client.get("/api/me").status_code == 401


def test_state_changing_requests_need_the_csrf_header(auth_client, world):
    c = fresh(auth_client)
    with signed_in(c, world.a.tokens["admin"]):
        c.get("/api/auth/config")
        r = c.post("/api/users", json={"email": "x@alpha.test", "display_name": "x"})
        assert r.status_code == 403 and r.json()["error"] == "csrf_failed"
        r = c.post("/api/users", json={"email": "x@alpha.test", "display_name": "x"},
                   headers={"X-CSRF-Token": "not-the-cookie"})
        assert r.status_code == 403 and r.json()["error"] == "csrf_failed"
    r = fresh(auth_client).get("/api/health")
    csrf_cookie = [h for h in r.headers.get_list("set-cookie") if h.startswith("mdms_csrf=")][0]
    assert "HttpOnly" not in csrf_cookie and "samesite=strict" in csrf_cookie.lower()


def test_dev_login(auth_client, client, world):
    c = fresh(auth_client)
    r = c.post("/api/auth/dev-login", json={"identity_provider": PROVIDER, "subject": "alpha-author"}, headers=csrf(c))
    assert r.status_code == 200 and r.json()["organization_id"] == str(world.a.org_id)
    assert c.get("/api/me").json()["user"]["id"] == str(world.a.author_user)
    c = fresh(auth_client)
    r = c.post("/api/auth/dev-login", json={"identity_provider": PROVIDER, "subject": "nobody"}, headers=csrf(c))
    assert r.status_code == 403 and r.json()["error"] == "not_invited"
    # off unless the flag is set
    d = fresh(client)
    r = d.post("/api/auth/dev-login", json={"identity_provider": PROVIDER, "subject": "alpha-author"}, headers=csrf(d))
    assert r.status_code == 404


def test_login_without_oidc_configured(client):
    assert fresh(client).get("/api/auth/login", follow_redirects=False).status_code == 404


# -- users API -----------------------------------------------------------------------------------------

def test_users_and_roles(auth_client, world):
    c = fresh(auth_client)
    uid = invite(c, world.a.tokens["admin"], "roles.user@alpha.test")
    with signed_in(c, world.a.tokens["admin"]):
        users = {u["id"]: u for u in c.get("/api/users").json()["users"]}
        assert users[uid]["status"] == "invited" and users[uid]["roles"] == ["decoder_author"]
        assert str(world.a.admin_user) in users and str(world.b.admin_user) not in users
        roles = {r["code"]: r for r in c.get("/api/roles").json()["roles"]}
        assert "user.manage" in roles["admin"]["permissions"]
        r = c.put(f"/api/users/{uid}/roles", json={"roles": ["decoder_approver", "decoder_author"]}, headers=csrf(c))
        assert r.status_code == 200
        assert {u["id"]: u for u in c.get("/api/users").json()["users"]}[uid]["roles"] == ["decoder_approver", "decoder_author"]
        r = c.put(f"/api/users/{uid}/roles", json={"roles": ["no_such_role"]}, headers=csrf(c))
        assert r.status_code == 422 and r.json()["error"] == "unknown_role"
        # nobody can lock themselves out of user administration
        r = c.put(f"/api/users/{world.a.admin_user}/roles", json={"roles": ["decoder_author"]}, headers=csrf(c))
        assert r.status_code == 422 and r.json()["error"] == "cannot_remove_own_user_manage"
        # a user of another organization is not a member here
        r = c.put(f"/api/users/{world.b.admin_user}/roles", json={"roles": []}, headers=csrf(c))
        assert r.status_code == 404 and r.json()["error"] == "not_a_member"
        r = c.post("/api/users", json={"email": "roles.user@alpha.test", "display_name": "again"}, headers=csrf(c))
        assert r.status_code == 409 and r.json()["error"] == "already_member"


def test_only_user_managers_administer_users(auth_client, world):
    c = fresh(auth_client)
    with signed_in(c, world.a.tokens["author"]):
        r = c.post("/api/users", json={"email": "nope@alpha.test", "display_name": "n"}, headers=csrf(c))
        assert r.status_code == 403 and r.json()["error"] == "not_allowed"
        r = c.put(f"/api/users/{world.a.approver_user}/roles", json={"roles": ["admin"]}, headers=csrf(c))
        assert r.status_code == 403


def test_ending_a_membership_ends_its_sessions(auth_client, idp, world):
    c = fresh(auth_client)
    uid = invite(c, world.a.tokens["admin"], "leaver@alpha.test")
    c = fresh(auth_client)
    sign_in(c, idp, {"sub": "subj-leaver", "email": "leaver@alpha.test", "email_verified": True})
    leaver_token = c.cookies["mdms_session"]
    c = fresh(auth_client)
    with signed_in(c, world.a.tokens["admin"]):
        r = c.post(f"/api/users/{uid}/end-membership", json={"reason": "left the company"}, headers=csrf(c))
        assert r.status_code == 200
        r = c.post(f"/api/users/{world.a.admin_user}/end-membership", json={"reason": "x"}, headers=csrf(c))
        assert r.status_code == 422 and r.json()["error"] == "cannot_end_own_membership"
        assert uid not in {u["id"] for u in c.get("/api/users").json()["users"]}
    with signed_in(fresh(auth_client), leaver_token):
        assert auth_client.get("/api/me").status_code == 401
    r = sign_in(fresh(auth_client), idp, {"sub": "subj-leaver"})
    assert error_of(r) == "no_active_membership"


def test_runtime_role_cannot_grant_itself_roles(world):
    """Before 0016 a signed-in user could insert membership roles and role permissions directly."""
    from tests.db.conftest import as_app
    for sql in ("INSERT INTO tenancy.role_permission SELECT r.id, p.id FROM tenancy.role r, tenancy.permission p "
                "WHERE r.code = 'decoder_author' AND p.code = 'user.manage'",
                "UPDATE tenancy.membership SET status = 'active'",
                "DELETE FROM tenancy.membership_role"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with as_app(world, world.a.tokens["author"]) as c:
                c.execute(sql)
