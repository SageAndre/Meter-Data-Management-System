"""A1: app skeleton, verified session per request, error mapping, login-role guard, OpenAPI."""

import psycopg
import pytest
from fastapi.testclient import TestClient

from mdms.api.app import create_app
from mdms.api.config import Settings
from mdms.api.errors import classify

from .conftest import signed_in


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"


def test_me_requires_a_verified_session(client, world):
    assert client.get("/api/me").status_code == 401
    with signed_in(client, "0" * 64):
        assert client.get("/api/me").json()["detail"] == "session_invalid"


def test_me_reports_user_organization_and_permissions(client, world):
    with signed_in(client, world.a.tokens["admin"]):
        r = client.get("/api/me")
    assert r.status_code == 200
    body = r.json()
    assert body["organization"]["id"] == str(world.a.org_id)
    assert body["user"]["id"] == str(world.a.admin_user)
    assert "meter.register" in body["permissions"] and "decoder.approve" not in body["permissions"]
    # Another tenant's token gives that tenant, never a mix.
    with signed_in(client, world.b.tokens["admin"]):
        other = client.get("/api/me").json()
    assert other["organization"]["id"] == str(world.b.org_id)


def test_privileged_login_role_is_refused(world):
    from tests.db.conftest import ADMIN_DSN
    superuser_dsn = ADMIN_DSN.rsplit("/", 1)[0] + "/" + world.dsn.rsplit("/", 1)[1]
    with pytest.raises(RuntimeError, match="superuser or BYPASSRLS"):
        with TestClient(create_app(Settings(database_url=superuser_dsn, pool_max=1))):
            pass


def test_database_refusals_keep_their_code():
    assert classify(psycopg.errors.InsufficientPrivilege("permission_denied: utility_figure.verify required")) == (403, "permission_denied")
    assert classify(psycopg.errors.IntegrityConstraintViolation("verifier_is_author: someone else")) == (409, "verifier_is_author")
    assert classify(psycopg.errors.ExclusionViolation("conflicting key value")) == (409, "exclusionviolation")
    assert classify(psycopg.errors.CheckViolation("unknown_time_zone: Mars/Olympus")) == (422, "unknown_time_zone")
    assert classify(psycopg.errors.RaiseException("installation_not_current")) == (409, "installation_not_current")


def test_database_refusal_reaches_the_client_as_json(client, world):
    app = client.app

    @app.get("/api/_test/refusal")
    def refusal():
        with app.state.db.transaction("mdms_app", world.a.tokens["author"]) as c:
            c.execute("SELECT tenancy.set_time_zone('Africa/Gaborone')")   # author lacks organization.manage

    r = client.get("/api/_test/refusal")
    assert r.status_code == 403 and r.json()["error"] == "permission_denied"


def test_openapi_is_published(client):
    spec = client.get("/api/openapi.json").json()
    assert spec["info"]["title"] == "MDMS API" and "/api/me" in spec["paths"]
