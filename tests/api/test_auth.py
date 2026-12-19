"""A2: OIDC sign-in, invitation binding, organization choice, sign-out, CSRF, dev login, users API."""

from __future__ import annotations

import time
import uuid

import httpx
import psycopg
import psycopg.rows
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
    assert auth_client.get("/api/auth/config").json() == {"oidc": True, "provider": PROVIDER, "multi_tenant": False, "dev_login": True}
    assert client.get("/api/auth/config").json() == {"oidc": False, "provider": None, "multi_tenant": False, "dev_login": False}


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


# -- Microsoft Entra, one app for every customer, each organization trusting its own tenant -------------

TENANT_A = "11111111-aaaa-4aaa-8aaa-111111111111"
TENANT_B = "22222222-bbbb-4bbb-8bbb-222222222222"
TENANT_X = "99999999-9999-4999-8999-999999999999"     # a tenant nobody connected


@pytest.fixture(scope="module")
def entra_idp():
    return FakeIdP(multi_tenant=True)


@pytest.fixture(scope="module")
def entra_client(api_dsn, entra_idp, world):
    with psycopg.connect(world.dsn, autocommit=True) as c:
        c.execute("INSERT INTO tenancy.role_permission SELECT r.id, p.id FROM tenancy.role r, tenancy.permission p "
                  "WHERE r.code = 'admin' AND p.code = 'organization.manage' ON CONFLICT DO NOTHING")
    from .fake_idp import AUTHORITY
    settings = Settings(database_url=api_dsn, pool_min=1, pool_max=4, secret_key=SECRET, cookie_secure=False,
                        oidc=OidcSettings.entra(CLIENT_ID, "http://testserver/api/auth/callback", "s3cret",
                                                authority=AUTHORITY))
    app = create_app(settings, oidc_http=httpx.Client(transport=entra_idp.transport()))
    with TestClient(app) as c:
        yield c


def connect_tenant(c: TestClient, admin_token: str, tenant: str) -> str:
    with signed_in(fresh(c), admin_token):
        r = c.post("/api/organization/identity-providers",
                   json={"protocol": "entra", "tenant_id": tenant, "display_name": "Microsoft 365"}, headers=csrf(c))
        assert r.status_code == 201, r.text
        return r.json()["id"]


def test_entra_settings_are_multi_tenant():
    s = OidcSettings.entra("cid", "https://mdms.example/api/auth/callback")
    assert s.issuer == "https://login.microsoftonline.com/organizations/v2.0"
    assert (s.subject_claim, s.email_claim, s.tenant_claim, s.trust_email_claim) == ("oid", "preferred_username", "tid", True)


def test_each_organization_signs_in_through_its_own_tenant(entra_client, entra_idp, world):
    c = entra_client
    assert c.get("/api/auth/config").json()["multi_tenant"] is True
    connect_tenant(c, world.a.tokens["admin"], TENANT_A.upper())          # stored lower-case
    connect_tenant(c, world.b.tokens["admin"], TENANT_B)
    with signed_in(fresh(c), world.a.tokens["admin"]):
        providers = c.get("/api/organization/identity-providers").json()["identity_providers"]
        assert {p["provider_key"] for p in providers} == {"test", f"entra:{TENANT_A}"}
        assert [p["issuer"] for p in providers if p["protocol"] == "entra"] == [
            f"https://login.microsoftonline.com/{TENANT_A}/v2.0"]
        # two providers now, so an invitation must say which one
        r = c.post("/api/users", json={"email": "amy@alpha.example", "display_name": "Amy"}, headers=csrf(c))
        assert r.status_code == 422 and r.json()["error"] == "identity_provider_required"
        r = c.post("/api/users", json={"email": "amy@alpha.example", "display_name": "Amy", "roles": ["decoder_author"],
                                       "identity_provider": f"entra:{TENANT_A}"}, headers=csrf(c))
        assert r.status_code == 201
        # alpha cannot invite people from beta's tenant
        r = c.post("/api/users", json={"email": "bob@beta.example", "display_name": "Bob",
                                       "identity_provider": f"entra:{TENANT_B}"}, headers=csrf(c))
        assert r.status_code == 422 and r.json()["error"] == "provider_not_registered"
    # Amy signs in with her work account in tenant A
    r = sign_in(fresh(c), entra_idp, {"tid": TENANT_A, "oid": "oid-amy", "sub": "pairwise-amy",
                                      "preferred_username": "amy@alpha.example"})
    assert r.status_code == 303 and r.headers["location"] == "/meters", r.headers["location"]
    me = c.get("/api/me").json()
    assert me["organization"]["id"] == str(world.a.org_id) and me["user"]["email"] == "amy@alpha.example"
    with psycopg.connect(world.dsn) as db:
        assert db.execute("SELECT identity_provider, identity_provider_subject FROM tenancy.app_user "
                          "WHERE email = 'amy@alpha.example'").fetchone() == (f"entra:{TENANT_A}", "oid-amy")


