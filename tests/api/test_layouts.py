"""A5: sites, metering layouts and installations through the API, with the database's refusals passed on."""

from __future__ import annotations

import datetime as dt
import uuid

import psycopg
import pytest

from tests.db.conftest import as_app
from tests.db.test_clients import client_permissions, register_meter  # noqa: F401  (grants client.* to admin)

from .test_clients import _as, csrf

NOW = dt.datetime.now(dt.timezone.utc)


def iso(days_ago: float) -> str:
    return (NOW - dt.timedelta(days=days_ago)).isoformat()


def _client(client, name=None) -> str:
    r = client.post("/api/clients", json={"name": name or f"Estate {uuid.uuid4().hex[:6]}", "customer_type": "estate"},
                    headers=csrf(client))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _layout(client) -> dict:
    """A client with one site and three points: utility supply, bulk, zone."""
    cid = _client(client)
    r = client.post(f"/api/clients/{cid}/sites", json={"name": "Main site", "address": "Plot 1", "since": iso(300)},
                    headers=csrf(client))
    assert r.status_code == 201, r.text
    site = r.json()["id"]
    pts = {}
    for name, purpose, third in (("Utility", "utility_supply", True), ("Bulk", "bulk_supply", False), ("Zone A", "zone", False)):
        r = client.post(f"/api/sites/{site}/points", json={"name": name, "purpose": purpose, "is_third_party": third},
                        headers=csrf(client))
        assert r.status_code == 201, r.text
        pts[purpose] = r.json()
    return {"client": cid, "site": site, "points": pts}


def test_layout_with_feeds_and_a_refused_loop(client, world):
    with _as(client, world.a.tokens["admin"]):
        lay = _layout(client)
        u, b, z = (lay["points"][k]["id"] for k in ("utility_supply", "bulk_supply", "zone"))
        dup = client.post(f"/api/sites/{lay['site']}/points", json={"name": "Bulk", "purpose": "bulk_supply"}, headers=csrf(client))
        assert dup.status_code == 409 and dup.json()["error"] == "point_name_taken"
        for up, down in ((u, b), (b, z)):
            r = client.post("/api/point-relationships", json={"upstream_point_id": up, "downstream_point_id": down,
                                                              "since": iso(200), "basis": "site_survey"}, headers=csrf(client))
            assert r.status_code == 201, r.text
        loop = client.post("/api/point-relationships", json={"upstream_point_id": z, "downstream_point_id": u,
                                                             "since": iso(100), "basis": "drawing"}, headers=csrf(client))
        assert loop.status_code == 409 and loop.json()["error"] == "hierarchy_cycle"
        same = client.post("/api/point-relationships", json={"upstream_point_id": z, "downstream_point_id": z,
                                                             "basis": "drawing"}, headers=csrf(client))
        assert same.status_code == 422

        view = client.get(f"/api/sites/{lay['site']}").json()
        assert [c["current"] for c in view["clients"]] == [True]
        assert {p["name"]: p["is_third_party"] for p in view["points"]} == {"Utility": True, "Bulk": False, "Zone A": False}
        assert all(p["positions"][0]["channel"] == "primary" for p in view["points"])
        assert {(r["upstream"], r["downstream"]) for r in view["relationships"]} == {("Utility", "Bulk"), ("Bulk", "Zone A")}
        # Before the feeds were recorded, the layout had none.
        assert client.get(f"/api/sites/{lay['site']}", params={"at": iso(250)}).json()["relationships"] == []

        rel = next(r for r in view["relationships"] if r["downstream"] == "Zone A")
        assert client.post(f"/api/point-relationships/{rel['id']}/end", json={"at": iso(10)}, headers=csrf(client)).status_code == 200
        again = client.post(f"/api/point-relationships/{rel['id']}/end", json={"at": iso(5)}, headers=csrf(client))
        assert again.status_code == 409 and again.json()["error"] == "period_change"
        now_rels = client.get(f"/api/sites/{lay['site']}").json()["relationships"]
        assert {(r["upstream"], r["downstream"]) for r in now_rels} == {("Utility", "Bulk")}
        # Once Bulk no longer feeds Zone A, Zone A may feed Bulk without a loop.
        later = client.post("/api/point-relationships", json={"upstream_point_id": z, "downstream_point_id": b,
                                                              "since": iso(9), "basis": "drawing"}, headers=csrf(client))
        assert later.status_code == 201, later.text


