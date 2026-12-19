"""OpenID Connect Authorization Code flow with PKCE, for one configured provider.

Nothing provider-specific is coded here: discovery, keys and claims come from the provider's metadata
and the settings. The HTTP client is injectable so tests can stand in for the provider.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import threading
import time
from urllib.parse import urlencode

import httpx
import re

import jwt

from mdms.api.config import OidcSettings

_TENANT = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


class OidcError(Exception):
    """Sign-in failed at the provider or the ID token did not verify. The message is a short code."""


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


class OidcClient:
    def __init__(self, settings: OidcSettings, http: httpx.Client | None = None, cache_seconds: int = 3600):
        self.s = settings
        self.http = http or httpx.Client(timeout=10.0)
        self.cache_seconds = cache_seconds
        self._lock = threading.Lock()
        self._metadata: dict | None = None
        self._metadata_at = 0.0
        self._keys: jwt.PyJWKSet | None = None
        self._keys_at = 0.0

    # -- provider metadata ---------------------------------------------------------------------------
    def metadata(self) -> dict:
        with self._lock:
            if self._metadata is None or time.time() - self._metadata_at > self.cache_seconds:
                url = self.s.issuer.rstrip("/") + "/.well-known/openid-configuration"
                r = self.http.get(url)
                if r.status_code != 200:
                    raise OidcError("discovery_failed")
                meta = r.json()
                expected = self._issuer_template() if self.s.tenant_claim else self.s.issuer
                if meta.get("issuer") != expected:
                    raise OidcError("issuer_mismatch")
                self._metadata, self._metadata_at = meta, time.time()
            return self._metadata

    def _jwks(self, refresh: bool = False) -> jwt.PyJWKSet:
        meta = self.metadata()
        with self._lock:
            if refresh or self._keys is None or time.time() - self._keys_at > self.cache_seconds:
                r = self.http.get(meta["jwks_uri"])
                if r.status_code != 200:
                    raise OidcError("jwks_failed")
                self._keys, self._keys_at = jwt.PyJWKSet.from_dict(r.json()), time.time()
            return self._keys

    def _key_for(self, kid: str | None):
        for refresh in (False, True):            # one refresh covers key rotation
            keys = self._jwks(refresh)
            for k in keys.keys:
                if kid is None or k.key_id == kid:
                    return k
        raise OidcError("unknown_signing_key")

    def _issuer_template(self) -> str:
        """Multi-tenant discovery publishes an issuer with a {tenantid} placeholder (Entra's convention)."""
        base = self.s.issuer.rstrip("/")
        head, _, tail = base.rpartition("/organizations")
        return f"{head}/{{tenantid}}{tail}" if head else base

    def expected_issuer(self, claims: dict) -> str:
        if not self.s.tenant_claim:
            return self.s.issuer
        tenant = claims.get(self.s.tenant_claim)
        if not isinstance(tenant, str) or not _TENANT.match(tenant):
            raise OidcError("no_tenant")
        return self.metadata()["issuer"].replace("{tenantid}", tenant)

    def provider_key(self, claims: dict) -> str:
        if not self.s.tenant_claim:
            return self.s.provider
        return f"{self.s.provider}:{claims[self.s.tenant_claim].lower()}"

    # -- the flow ------------------------------------------------------------------------------------
    def authorization_url(self, state: str, nonce: str, code_challenge: str) -> str:
        meta = self.metadata()
        q = {"response_type": "code", "client_id": self.s.client_id, "redirect_uri": self.s.redirect_uri,
             "scope": self.s.scopes, "state": state, "nonce": nonce,
             "code_challenge": code_challenge, "code_challenge_method": "S256"}
        return meta["authorization_endpoint"] + "?" + urlencode(q)

    def exchange(self, code: str, code_verifier: str) -> str:
        """Exchange the authorization code for tokens; returns the raw ID token."""
        meta = self.metadata()
        data = {"grant_type": "authorization_code", "code": code, "redirect_uri": self.s.redirect_uri,
                "client_id": self.s.client_id, "code_verifier": code_verifier}
        auth = (self.s.client_id, self.s.client_secret) if self.s.client_secret else None
        r = self.http.post(meta["token_endpoint"], data=data, auth=auth,
                           headers={"Accept": "application/json"})
        if r.status_code != 200:
            raise OidcError("token_exchange_failed")
        id_token = r.json().get("id_token")
        if not id_token:
            raise OidcError("no_id_token")
        return id_token

    def verify(self, id_token: str, nonce: str) -> dict:
        """Verify signature, issuer, audience, expiry and nonce. Returns the claims."""
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.PyJWTError as e:
            raise OidcError("malformed_id_token") from e
        alg = header.get("alg")
        if alg not in self.s.allowed_algorithms:
            raise OidcError("algorithm_not_allowed")
        key = self._key_for(header.get("kid"))
        try:
            claims = jwt.decode(id_token, key.key, algorithms=[alg], audience=self.s.client_id, leeway=60,
                                options={"require": ["iss", "aud", "exp", "iat", "sub"], "verify_iss": False})
        except jwt.PyJWTError as e:
            raise OidcError("id_token_invalid") from e
        # Issuer checked here, after the signature: exact, or the template filled with the token's tenant.
        if claims.get("iss") != self.expected_issuer(claims):
            raise OidcError("id_token_invalid")
        if not nonce or not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
            raise OidcError("nonce_mismatch")
        aud = claims["aud"]
        if isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != self.s.client_id:
            raise OidcError("azp_mismatch")
        return claims

    def identity(self, claims: dict) -> tuple[str, str | None]:
        """(subject, email the provider vouches for, or None). Only a vouched email can bind an invite."""
        subject = claims.get(self.s.subject_claim)
        if not isinstance(subject, str) or not subject:
            raise OidcError("no_subject")
        email = claims.get(self.s.email_claim)
        vouched = self.s.trust_email_claim or claims.get("email_verified") is True
        return subject, (email if isinstance(email, str) and email and vouched else None)
