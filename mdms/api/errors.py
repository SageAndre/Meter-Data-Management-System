"""Map database refusals to HTTP responses, keeping the database's own error code.

Guards raise messages of the form ``code: explanation`` (for example ``verifier_is_author: ...``).
The code is passed to the client so a screen can explain the refusal in plain words.
"""

from __future__ import annotations

import re

import psycopg
from fastapi import Request
from fastapi.responses import JSONResponse

_CODE = re.compile(r"^([a-z][a-z0-9_]{2,63})(?::|$)")


def db_error_code(exc: psycopg.Error) -> str | None:
    text = (getattr(exc.diag, "message_primary", None) if getattr(exc, "diag", None) else None) or str(exc)
    m = _CODE.match(text.strip())
    return m.group(1) if m else None


def classify(exc: psycopg.Error) -> tuple[int, str]:
    code = db_error_code(exc)
    e = psycopg.errors
    if isinstance(exc, e.NoDataFound):
        return 404, code or "not_found"
    if isinstance(exc, e.InsufficientPrivilege):
        return 403, code or "permission_denied"
    if isinstance(exc, (e.CheckViolation, e.NotNullViolation, e.InvalidTextRepresentation, e.DataException)):
        return 422, code or exc.__class__.__name__.lower()
    if isinstance(exc, (psycopg.IntegrityError, e.RaiseException)):   # class 23: unique, FK, exclusion
        return 409, code or exc.__class__.__name__.lower()
    if isinstance(exc, e.ProgramLimitExceeded):
        return 422, code or "limit_exceeded"
    return 500, "database_error"


async def database_error_handler(request: Request, exc: psycopg.Error) -> JSONResponse:
    status, code = classify(exc)
    body = {"error": code}
    if status != 500:                      # the database's explanation is safe to show; internals are not
        primary = getattr(exc.diag, "message_primary", None) if getattr(exc, "diag", None) else None
        body["message"] = primary or str(exc).splitlines()[0]
    return JSONResponse(status_code=status, content=body)