def test_install_remove_and_correct(client, world):
    m1, m2 = register_meter(world, world.a), register_meter(world, world.a)
    with _as(client, world.a.tokens["admin"]):
        lay = _layout(client)
        bulk = lay["points"]["bulk_supply"]["position_id"]
        zone = lay["points"]["zone"]["position_id"]
        found = client.get("/api/installable-meters").json()["meters"]
        assert {m1, m2} <= {m["meter_id"] for m in found}

        r = client.post("/api/installations", json={"meter_id": m1, "meter_position_id": bulk, "installed_earliest": iso(60),
                                                    "reported_installed": "about two months ago"}, headers=csrf(client))
        assert r.status_code == 201, r.text
        inst = r.json()["id"]
        taken = client.post("/api/installations", json={"meter_id": m2, "meter_position_id": bulk, "installed_earliest": iso(30)},
                            headers=csrf(client))
        assert taken.status_code == 409 and taken.json()["error"] == "position_occupied"
        busy = client.post("/api/installations", json={"meter_id": m1, "meter_position_id": zone, "installed_earliest": iso(30)},
                           headers=csrf(client))
        assert busy.status_code == 409 and busy.json()["error"] == "meter_already_installed"
        assert m1 not in {m["meter_id"] for m in client.get("/api/installable-meters").json()["meters"]}
        early = client.post("/api/installations", json={"meter_id": m2, "meter_position_id": zone, "installed_earliest": iso(600)},
                            headers=csrf(client))
        assert early.status_code == 409 and early.json()["error"] == "meter_not_in_custody"

        pos = next(p for p in client.get(f"/api/sites/{lay['site']}").json()["points"] if p["name"] == "Bulk")["positions"][0]
        assert pos["installation"]["meter_id"] == m1 and pos["installation"]["definitely_there"]
        assert pos["installation"]["reported_installed"] == "about two months ago"

        r = client.post(f"/api/installations/{inst}/remove", json={"removed_earliest": iso(5), "removal_reason": "faulty"},
                        headers=csrf(client))
        assert r.status_code == 200, r.text
        again = client.post(f"/api/installations/{inst}/remove", json={"removed_earliest": iso(4), "removal_reason": "x"},
                            headers=csrf(client))
        assert again.status_code == 409 and again.json()["error"] == "removal_set_once"
        assert m1 in {m["meter_id"] for m in client.get("/api/installable-meters").json()["meters"]}

        # The removal date was wrong: a correction supersedes the row and keeps it.
        r = client.post(f"/api/installations/{inst}/correct", json={"removed_earliest": iso(7), "reason": "job card says Monday"},
                        headers=csrf(client))
        assert r.status_code == 201, r.text
        fixed = r.json()["id"]
        stale = client.post(f"/api/installations/{inst}/correct", json={"removed_earliest": iso(8), "reason": "again"},
                            headers=csrf(client))
        assert stale.status_code == 409 and stale.json()["error"] == "installation_not_current"
        hist = next(p for p in client.get(f"/api/sites/{lay['site']}").json()["points"] if p["name"] == "Bulk")["positions"][0]["history"]
        assert [h["id"] for h in hist] == [fixed] and hist[0]["corrects_id"] == inst
        assert hist[0]["removal_reason"] == "faulty"
        # As at 6 days ago the meter was already gone; as at 30 days ago it was there.
        site_then = client.get(f"/api/sites/{lay['site']}", params={"at": iso(30)}).json()
        assert next(p for p in site_then["points"] if p["name"] == "Bulk")["positions"][0]["installation"]["id"] == fixed
        site_after = client.get(f"/api/sites/{lay['site']}", params={"at": iso(6)}).json()
        assert next(p for p in site_after["points"] if p["name"] == "Bulk")["positions"][0]["installation"] is None
    with psycopg.connect(world.dsn) as c:
        actions = [r[0] for r in c.execute("SELECT action FROM audit.audit_log WHERE entity_id IN (%s, %s) ORDER BY occurred_at",
                                           (inst, fixed))]
        reason = c.execute("SELECT reason FROM audit.audit_log WHERE action = 'installation.correct' AND entity_id = %s",
                           (fixed,)).fetchone()[0]
    assert actions == ["installation.create", "installation.remove", "installation.correct"]
    assert reason == "job card says Monday"


