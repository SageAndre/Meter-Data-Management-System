"""The FastAPI application. Run: ``uvicorn mdms.api.app:create_app --factory``."""

from __future__ import annotations

import contextlib
import threading
import uuid

import httpx
import psycopg
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.responses import JSONResponse

from mdms.api import auth, clients, communication, consumption, decoders, exceptions, fieldwork, gateways, geo, home, imports, layouts, messages, meter_portal, meter_profile, registry, search, site_list, stock, uploads, users, utility
from mdms.api.config import Settings
from mdms.api.db import Database
from mdms.api.deps import tenant_tx
from mdms.api.errors import database_error_handler
from mdms.api.oidc import OidcClient
from mdms.api.signing import Signer
from mdms.storage import ObjectStore, store_from_config

API_VERSION = "0.1.0"


def create_app(settings: Settings | None = None, db: Database | None = None,
               oidc_http: httpx.Client | None = None, store: ObjectStore | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    db = db or Database(settings.database_url, settings.pool_min, settings.pool_max, settings.allow_privileged_login)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        db.open()
        app.state.upload_queue = uploads.Queue()
        yield
        app.state.upload_queue.close()
        db.close()

    app = FastAPI(title="MDMS API", version=API_VERSION, lifespan=lifespan,
                  openapi_url="/api/openapi.json", docs_url="/api/docs", redoc_url=None)
    app.state.settings = settings
    app.state.db = db
    app.state.signer = Signer(settings.secret_key) if settings.secret_key else None
    if settings.oidc and app.state.signer is None:
        raise RuntimeError("OIDC sign-in needs MDMS_SECRET_KEY")
    app.state.oidc = OidcClient(settings.oidc, oidc_http) if settings.oidc else None
    app.state.store = store if store is not None else store_from_config(settings.storage)
    app.state.import_jobs, app.state.import_jobs_lock = {}, threading.Lock()   # background history imports
    app.add_exception_handler(psycopg.Error, database_error_handler)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        # One error shape for the whole API: {"error": code}, with details beside it when there are
        # some (for example the validation issues of a decoder document).
        if isinstance(exc.detail, dict) and isinstance(exc.detail.get("error"), str):
            return JSONResponse(status_code=exc.status_code, content=exc.detail, headers=exc.headers)
        code = exc.detail if isinstance(exc.detail, str) else "http_error"
        return JSONResponse(status_code=exc.status_code, content={"error": code}, headers=exc.headers)

    app.middleware("http")(auth.csrf_middleware)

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
                "permissions": perms, "default_perspective": home.default_perspective(conn)}

    app.include_router(auth.router)
    app.include_router(users.router)
    app.include_router(registry.router)
    app.include_router(consumption.router)
    app.include_router(fieldwork.router)
    app.include_router(stock.router)
    app.include_router(messages.router)
    app.include_router(search.router)
    app.include_router(clients.router)
    app.include_router(site_list.router)
    app.include_router(meter_profile.router)
    app.include_router(meter_portal.router)
    app.include_router(communication.router)
    app.include_router(exceptions.router)
    app.include_router(gateways.router)
    app.include_router(home.router)
    app.include_router(decoders.router)
    app.include_router(layouts.router)
    app.include_router(geo.router)
    app.include_router(utility.router)
    app.include_router(imports.router)
    app.include_router(uploads.router)
    return app
