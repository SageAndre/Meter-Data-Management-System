"""Client workspace and meter profile: categories, clients with installed meters, history, timeline, network."""

from __future__ import annotations

import datetime as dt
import uuid

import psycopg

from tests.db.conftest import as_app
from tests.db.test_clients import client_permissions  # noqa: F401  (grants client.* to admin)
from tests.db.test_intake import envelope, ingest, payload
from tests.db.test_meter_summary import installed_site

from .conftest import signed_in


def csrf(c) -> dict:
    if "mdms_csrf" not in c.cookies:
        c.get("/api/health")
    return {"X-CSRF-Token": c.cookies["mdms_csrf"]}


def _as(client, token):
    client.cookies.clear()
    return signed_in(client, token)


def test_every_organization_has_domestic_and_business_and_can_add_more(client, world):
    with _as(client, world.a.tokens["admin"]):
        cats = {c["code"]: c for c in client.get("/api/client-categories").json()["categories"]}
        assert {"domestic", "business"} <= set(cats)
        assert cats["domestic"]["name"] == "Domestic"
        code = f"gov-{uuid.uuid4().hex[:6]}"
        r = client.post("/api/client-categories", json={"code": code, "name": "Government"}, headers=csrf(client))
        assert r.status_code == 201
        r = client.patch(f"/api/client-categories/{cats['business']['id']}", json={"name": "Commercial"}, headers=csrf(client))
        assert r.status_code == 200
        names = {c["code"]: c["name"] for c in client.get("/api/client-categories").json()["categories"]}
        assert names["business"] == "Commercial" and names[code] == "Government"
        client.patch(f"/api/client-categories/{cats['business']['id']}", json={"name": "Business"}, headers=csrf(client))
    with _as(client, world.b.tokens["admin"]):        # another organization keeps its own
        names = {c["code"]: c["name"] for c in client.get("/api/client-categories").json()["categories"]}
        assert names["business"] == "Business" and code not in names
    # A new organization starts with the defaults.
    with psycopg.connect(world.dsn, autocommit=True) as c:
        org = c.execute("INSERT INTO tenancy.party (party_kind, legal_name) VALUES ('company', %s) RETURNING id",
                        (f"New {uuid.uuid4().hex[:6]}",)).fetchone()[0]
        oid = c.execute("INSERT INTO tenancy.organization (party_id, name) VALUES (%s, 'New org') RETURNING id", (org,)).fetchone()[0]
        codes = {r[0] for r in c.execute("SELECT code FROM client.customer_category WHERE organization_id = %s", (oid,))}
    assert codes == {"domestic", "business"}


def test_category_changes_need_permission(client, world):
    with _as(client, world.a.tokens["admin"]):
        cat = client.get("/api/client-categories").json()["categories"][0]
    with _as(client, world.a.tokens["author"]):
        r = client.patch(f"/api/client-categories/{cat['id']}", json={"name": "X"}, headers=csrf(client))
        assert r.status_code == 403
        r = client.post("/api/client-categories", json={"code": "x", "name": "X"}, headers=csrf(client))
        assert r.status_code == 403


def test_client_list_and_detail_show_installed_meters(client, world, decoder):
    s = installed_site(world, decoder, customer_type="school")
    ingest(world, s["integration"], envelope(s["eui"], payload(total=1000, leak=1), fcnt=1,
                                              gw_time=dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=2)))
    ingest(world, s["integration"], envelope(s["eui"], payload(total=1250, leak=1), fcnt=2))
    with _as(client, world.a.tokens["admin"]):
        cats = {c["code"]: c["id"] for c in client.get("/api/client-categories").json()["categories"]}
        assert client.patch(f"/api/clients/{s['customer']}", json={"category_id": cats["business"]},
                            headers=csrf(client)).status_code == 200
        business = client.get("/api/clients", params={"category": cats["business"]}).json()["clients"]
        row = [c for c in business if c["id"] == str(s["customer"])][0]
        assert row["category"] == "Business" and row["meters_installed"] == 1 and row["meters_online"] == 1
        domestic = client.get("/api/clients", params={"category": cats["domestic"]}).json()["clients"]
        assert str(s["customer"]) not in [c["id"] for c in domestic]

        d = client.get(f"/api/clients/{s['customer']}").json()
        assert d["client"]["category"] == "Business" and d["client"]["customer_type"] == "school"
        assert [x["id"] for x in d["sites"]] == [str(s["site"])]
        (m,) = d["meters"]
        assert m["meter_id"] == str(s["meter_id"]) and m["online"] and m["active_alarms"] == ["leak_alarm"]
        assert m["last_readings"][0]["register"] == "fwd" and m["last_readings"][0]["value"] == "1.25"
        assert {x["type"] for x in m["latest_measurements"]} >= {"battery_voltage"}
        assert m["usage_today"] is not None

        new = client.post("/api/clients", json={"name": f"Home {uuid.uuid4().hex[:6]}", "customer_type": "house",
                                                "category_id": cats["domestic"]}, headers=csrf(client))
        assert new.status_code == 201
        assert client.get(f"/api/clients/{new.json()['id']}").json()["meters"] == []
    with _as(client, world.b.tokens["admin"]):
        assert client.get(f"/api/clients/{s['customer']}").status_code == 404


