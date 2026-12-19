"""The FastAPI application. Run: ``uvicorn mdms.api.app:create_app --factory``."""

from __future__ import annotations

import contextlib
import uuid

import psycopg
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from mdms.api.config import Settings
from mdms.api.db import Database
from mdms.api.deps import tenant_tx
from mdms.api.errors import database_error_handler

API_VERSION = "0.1.0"


def create_app(settings: Settings | None = None, db: Database | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    db = db or Database(settings.database_url, settings.pool_min, settings.pool_max, settings.allow_privileged_login)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        db.open()
        yield
        db.close()

    app = FastAPI(title="MDMS API", version=API_VERSION, lifespan=lifespan,
                  openapi_url="/api/openapi.json", docs_url="/api/docs", redoc_url=None)
    app.state.settings = settings
    app.state.db = db
    app.add_exception_handler(psycopg.Error, database_error_handler)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        response = await call_next(request)
        response.headers["X-Request-Id"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/health", tags=["system"])
    def health() -> dict:
        """Liveness and database reachability. No tenant data."""
        return {"status": "ok" if db.ping() else "degraded", "version": API_VERSION}

    @app.get("/api/me", tags=["auth"])
    def me(conn=Depends(tenant_tx)) -> dict:
        """The signed-in user, their organization and the permissions they hold there."""
        row = conn.execute(
            "SELECT u.id AS user_id, u.display_name, u.email, o.id AS organization_id, o.name AS organization_name, "
            "o.default_time_zone AS time_zone FROM tenancy.app_user u, tenancy.organization o "
            "WHERE u.id = tenancy.current_user_id() AND o.id = tenancy.current_org()").fetchone()
        perms = [r["code"] for r in conn.execute(
            "SELECT code FROM tenancy.permission WHERE tenancy.has_permission(code) ORDER BY code")]
        return {"user": {"id": str(row["user_id"]), "display_name": row["display_name"], "email": row["email"]},
                "organization": {"id": str(row["organization_id"]), "name": row["organization_name"],
                                 "time_zone": row["time_zone"]},
                "permissions": perms}

    return app
