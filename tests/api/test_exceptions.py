"""W3 exceptions through the API: worklist, detail with evidence and history, people's actions, settings."""

from __future__ import annotations

from tests.db.test_exceptions import detect, exception_permissions, heard  # noqa: F401  (grants to admin)
from tests.db.test_meter_summary import installed_site

from .conftest import signed_in
from .test_communication import _as, csrf


def test_worklist_detail_and_actions(client, world, decoder):
    s = installed_site(world, decoder)
    heard(world, s, 90, 800)                                   # offline under the default profile
    mid = str(s["meter_id"])
    with _as(client, world.a.tokens["admin"]):
        r = client.post("/api/exceptions/detect", headers=csrf(client))
        assert r.status_code == 200 and not [x for x in r.json()["runs"] if x["error"]]
        items = client.get("/api/exceptions", params={"meter_id": mid}).json()["items"]
        [e] = [x for x in items if x["type_code"] == "meter_not_reporting"]
        assert e["status"] == "open" and e["severity"] == "warning" and e["meter_number"] and e["customer_name"]
        summary = client.get("/api/exceptions/summary").json()
        assert summary["active"] >= 1 and summary["by_severity"]["warning"] >= 1 and summary["last_detection_at"]
        detail = client.get(f"/api/exceptions/{e['id']}").json()
        assert detail["evidence"]["last_raw_message_id"] and [h["action"] for h in detail["history"]] == ["detected"]
        assert detail["occurrences"][0]["ref_kind"] == "raw_message"
        overview = client.get(f"/api/meters/{mid}/overview").json()
        assert [x["id"] for x in overview["exceptions"]] == [e["id"]]

        assert client.post(f"/api/exceptions/{e['id']}/acknowledge", json={"note": "on it"},
                           headers=csrf(client)).status_code == 200
        assert client.post(f"/api/exceptions/{e['id']}/resolve", json={"reason": " "},
                           headers=csrf(client)).status_code == 422             # a reason is required
        assert client.post(f"/api/exceptions/{e['id']}/resolve", json={"reason": "Fixed", "suppress_days": 3},
                           headers=csrf(client)).status_code == 422
        r = client.post(f"/api/exceptions/{e['id']}/dismiss", json={"reason": "Stored meter", "suppress_days": 7},
                        headers=csrf(client))
        assert r.status_code == 200
        assert client.post(f"/api/exceptions/{e['id']}/acknowledge", json={}, headers=csrf(client)).status_code == 409
        detail = client.get(f"/api/exceptions/{e['id']}").json()
        assert detail["status"] == "dismissed" and detail["closed_by"] and detail["suppress_until"]
        assert [h["action"] for h in detail["history"]] == ["detected", "acknowledged", "dismissed"]
        closed = client.get("/api/exceptions", params={"status": "closed", "meter_id": mid}).json()["items"]
        assert e["id"] in [x["id"] for x in closed]
        assert client.get(f"/api/meters/{mid}/overview").json()["exceptions"] == []


def test_permissions_tenants_and_type_settings(client, world, decoder):
    s = installed_site(world, decoder)
    heard(world, s, 90, 810)
    detect(world)
    with _as(client, world.a.tokens["admin"]):
        [e] = [x for x in client.get("/api/exceptions", params={"meter_id": str(s["meter_id"])}).json()["items"]
               if x["type_code"] == "meter_not_reporting"]
        types = client.get("/api/exception-types").json()["items"]
        assert len(types) == 10
        grace = [t for t in types if t["code"] == "meter_without_installation"][0]
        assert grace["effective"]["parameters"]["grace_days"] == 7
        r = client.put("/api/exception-types/meter_without_installation", json={"enabled": True, "grace_days": 14},
                       headers=csrf(client))
        assert r.status_code == 200
        grace = [t for t in client.get("/api/exception-types").json()["items"] if t["code"] == "meter_without_installation"][0]
        assert grace["effective"]["parameters"]["grace_days"] == 14 and grace["set_by"]
        client.put("/api/exception-types/meter_without_installation", json={"enabled": True}, headers=csrf(client))
    with _as(client, world.b.tokens["admin"]):
        assert client.get(f"/api/exceptions/{e['id']}").status_code == 404
        assert e["id"] not in [x["id"] for x in client.get("/api/exceptions", params={"status": "all"}).json()["items"]]
    with _as(client, world.a.tokens["author"]):
        assert client.post(f"/api/exceptions/{e['id']}/acknowledge", json={}, headers=csrf(client)).status_code == 403
        assert client.put("/api/exception-types/meter_not_reporting", json={"enabled": False},
                          headers=csrf(client)).status_code == 403


def test_meter_history_shows_exceptions_and_links_installations(client, world, decoder):
    s = installed_site(world, decoder)
    heard(world, s, 90, 820)
    detect(world)
    mid = str(s["meter_id"])
    with _as(client, world.a.tokens["admin"]):
        h = client.get(f"/api/meters/{mid}/history").json()["events"]
        [raised] = [e for e in h if e["kind"] == "exception_detected"]
        assert raised["exception_type"] == "meter_not_reporting" and raised["severity"] == "warning" and raised["exception_id"]
        assert raised["by"]["kind"] == "system"
        assert [e for e in h if e["kind"] == "installed"][0]["client_id"] == str(s["customer"])
        r = client.post(f"/api/exceptions/{raised['exception_id']}/resolve", json={"reason": "Meter replaced"}, headers=csrf(client))
        assert r.status_code == 200
        h = client.get(f"/api/meters/{mid}/history").json()["events"]
        [closed] = [e for e in h if e["kind"] == "exception_resolved"]
        assert closed["reason"] == "Meter replaced" and closed["by"]["kind"] == "user" and closed["by"]["name"]
        listed = client.get("/api/exceptions", params={"meter_id": mid, "status": "all"}).json()["items"]
        assert raised["exception_id"] in [x["id"] for x in listed]