def test_meter_profile_overview_history_timeline_and_network(client, world, decoder):
    s = installed_site(world, decoder)
    now = dt.datetime.now(dt.timezone.utc)
    dedup = str(uuid.uuid4())
    ingest(world, s["integration"], envelope(s["eui"], payload(total=2000), fcnt=10, gw_time=now - dt.timedelta(hours=3)))
    ingest(world, s["integration"], envelope(s["eui"], payload(total=2100), fcnt=11, gw_time=now - dt.timedelta(minutes=5),
                                              dedup=dedup))
    mid = s["meter_id"]
    with _as(client, world.a.tokens["admin"]):
        o = client.get(f"/api/meters/{mid}/overview").json()
        assert o["installation"]["client_id"] == str(s["customer"]) and o["communication"]["state"] == "online"
        assert o["communication"]["gateway_ref"] == "gw-test"
        assert len(o["daily_usage"]) == 14 and o["daily_usage"][-1]["partial_day"]
        assert o["last_readings"][0]["value"] == "2.1"

        h = client.get(f"/api/meters/{mid}/history").json()["events"]
        kinds = [e["kind"] for e in h]
        assert {"custody_start", "device_linked", "identity_start", "installed"} <= set(kinds)
        inst = [e for e in h if e["kind"] == "installed"][0]
        assert inst["site"] and inst["measurement_point"] == "Main"
        start = [e for e in h if e["kind"] == "custody_start"][0]
        assert start["by"] and start["by"]["kind"] == "user"          # from the audit trail: who registered it
        assert [e["at"] for e in h] == sorted((e["at"] for e in h), reverse=True)

        t = client.get(f"/api/meters/{mid}/timeline").json()
        assert [m["frame_counter"] for m in t["messages"]] == [11, 10]
        vals = {v["name"]: v["value"] for v in t["messages"][0]["values"]}
        assert vals["fwd"] == "2.1" and "battery_voltage" in vals
        page = client.get(f"/api/meters/{mid}/timeline", params={"limit": 1}).json()
        assert page["next_cursor"] and len(page["messages"]) == 1
        older = client.get(f"/api/meters/{mid}/timeline", params={"limit": 1, "before": page["next_cursor"]}).json()
        assert older["messages"][0]["frame_counter"] == 10

        n = client.get(f"/api/meters/{mid}/network").json()
        (g,) = n["gateways"]
        assert g["gateway_ref"] == "gw-test" and g["receptions"] == 2 and g["avg_rssi"] == "-100.0"
        assert n["uplinks"][0]["receptions"][0]["gateway_ref"] == "gw-test"
    with _as(client, world.b.tokens["admin"]):
        for part in ("overview", "history", "timeline", "network"):
            assert client.get(f"/api/meters/{mid}/{part}").status_code == 404


def test_meter_audit_refuses_meters_outside_custody(world, decoder):
    s = installed_site(world, decoder)
    with as_app(world, world.b.tokens["admin"]) as c:
        try:
            c.execute("SELECT * FROM client.meter_audit(%s)", (s["meter_id"],)).fetchall()
            raise AssertionError("expected refusal")
        except psycopg.errors.NoDataFound:
            pass