def test_uncertain_installation_is_never_definite_inside_its_bounds(client, world):
    m = register_meter(world, world.a)
    with _as(client, world.a.tokens["admin"]):
        lay = _layout(client)
        r = client.post("/api/installations", json={"meter_id": m, "meter_position_id": lay["points"]["zone"]["position_id"],
                                                    "installed_earliest": iso(40), "installed_latest": iso(20)}, headers=csrf(client))
        assert r.status_code == 201, r.text
        bad = client.post("/api/installations", json={"meter_id": m, "meter_position_id": lay["points"]["zone"]["position_id"],
                                                      "installed_earliest": iso(20), "installed_latest": iso(40)}, headers=csrf(client))
        assert bad.status_code == 422
        inside = client.get(f"/api/sites/{lay['site']}", params={"at": iso(30)}).json()
        i = next(p for p in inside["points"] if p["name"] == "Zone A")["positions"][0]["installation"]
        assert i["possibly_there"] and not i["definitely_there"]
        after = client.get(f"/api/sites/{lay['site']}").json()
        assert next(p for p in after["points"] if p["name"] == "Zone A")["positions"][0]["installation"]["definitely_there"]


def test_a_site_has_one_client_at_a_time(client, world):
    with _as(client, world.a.tokens["admin"]):
        lay = _layout(client)
        other = _client(client)
        held = client.post(f"/api/sites/{lay['site']}/clients", json={"client_id": other, "since": iso(10)}, headers=csrf(client))
        assert held.status_code == 409 and held.json()["error"] == "site_has_client"
        link = client.get(f"/api/sites/{lay['site']}").json()["clients"][0]["id"]
        assert client.post(f"/api/client-sites/{link}/end", json={"at": iso(10), "reason": "sold"}, headers=csrf(client)).status_code == 200
        r = client.post(f"/api/sites/{lay['site']}/clients", json={"client_id": other, "since": iso(10)}, headers=csrf(client))
        assert r.status_code == 201, r.text
        clients = client.get(f"/api/sites/{lay['site']}").json()["clients"]
        assert [(c["client_id"], c["current"]) for c in clients] == [(other, True), (lay["client"], False)]
        assert client.patch(f"/api/sites/{lay['site']}", json={"address": "Plot 2"}, headers=csrf(client)).status_code == 200
        assert client.get(f"/api/sites/{lay['site']}").json()["site"]["address"] == "Plot 2"


def test_writes_need_permission_and_stay_in_the_tenant(client, world):
    m = register_meter(world, world.a)
    with _as(client, world.a.tokens["admin"]):
        lay = _layout(client)
    with _as(client, world.a.tokens["author"]):
        assert client.get(f"/api/sites/{lay['site']}").status_code == 200
        r = client.post(f"/api/sites/{lay['site']}/points", json={"name": "X", "purpose": "zone"}, headers=csrf(client))
        assert r.status_code == 403
        r = client.post("/api/installations", json={"meter_id": m, "meter_position_id": lay["points"]["zone"]["position_id"],
                                                    "installed_earliest": iso(1)}, headers=csrf(client))
        assert r.status_code == 403
    with _as(client, world.b.tokens["admin"]):
        assert client.get(f"/api/sites/{lay['site']}").status_code == 404
        r = client.post("/api/installations", json={"meter_id": m, "meter_position_id": lay["points"]["zone"]["position_id"],
                                                    "installed_earliest": iso(1)}, headers=csrf(client))
        assert r.status_code in (403, 409, 422)
        assert m not in {x["meter_id"] for x in client.get("/api/installable-meters").json()["meters"]}


def _place(lat="-24.628200", lon="25.923100", **kw) -> dict:
    return {"latitude": lat, "longitude": lon, "captured_at": iso(60), "captured_by": "K. Moeng", "capture_method": "device",
            "accuracy_m": "4.5", **kw}


def _bulk(client, site) -> dict:
    return next(p for p in client.get(f"/api/sites/{site}").json()["points"] if p["name"] == "Bulk")["positions"][0]


