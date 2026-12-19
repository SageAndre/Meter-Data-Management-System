"""Short-lived signed values for cookies (sign-in state, pending organization choice).

HMAC-SHA256 over a JSON payload with an expiry and a purpose. These cookies carry no authority on
their own: the session token is the only credential, and it lives in the database.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Signer:
    def __init__(self, key: str):
        if not key or len(key) < 32:
            raise RuntimeError("MDMS_SECRET_KEY must be set to at least 32 characters")
        self._key = key.encode()

    def _mac(self, purpose: str, body: str) -> str:
        return _b64(hmac.new(self._key, f"{purpose}.{body}".encode(), hashlib.sha256).digest())

    def dumps(self, purpose: str, payload: dict, max_age: int) -> str:
        body = _b64(json.dumps({**payload, "exp": int(time.time()) + max_age}, separators=(",", ":")).encode())
        return f"{body}.{self._mac(purpose, body)}"

    def loads(self, purpose: str, value: str | None) -> dict | None:
        """The payload, or None when the value is missing, forged, for another purpose or expired."""
        if not value or value.count(".") != 1:
            return None
        body, mac = value.split(".")
        if not hmac.compare_digest(mac, self._mac(purpose, body)):
            return None
        try:
            payload = json.loads(_unb64(body))
        except (ValueError, json.JSONDecodeError):
            return None
        if not isinstance(payload, dict) or payload.get("exp", 0) < time.time():
            return None
        return payload
