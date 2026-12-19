"""Settings from the environment. Nothing secret has a default."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    database_url: str
    pool_min: int = 1
    pool_max: int = 10
    session_cookie: str = "mdms_session"
    # The API must connect as a login role that is a member of mdms_app / mdms_auth / mdms_ingest and
    # neither superuser nor BYPASSRLS. Only tests of this guard may relax it.
    allow_privileged_login: bool = False
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> "Settings":
        url = os.environ.get("MDMS_DATABASE_URL")
        if not url:
            raise RuntimeError("MDMS_DATABASE_URL is not set")
        return cls(
            database_url=url,
            pool_min=int(os.environ.get("MDMS_DB_POOL_MIN", "1")),
            pool_max=int(os.environ.get("MDMS_DB_POOL_MAX", "10")),
        )
