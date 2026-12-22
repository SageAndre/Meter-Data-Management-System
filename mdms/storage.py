"""Private object storage for documents such as utility bills and their photos (D-53).

PostgreSQL keeps metadata, references and hashes; the bytes live here. Two stores:

- ``LocalStore``: a directory, for local development and tests.
- ``S3Store``: any S3-compatible service (AWS S3, MinIO, ...), spoken to directly with AWS Signature
  Version 4 query signing over httpx, so no vendor SDK is needed. Uploads use a short-lived presigned PUT;
  downloads are served by a presigned GET that lives for a minute, issued only after the API has checked
  that the caller may read the document.

Credentials come only from the environment (``AWS_ACCESS_KEY_ID``, ``AWS_SECRET_ACCESS_KEY`` and, if used,
``AWS_SESSION_TOKEN``); they are never stored in the database or shown on screen.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import os
import pathlib
import re
import urllib.parse
from typing import Protocol

import httpx

_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9/_.-]{0,511}$")


def _check_key(key: str) -> str:
    if not _KEY.match(key) or ".." in key or "//" in key:
        raise ValueError("invalid storage key")
    return key


class ObjectStore(Protocol):
    def put(self, key: str, data: bytes, media_type: str) -> None: ...
    def get(self, key: str) -> bytes: ...
    def download_url(self, key: str, media_type: str, filename: str, expires: int = 60) -> str | None:
        """A short-lived URL the browser can fetch directly, or None when the API must stream the bytes."""
        ...


class LocalStore:
    def __init__(self, root: str | os.PathLike):
        self.root = pathlib.Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> pathlib.Path:
        p = (self.root / _check_key(key)).resolve()
        if self.root not in p.parents:
            raise ValueError("invalid storage key")
        return p

    def put(self, key: str, data: bytes, media_type: str) -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():                              # content-addressed: the same key holds the same bytes
            return
        tmp = p.with_suffix(p.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(p)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def download_url(self, key: str, media_type: str, filename: str, expires: int = 60) -> str | None:
        return None


def _quote(s: str, safe: str = "-_.~") -> str:
    return urllib.parse.quote(s, safe=safe)


class S3Store:
    """S3-compatible storage with SigV4 presigned requests (path-style addressing by default)."""

    def __init__(self, endpoint: str, bucket: str, region: str, access_key: str, secret_key: str,
                 session_token: str | None = None, prefix: str = "", http: httpx.Client | None = None):
        self.endpoint = endpoint.rstrip("/")
        self.bucket = bucket
        self.region = region
        self.access_key = access_key
        self.secret_key = secret_key
        self.session_token = session_token
        self.prefix = prefix.strip("/")
        self.http = http or httpx.Client(timeout=30)

    def _object_path(self, key: str) -> str:
        full = f"{self.prefix}/{_check_key(key)}" if self.prefix else _check_key(key)
        return f"/{self.bucket}/{_quote(full, safe='-_.~/')}"

    def presign(self, method: str, key: str, expires: int, extra: dict[str, str] | None = None,
                now: dt.datetime | None = None) -> str:
        return presign_url(method, self.endpoint, self._object_path(key), self.region, self.access_key, self.secret_key,
                           expires, extra=extra, session_token=self.session_token, now=now)

    def put(self, key: str, data: bytes, media_type: str) -> None:
        r = self.http.put(self.presign("PUT", key, 300), content=data, headers={"Content-Type": media_type})
        if r.status_code >= 300:
            raise RuntimeError(f"storage_put_failed: {r.status_code}")

    def get(self, key: str) -> bytes:
        r = self.http.get(self.presign("GET", key, 60))
        if r.status_code >= 300:
            raise RuntimeError(f"storage_get_failed: {r.status_code}")
        return r.content

    def download_url(self, key: str, media_type: str, filename: str, expires: int = 60) -> str | None:
        return self.presign("GET", key, expires, extra={
            "response-content-type": media_type,
            "response-content-disposition": f'inline; filename="{filename}"'})


def presign_url(method: str, endpoint: str, path: str, region: str, access_key: str, secret_key: str, expires: int,
                extra: dict[str, str] | None = None, session_token: str | None = None,
                now: dt.datetime | None = None, service: str = "s3") -> str:
    """AWS Signature Version 4, query-string form, with an unsigned payload and only the host header signed."""
    if not 1 <= expires <= 604800:
        raise ValueError("expires must be between 1 second and 7 days")
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    amz_date, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    host = urllib.parse.urlsplit(endpoint).netloc
    scope = f"{day}/{region}/{service}/aws4_request"
    query = {"X-Amz-Algorithm": "AWS4-HMAC-SHA256", "X-Amz-Credential": f"{access_key}/{scope}",
             "X-Amz-Date": amz_date, "X-Amz-Expires": str(expires), "X-Amz-SignedHeaders": "host", **(extra or {})}
    if session_token:
        query["X-Amz-Security-Token"] = session_token
    canonical_query = "&".join(f"{_quote(k)}={_quote(v)}" for k, v in sorted(query.items()))
    canonical = "\n".join([method, path, canonical_query, f"host:{host}\n", "host", "UNSIGNED-PAYLOAD"])
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    k = ("AWS4" + secret_key).encode()
    for part in (day, region, service, "aws4_request"):
        k = hmac.new(k, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    return f"{endpoint.rstrip('/')}{path}?{canonical_query}&X-Amz-Signature={signature}"


def store_from_config(value: str | None) -> ObjectStore | None:
    """``file:///absolute/dir`` or ``s3://bucket/prefix`` (with MDMS_S3_ENDPOINT and MDMS_S3_REGION)."""
    if not value:
        return None
    u = urllib.parse.urlsplit(value)
    if u.scheme == "file":
        return LocalStore(urllib.parse.unquote(u.path))
    if u.scheme == "s3":
        endpoint = os.environ.get("MDMS_S3_ENDPOINT", "https://s3.amazonaws.com")
        access, secret = os.environ.get("AWS_ACCESS_KEY_ID"), os.environ.get("AWS_SECRET_ACCESS_KEY")
        if not access or not secret:
            raise RuntimeError("S3 storage is configured but AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY are not set")
        return S3Store(endpoint, u.netloc, os.environ.get("MDMS_S3_REGION", "us-east-1"), access, secret,
                       os.environ.get("AWS_SESSION_TOKEN") or None, prefix=u.path)
    raise RuntimeError("MDMS_STORAGE must be file:///dir or s3://bucket/prefix")
