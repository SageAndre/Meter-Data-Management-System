"""W5 gateway view and reception history: what each gateway heard, per meter and per day, within the tenant."""

from __future__ import annotations

import datetime as dt
import uuid

from tests.db.test_clients import client_permissions  # noqa: F401  (grants client.* to admin)
from tests.db.test_intake import envelope, ingest, payload
from tests.db.test_meter_summary import installed_site

from .test_clients import csrf
from .test_communication import _as


def test_gateway_list_detail_history_and_search(client, world, decoder):
    s = installed_site(world, decoder)
    now = dt.datetime.now(dt.timezone.utc)
    ingest(world, s["integration"], envelope(s["eui"], payload(total=3000), fcnt=30, gw_time=now - dt.timedelta(hours=2)))
    ingest(world, s["integration"], envelope(s["eui"], payload(total=3100), fcnt=31, gw_time=now - dt.timedelta(minutes=10)))
    stranger = uuid.uuid4().hex[:16].upper()
    ingest(world, s["integration"], envelope(stranger, payload(), fcnt=1))
    mid = str(s["meter_id"])
    with _as(client, world.a.tokens["admin"]):
        gws = client.get("/api/gateways", params={"days": 7}).json()["gateways"]
        gw = [g for g in gws if g["gateway_ref"] == "gw-test"][0]
        assert gw["meters"] >= 1 and gw["receptions"] >= 3 and gw["unresolved_receptions"] >= 1 and gw["avg_rssi"]
        d = client.get("/api/gateways/gw-test", params={"days": 7}).json()
        mine = [m for m in d["meters"] if m["meter_id"] == mid][0]
        assert mine["receptions"] == 2 and mine["meter_number"] and mine["customer_name"] and mine["latest_rssi"] == -100
        assert any(m["meter_id"] is None for m in d["meters"])                 # unresolved messages are shown apart
        assert d["daily"] and d["recent"][0]["raw_message_id"]
        assert client.get("/api/gateways/no-such-gateway").status_code == 404
        net = client.get(f"/api/meters/{mid}/network", params={"days": 7}).json()
        assert sum(x["uplinks"] for x in net["daily"]) == 2 and net["daily"][-1]["avg_best_rssi"] == "-100.0"
        hits = client.get("/api/search", params={"q": "gw-te"}).json()["results"]
        assert [h["label"] for h in hits if h["type"] == "gateway"] == ["gw-test"]
        o = client.get(f"/api/meters/{mid}/overview").json()
        assert o["last_readings"][0]["raw_message_id"]                         # a reading opens its message
    with _as(client, world.b.tokens["admin"]):
        assert client.get("/api/gateways/gw-test").status_code in (200, 404)
        other = client.get("/api/gateways/gw-test").json()
        assert mid not in [m["meter_id"] for m in other.get("meters", [])]     # tenants see only their own receptions


def test_gateway_place_is_recorded_replaced_with_a_reason_and_private_to_the_organization(client, world, decoder):
    s = installed_site(world, decoder)
    ref = "gw-" + uuid.uuid4().hex[:8]
    body = envelope(s["eui"], payload(total=3000), fcnt=40)
    ingest(world, s["integration"], body.replace(b"gw-test", ref.encode()))
    place = {"name": "Water tower", "latitude": "-24.65", "longitude": "25.91", "captured_at": "2026-12-01T08:00:00Z",
             "captured_by": "K. Moeng", "capture_method": "manual"}
    url = f"/api/gateways/{ref}/place"
    with _as(client, world.a.tokens["admin"]):
        def post(u=url, **over):
            return client.post(u, json={**place, **over}, headers=csrf(client))
        assert post("/api/gateways/never-heard/place").status_code == 404
        assert post().status_code == 201
        assert post().json()["error"] == "location_reason_required"
        assert post(name="Reservoir", latitude="-24.66", reason="moved to the reservoir").status_code == 201
        d = client.get(f"/api/gateways/{ref}").json()
        assert d["place"]["name"] == "Reservoir" and d["place"]["latitude"] == "-24.660000"
        assert [p["name"] for p in d["earlier_places"]] == ["Water tower"]
        assert [g["gateway_ref"] for g in client.get("/api/gateways", params={"q": "reservoir"}).json()["gateways"]] == [ref]
        layer = {g["gateway_ref"]: g for g in client.get("/api/map/infrastructure").json()["gateways"]}
        assert layer[ref]["place"]["longitude"] == "25.910000"
    with _as(client, world.a.tokens["author"]):
        assert client.post(url, json={**place, "reason": "moved"}, headers=csrf(client)).status_code == 403
    with _as(client, world.b.tokens["admin"]):
        assert ref not in {g["gateway_ref"] for g in client.get("/api/map/infrastructure").json()["gateways"]}
        assert client.get(f"/api/gateways/{ref}").status_code == 404
