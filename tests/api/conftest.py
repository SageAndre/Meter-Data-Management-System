"""API test fixtures: the database world from tests/db, and an app connected as a non-privileged login role."""

from __future__ import annotations

import contextlib

import psycopg
import pytest
from fastapi.testclient import TestClient

from mdms.api.app import create_app
from mdms.api.config import Settings
from tests.db.conftest import ADMIN_DSN, World, as_app, decoder, open_session, world  # noqa: F401

API_ROLE = "mdms_api_test"
API_PASSWORD = "api-test-only"


def _dsn_as(dsn: str, user: str, password: str) -> str:
    rest = dsn.split("://", 1)[1].split("@", 1)[1]
    return f"postgresql://{user}:{password}@{rest}"


@pytest.fixture(scope="session")
def api_dsn(world) -> str:  # noqa: F811
    with psycopg.connect(ADMIN_DSN, autocommit=True) as c:
        c.execute(f"""DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{API_ROLE}') THEN
              CREATE ROLE {API_ROLE} LOGIN PASSWORD '{API_PASSWORD}' NOSUPERUSER NOBYPASSRLS;
            END IF; END $$""")
        c.execute(f"GRANT mdms_app, mdms_auth, mdms_ingest, mdms_readonly TO {API_ROLE}")
    db = world.dsn.rsplit("/", 1)[1]
    with psycopg.connect(world.dsn, autocommit=True) as c:
        c.execute(f'GRANT CONNECT ON DATABASE "{db}" TO {API_ROLE}')
    return _dsn_as(world.dsn, API_ROLE, API_PASSWORD)


@pytest.fixture(scope="session")
def client(api_dsn):
    app = create_app(Settings(database_url=api_dsn, pool_min=1, pool_max=4, cookie_secure=False))
    with TestClient(app) as c:
        yield c


@contextlib.contextmanager
def signed_in(client: TestClient, token: str):
    """The client carries this session cookie for the duration of the block."""
    client.cookies.set(client.app.state.settings.session_cookie, token)
    try:
        yield client
    finally:
        client.cookies.clear()
