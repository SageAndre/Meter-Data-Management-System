"""W2 communication states through the API: profiles, assignments, states on meters and clients."""

from __future__ import annotations

import datetime as dt
import uuid

from tests.db.test_clients import client_permissions  # noqa: F401  (grants client.* to admin)
from tests.db.test_communication_states import heard
from tests.db.test_meter_summary import installed_site

from .conftest import signed_in


def csrf(c) -> dict:
    if "mdms_csrf" not in c.cookies:
        c.get("/api/health")
    return {"X-CSRF-Token": c.cookies["mdms_csrf"]}


def _as(client, token):
    client.cookies.clear()
    return signed_in(client, token)


def test_profiles_list_shows_the_confirmed_default(client, world):
    with _as(client, world.a.tokens["admin"]):
        body = client.get("/api/reporting-profiles").json()
        default = [p for p in body["profiles"] if p["code"] == "daily-24h-72h"][0]
        assert default["shared"] and default["basis"] == "product_owner_decision"
        assert (default["expected_seconds"], default["offline_after_seconds"]) == (86400, 259200)
        org = [a for a in body["assignments"] if a["scope"] == "organization"]
        assert len(org) == 1 and org[0]["reporting_profile_id"] == default["id"] and org[0]["basis"] == "product_owner_decision"
        assert set(body["meters_by_state"]) == {"online", "delayed", "offline", "unknown"}


def test_meter_override_changes_state_everywhere_and_is_audited(client, world, decoder):
    s = installed_site(world, decoder)
    heard(world, s, 30, 400)                                    # 30 h ago: Delayed under the default
    mid = str(s["meter_id"])
    with _as(client, world.a.tokens["admin"]):
        meters = client.get("/api/meters", params={"state": "delayed", "limit": 500}).json()["meters"]
        assert mid in [m["id"] for m in meters]
        r = client.post("/api/reporting-profiles", json={"code": f"weekly-{uuid.uuid4().hex[:6]}", "name": "Weekly",
                                                         "expected_minutes": 7 * 1440, "offline_after_minutes": 14 * 1440},
                        headers=csrf(client))
        assert r.status_code == 201
        weekly = r.json()["id"]
        bad = client.post("/api/reporting-profiles", json={"code": "bad", "name": "Bad", "expected_minutes": 60,
                                                           "offline_after_minutes": 30}, headers=csrf(client))
        assert bad.status_code == 422
        r = client.put("/api/reporting-profiles/assignment", json={"scope": "meter", "target_id": mid,
                                                                   "reporting_profile_id": weekly, "reason": "weekly reporter"},
                       headers=csrf(client))
        assert r.status_code == 200, r.text
        o = client.get(f"/api/meters/{mid}/overview").json()["communication"]
        assert o["state"] == "online" and o["profile"]["source"] == "meter" and o["profile"]["name"] == "Weekly"
        assert o["last_uplink_at"] and o["delayed_from"] and o["offline_from"]
        detail = client.get(f"/api/clients/{s['customer']}").json()["meters"][0]
        assert detail["communication"]["state"] == "online"
        assert detail["communication"]["profile"]["expected_seconds"] == 7 * 86400
        row = [c for c in client.get("/api/clients").json()["clients"] if c["id"] == str(s["customer"])][0]
        assert (row["meters_online"], row["meters_delayed"], row["meters_offline"], row["meters_unknown"]) == (1, 0, 0, 0)
        # Removing the override falls back to the organization default.
        r = client.put("/api/reporting-profiles/assignment", json={"scope": "meter", "target_id": mid,
                                                                   "reporting_profile_id": None}, headers=csrf(client))
        assert r.status_code == 200 and len(r.json()["closed"]) == 1
        o = client.get(f"/api/meters/{mid}/overview").json()["communication"]
        assert o["state"] == "delayed" and o["profile"]["source"] == "organization"


def test_settings_need_catalog_manage_and_stay_in_the_organization(client, world):
    with _as(client, world.a.tokens["admin"]):
        own = client.post("/api/reporting-profiles", json={"code": f"own-{uuid.uuid4().hex[:6]}", "name": "Own",
                                                           "expected_minutes": 60, "offline_after_minutes": 180},
                          headers=csrf(client)).json()["id"]
    with _as(client, world.a.tokens["author"]):
        r = client.put("/api/reporting-profiles/assignment", json={"scope": "organization", "reporting_profile_id": own},
                       headers=csrf(client))
        assert r.status_code == 403
    with _as(client, world.b.tokens["admin"]):
        assert own not in [p["id"] for p in client.get("/api/reporting-profiles").json()["profiles"]]
        r = client.put("/api/reporting-profiles/assignment", json={"scope": "organization", "reporting_profile_id": own},
                       headers=csrf(client))
        assert r.status_code == 409
        r = client.patch(f"/api/reporting-profiles/{own}", json={"name": "Taken"}, headers=csrf(client))
        assert r.status_code == 404
