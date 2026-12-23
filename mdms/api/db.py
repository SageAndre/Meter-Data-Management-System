"""Database access: one transaction per request, as a runtime role, inside the caller's verified session.

The API never filters tenants itself. It sets the role and the session token; row-level security,
constraints, triggers and definer functions decide what the caller may see and do.
"""

from __future__ import annotations

import contextlib
from typing import Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

RUNTIME_ROLES = ("mdms_app", "mdms_auth", "mdms_ingest", "mdms_readonly")


class Database:
    # Just-in-time compilation is off: every request here reads a few rows through views over monthly partitions,
    # and compiling such a plan takes seconds where running it takes milliseconds.
    def __init__(self, url: str, min_size: int = 1, max_size: int = 10, allow_privileged_login: bool = False):
        self.pool = ConnectionPool(url, min_size=min_size, max_size=max_size, open=False,
                                   kwargs={"row_factory": dict_row, "autocommit": False, "options": "-c jit=off"})
        self.allow_privileged_login = allow_privileged_login

    def open(self) -> None:
        self.pool.open(wait=True)
        self.check_login_role()

    def close(self) -> None:
        self.pool.close()

    def check_login_role(self) -> None:
        """Refuse to run as a role that would bypass row-level security."""
        with self.pool.connection() as c:
            r = c.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user").fetchone()
            c.rollback()
        if (r["rolsuper"] or r["rolbypassrls"]) and not self.allow_privileged_login:
            raise RuntimeError("the API login role must not be superuser or BYPASSRLS")

    @contextlib.contextmanager
    def transaction(self, role: str = "mdms_app", token: str | None = None) -> Iterator[psycopg.Connection]:
        if role not in RUNTIME_ROLES:
            raise ValueError(f"not a runtime role: {role}")
        with self.pool.connection() as c:
            with c.transaction():
                c.execute(f"SET LOCAL ROLE {role}")
                if token:
                    c.execute("SELECT set_config('app.session_token', %s, true)", (token,))
                yield c

    def ping(self) -> bool:
        with self.pool.connection() as c:
            ok = c.execute("SELECT 1 AS ok").fetchone()["ok"] == 1
            c.rollback()
            return ok