def test_same_username_from_another_tenant_is_not_the_same_person(entra_client, entra_idp, world):
    # tenant B is connected to beta, but no 'amy' was invited there under tenant B
    r = sign_in(fresh(entra_client), entra_idp, {"tid": TENANT_B, "oid": "oid-amy", "sub": "x",
                                                 "preferred_username": "amy@alpha.example"})
    assert error_of(r) == "not_invited"


def test_unconnected_tenant_is_refused(entra_client, entra_idp):
    r = sign_in(fresh(entra_client), entra_idp, {"tid": TENANT_X, "oid": "o", "sub": "s",
                                                 "preferred_username": "someone@else.example"})
    assert error_of(r) == "provider_not_registered"


def test_token_issuer_must_match_its_own_tenant(entra_client, entra_idp):
    def other_issuer(claims, q):
        return {**claims, "iss": f"https://idp.example.test/{TENANT_X}/v2.0"}
    r = sign_in(fresh(entra_client), entra_idp, {"tid": TENANT_A, "oid": "oid-amy", "sub": "s"}, tamper=other_issuer)
    assert error_of(r) == "id_token_invalid"
    r = sign_in(fresh(entra_client), entra_idp, {"oid": "oid-amy", "sub": "s"})        # no tenant claim
    assert error_of(r) == "no_tenant"


def test_disabling_a_tenant_ends_its_sessions(entra_client, entra_idp, world):
    c = entra_client
    tenant = "33333333-cccc-4ccc-8ccc-333333333333"
    pid = connect_tenant(c, world.b.tokens["admin"], tenant)
    with signed_in(fresh(c), world.b.tokens["admin"]):
        r = c.post("/api/users", json={"email": "cara@beta.example", "display_name": "Cara",
                                       "identity_provider": f"entra:{tenant}"}, headers=csrf(c))
        assert r.status_code == 201
    sign_in(fresh(c), entra_idp, {"tid": tenant, "oid": "oid-cara", "sub": "s", "preferred_username": "cara@beta.example"})
    cara = c.cookies["mdms_session"]
    with signed_in(fresh(c), cara):
        assert c.get("/api/me").status_code == 200
    with signed_in(fresh(c), world.b.tokens["author"]):           # lacks organization.manage
        r = c.post(f"/api/organization/identity-providers/{pid}/disable", json={"reason": "x"}, headers=csrf(c))
        assert r.status_code == 403
    with signed_in(fresh(c), world.a.tokens["admin"]):            # another organization's provider
        r = c.post(f"/api/organization/identity-providers/{pid}/disable", json={"reason": "x"}, headers=csrf(c))
        assert r.status_code == 404
    with signed_in(fresh(c), world.b.tokens["admin"]):
        r = c.post(f"/api/organization/identity-providers/{pid}/disable", json={"reason": "contract ended"}, headers=csrf(c))
        assert r.status_code == 200
    with signed_in(fresh(c), cara):
        assert c.get("/api/me").status_code == 401
    r = sign_in(fresh(c), entra_idp, {"tid": tenant, "oid": "oid-cara", "sub": "s"})
    assert error_of(r) == "provider_not_registered"


def test_bad_tenant_ids_and_own_provider(entra_client, world):
    c = entra_client
    with signed_in(fresh(c), world.a.tokens["admin"]):
        r = c.post("/api/organization/identity-providers",
                   json={"protocol": "entra", "tenant_id": "contoso.onmicrosoft.com", "display_name": "x"}, headers=csrf(c))
        assert r.status_code == 422 and r.json()["error"] == "invalid_tenant_id"
        own = [p for p in c.get("/api/organization/identity-providers").json()["identity_providers"]
               if p["provider_key"] == "test"][0]
        r = c.post(f"/api/organization/identity-providers/{own['id']}/disable", json={"reason": "x"}, headers=csrf(c))
        assert r.status_code == 422 and r.json()["error"] == "cannot_disable_own_provider"


def test_organization_admits_only_identities_from_providers_it_trusts(world):
    """Even with an active membership, a session cannot open for an identity the organization does not trust."""
    from tests.db.conftest import open_session as db_open_session
    with psycopg.connect(world.dsn, autocommit=True, row_factory=psycopg.rows.dict_row) as c:
        u = c.execute("INSERT INTO tenancy.app_user (identity_provider, identity_provider_subject, email, display_name, status) "
                      "VALUES ('untrusted','u1','u1@x.test','u1','active') RETURNING id").fetchone()["id"]
        c.execute("INSERT INTO tenancy.membership (organization_id, user_id, status, valid_during) "
                  "VALUES (%s,%s,'active',tstzrange(now(), NULL))", (world.a.org_id, u))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db_open_session(c, u, world.a.org_id)
