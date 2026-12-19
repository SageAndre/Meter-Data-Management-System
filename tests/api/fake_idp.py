"""A stand-in OpenID Connect provider for tests, served through httpx.MockTransport."""

from __future__ import annotations

import json
import secrets
import time
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

ISSUER = "https://idp.example.test/tenant-1/v2.0"
CLIENT_ID = "mdms-test-client"
AUTHORITY = "https://idp.example.test"           # multi-tenant mode: Entra-style /organizations/v2.0


class FakeIdP:
    def __init__(self, issuer: str = ISSUER, client_id: str = CLIENT_ID, multi_tenant: bool = False):
        self.multi_tenant = multi_tenant
        self.issuer = f"{AUTHORITY}/{{tenantid}}/v2.0" if multi_tenant else issuer
        self.client_id = client_id
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = "k1"
        self.codes: dict[str, dict] = {}       # code -> claims to issue
        self.token_requests: list[dict] = []

    # -- what tests use ----------------------------------------------------------------------------
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def issue_code(self, claims: dict) -> str:
        code = secrets.token_urlsafe(16)
        self.codes[code] = claims
        return code

    def id_token(self, claims: dict, key=None, kid: str | None = None, alg: str = "RS256") -> str:
        now = int(time.time())
        iss = self.issuer.replace("{tenantid}", claims.get("tid", "missing")) if self.multi_tenant else self.issuer
        body = {"iss": iss, "aud": self.client_id, "iat": now, "exp": now + 300, **claims}
        return jwt.encode(body, key or self.key, algorithm=alg, headers={"kid": kid or self.kid})

    # -- the provider's endpoints ------------------------------------------------------------------
    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(200, json={
                "issuer": self.issuer,
                "authorization_endpoint": "https://idp.example.test/authorize",
                "token_endpoint": "https://idp.example.test/token",
                "jwks_uri": "https://idp.example.test/keys",
                "id_token_signing_alg_values_supported": ["RS256"]})
        if path == "/keys":
            jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
            return httpx.Response(200, json={"keys": [{**jwk, "kid": self.kid, "use": "sig", "alg": "RS256"}]})
        if path == "/token":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.token_requests.append(form)
            claims = self.codes.pop(form.get("code", ""), None)
            if claims is None:
                return httpx.Response(400, json={"error": "invalid_grant"})
            raw = claims.pop("_raw_id_token", None)
            return httpx.Response(200, json={"id_token": raw or self.id_token(claims), "token_type": "Bearer"})
        return httpx.Response(404)


def query(url: str) -> dict:
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
