"""Request dependencies: the caller's verified session as a database transaction."""

from __future__ import annotations

from typing import Iterator

import psycopg
from fastapi import Depends, HTTPException, Request


def database(request: Request):
    return request.app.state.db


def session_token(request: Request) -> str | None:
    return request.cookies.get(request.app.state.settings.session_cookie)


def tenant_tx(request: Request, db=Depends(database), token: str | None = Depends(session_token)) -> Iterator[psycopg.Connection]:
    """A transaction as mdms_app inside the caller's verified session; 401 without one."""
    if not token:
        raise HTTPException(status_code=401, detail="not_signed_in")
    with db.transaction("mdms_app", token) as conn:
        if conn.execute("SELECT tenancy.current_org() AS o").fetchone()["o"] is None:
            raise HTTPException(status_code=401, detail="session_invalid")
        yield conn
