"""W5 gateway view and reception history: what each gateway heard, per meter and per day, within the tenant."""

from __future__ import annotations

import datetime as dt
import uuid

from tests.db.test_clients import client_permissions  # noqa: F401  (grants client.* to admin)
from tests.db.test_intake import envelope, ingest, payload
from tests.db.test_meter_summary import installed_site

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
