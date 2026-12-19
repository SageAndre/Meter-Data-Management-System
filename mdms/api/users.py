"""Users, roles and memberships in the signed-in organization (A2).

Thin over the database: invite_user, set_member_roles and end_membership check user.manage, refuse
self-lockout and write the audit log. Row-level security limits every list to the current organization.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from mdms.api.deps import tenant_tx

router = APIRouter(prefix="/api", tags=["users"])


@router.get("/users")
def list_users(conn=Depends(tenant_tx)) -> dict:
    """Current members (invited or active) with their roles."""
    rows = conn.execute("""
        SELECT u.id, u.display_name, u.email, u.status AS user_status, m.status AS membership_status,
               lower(m.valid_during) AS member_since,
               coalesce(array_agg(r.code ORDER BY r.code) FILTER (WHERE r.code IS NOT NULL), '{}') AS roles
          FROM tenancy.membership m
          JOIN tenancy.app_user u ON u.id = m.user_id
          LEFT JOIN tenancy.membership_role mr ON mr.membership_id = m.id
          LEFT JOIN tenancy.role r ON r.id = mr.role_id
         WHERE m.status IN ('invited','active') AND m.valid_during @> now()
         GROUP BY u.id, m.id
         ORDER BY u.display_name, u.id""").fetchall()
    return {"users": [{"id": str(r["id"]), "display_name": r["display_name"], "email": r["email"],
                       "status": r["membership_status"] if r["user_status"] == "active" else r["user_status"],
                       "member_since": r["member_since"].isoformat(), "roles": list(r["roles"])}
                      for r in rows]}


@router.get("/roles")
def list_roles(conn=Depends(tenant_tx)) -> dict:
    """Roles available in this organization (platform roles and its own) with their permissions."""
    rows = conn.execute("""
        SELECT r.id, r.code, r.name, r.organization_id IS NULL AS platform,
               coalesce(array_agg(p.code ORDER BY p.code) FILTER (WHERE p.code IS NOT NULL), '{}') AS permissions
          FROM tenancy.role r
          LEFT JOIN tenancy.role_permission rp ON rp.role_id = r.id
          LEFT JOIN tenancy.permission p ON p.id = rp.permission_id
         GROUP BY r.id ORDER BY r.code""").fetchall()
    return {"roles": [{"code": r["code"], "name": r["name"], "platform": r["platform"],
                       "permissions": list(r["permissions"])} for r in rows]}


class Invite(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    display_name: str = Field(min_length=1, max_length=200)
    roles: list[str] = Field(default_factory=list)
    identity_provider: str | None = None


@router.post("/users", status_code=201)
def invite(body: Invite, conn=Depends(tenant_tx)) -> dict:
    """Invite a staff user (D-39). They are bound to their identity on first sign-in."""
    provider = body.identity_provider
    if not provider:
        # Default: the organization's only active provider (typically its Entra tenant).
        keys = [r["provider_key"] for r in conn.execute(
            "SELECT provider_key FROM tenancy.organization_identity_provider WHERE status = 'active'")]
        if len(keys) != 1:
            raise HTTPException(status_code=422, detail="identity_provider_required")
        provider = keys[0]
    uid = conn.execute("SELECT tenancy.invite_user(%s, %s, %s, %s) AS u",
                       (body.email.strip(), body.display_name.strip(), provider, body.roles)).fetchone()["u"]
    return {"id": str(uid), "status": "invited"}


class Roles(BaseModel):
    roles: list[str]


@router.put("/users/{user_id}/roles")
def set_roles(user_id: uuid.UUID, body: Roles, conn=Depends(tenant_tx)) -> dict:
    conn.execute("SELECT tenancy.set_member_roles(%s, %s)", (user_id, body.roles))
    return {"id": str(user_id), "roles": sorted(set(body.roles))}


class EndMembership(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


@router.post("/users/{user_id}/end-membership")
def end_membership(user_id: uuid.UUID, body: EndMembership, conn=Depends(tenant_tx)) -> dict:
    """Remove the user from this organization. Their sessions here end in the same transaction."""
    conn.execute("SELECT tenancy.end_membership(%s, %s)", (user_id, body.reason))
    return {"id": str(user_id), "status": "ended"}


# -- identity providers the organization trusts (A2-P5) -----------------------------------------------

@router.get("/organization/identity-providers")
def list_identity_providers(conn=Depends(tenant_tx)) -> dict:
    rows = conn.execute("SELECT id, provider_key, protocol, issuer, display_name, status, created_at "
                        "FROM tenancy.organization_identity_provider ORDER BY created_at, id").fetchall()
    return {"identity_providers": [{**{k: r[k] for k in ("provider_key", "protocol", "issuer", "display_name", "status")},
                                    "id": str(r["id"]), "created_at": r["created_at"].isoformat()} for r in rows]}


class NewIdentityProvider(BaseModel):
    protocol: str = Field(pattern="^(entra|oidc)$")
    tenant_id: str | None = None          # Entra: the customer's directory (tenant) id
    provider_key: str | None = None       # oidc: the key users of this provider are stored under
    issuer: str | None = None             # oidc: the provider's exact issuer
    display_name: str = Field(min_length=1, max_length=200)


@router.post("/organization/identity-providers", status_code=201)
def add_identity_provider(body: NewIdentityProvider, conn=Depends(tenant_tx)) -> dict:
    """Connect a customer's Microsoft Entra tenant (or another OIDC provider) to this organization."""
    key = body.tenant_id if body.protocol == "entra" else body.provider_key
    if not key:
        raise HTTPException(status_code=422, detail="tenant_id_required" if body.protocol == "entra" else "provider_key_required")
    pid = conn.execute("SELECT tenancy.add_identity_provider(%s, %s, %s, %s) AS id",
                       (body.protocol, key.strip(), body.issuer, body.display_name.strip())).fetchone()["id"]
    return {"id": str(pid), "status": "active"}


@router.post("/organization/identity-providers/{provider_id}/disable")
def disable_identity_provider(provider_id: uuid.UUID, body: EndMembership, conn=Depends(tenant_tx)) -> dict:
    """Stop trusting a provider. Sessions it opened in this organization end in the same transaction."""
    conn.execute("SELECT tenancy.disable_identity_provider(%s, %s)", (provider_id, body.reason))
    return {"id": str(provider_id), "status": "disabled"}