def test_coordinates_belong_to_the_installation_and_keep_their_history(client, world):
    m = register_meter(world, world.a)
    with _as(client, world.a.tokens["admin"]):
        lay, elsewhere = _layout(client), _layout(client)
        r = client.post("/api/installations", headers=csrf(client), json={
            "meter_id": m, "meter_position_id": lay["points"]["bulk_supply"]["position_id"], "installed_earliest": iso(60), "location": _place()})
        assert r.status_code == 201, r.text
        first = r.json()["id"]
        loc = _bulk(client, lay["site"])["installation"]["location"]
        assert (loc["latitude"], loc["longitude"], loc["captured_by"], loc["accuracy_m"]) == ("-24.628200", "25.923100", "K. Moeng", "4.5")

        url = f"/api/installations/{first}/location"
        better = _place("-24.628300", capture_method="manual", accuracy_m=None)
        r = client.post(url, json=better, headers=csrf(client))
        assert r.status_code == 422 and r.json()["error"] == "location_reason_required"
        r = client.post(url, json={**better, "reason": "read from the wrong gate"}, headers=csrf(client))
        assert r.status_code == 201, r.text
        for bad, code in ((_place("0", "0"), "location_is_zero"), (_place(captured_at=iso(-2)), "captured_in_future")):
            r = client.post(url, json={**bad, "reason": "testing"}, headers=csrf(client))
            assert r.status_code == 422 and r.json()["error"] == code
        assert client.post(url, json={**_place("-91"), "reason": "testing"}, headers=csrf(client)).status_code == 422

        # Correcting the record's dates keeps the place.
        r = client.post(f"/api/installations/{first}/correct", json={"installed_earliest": iso(61), "reason": "job card"}, headers=csrf(client))
        assert r.status_code == 201, r.text
        now = _bulk(client, lay["site"])["installation"]
        assert now["id"] == r.json()["id"] and now["location"]["latitude"] == "-24.628300"
        stale = client.post(url, json={**better, "reason": "too late"}, headers=csrf(client))
        assert stale.status_code == 409 and stale.json()["error"] == "installation_not_current"

        # The meter moves: the new installation starts without coordinates, the old one keeps its own.
        client.post(f"/api/installations/{now['id']}/remove", json={"removed_earliest": iso(10), "removal_reason": "moved"}, headers=csrf(client))
        r = client.post("/api/installations", headers=csrf(client), json={
            "meter_id": m, "meter_position_id": elsewhere["points"]["bulk_supply"]["position_id"], "installed_earliest": iso(9)})
        assert r.status_code == 201, r.text
        assert client.get(f"/api/meters/{m}/overview").json()["installation"]["location"] is None
        assert _bulk(client, lay["site"])["history"][0]["location"]["latitude"] == "-24.628300"
        events = [e for e in client.get(f"/api/meters/{m}/history").json()["events"] if e["kind"] == "located"]
        assert sorted((e["latitude"], e["superseded"], e["reason"]) for e in events) == [
            ("-24.628200", True, None), ("-24.628300", False, "read from the wrong gate")]
    with _as(client, world.b.tokens["admin"]):
        assert client.post(url, json={**better, "reason": "not mine"}, headers=csrf(client)).status_code == 404


def test_recorded_coordinates_cannot_be_rewritten(client, world):
    m = register_meter(world, world.a)
    with _as(client, world.a.tokens["admin"]):
        lay = _layout(client)
        r = client.post("/api/installations", headers=csrf(client), json={
            "meter_id": m, "meter_position_id": lay["points"]["bulk_supply"]["position_id"], "installed_earliest": iso(60), "location": _place()})
        inst = r.json()["id"]
    with as_app(world, world.a.tokens["admin"]) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute("UPDATE client.installation_location SET latitude = 1 WHERE installation_id = %s", (inst,))
    with _as(client, world.a.tokens["author"]):                          # no installation.manage
        r = client.post(f"/api/installations/{inst}/location", json={**_place(), "reason": "not allowed"}, headers=csrf(client))
        assert r.status_code == 403
    with as_app(world, world.a.tokens["author"]) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute("INSERT INTO client.installation_location (organization_id, installation_id, latitude, longitude, captured_at, "
                  "captured_by, capture_method) VALUES (%s, %s, 1, 1, now(), 'x', 'manual')", (world.a.org_id, inst))
