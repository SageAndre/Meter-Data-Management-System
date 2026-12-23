"""R3 Inventory & Supplies: where meters are, what may not happen to them, and supplies that always add up."""

from __future__ import annotations

import uuid

from tests.db.test_clients import client_permissions, register_meter  # noqa: F401  (grants client.* to admin)

from .test_clients import _as, csrf
from .test_layouts import _layout, iso


def test_a_meter_from_store_to_site_and_back_until_retired(client, world):
    meter, other = register_meter(world, world.a), register_meter(world, world.a)
    tag = uuid.uuid4().hex[:6]
    with _as(client, world.a.tokens["admin"]):
        def post(path, **body):
            return client.post(path, json=body, headers=csrf(client))

        def where(m=meter):
            return next(s for s in ("in_stock", "unplaced", "installed", "retired")
                        if m in {x["meter_id"] for x in client.get("/api/stock/meters", params={"state": s, "limit": 500}).json()["meters"]})
        store = post("/api/stock/locations", name=f"Main store {tag}").json()["id"]
        van = post("/api/stock/locations", name=f"Van {tag}", kind="vehicle").json()["id"]
        assert post("/api/stock/locations", name=f"Van {tag}").json()["error"] == "name_taken"
        assert where() == "unplaced"
        move = "/api/stock/meter-movements"
        assert post(move, meter_ids=[meter, other], action="placed", location_id=store, moved_at=iso(90), reference="DN-1").json() == {"moved": 2}
        assert post(move, meter_ids=[meter], action="placed", location_id=van, moved_at=iso(100)).json()["error"] == "moved_before_last"
        held = client.get("/api/stock/meters", params={"location_id": store}).json()
        assert held["total"] == 2 and held["meters"][0]["reference"] == "DN-1" and held["counts"]["in_stock"] >= 2
        assert client.patch(f"/api/stock/locations/{store}", json={"active": False}, headers=csrf(client)).json()["error"] == "location_not_empty"

        # Installed: the installation record decides, and stock refuses to say otherwise.
        lay = _layout(client)
        r = post("/api/installations", meter_id=meter, meter_position_id=lay["points"]["bulk_supply"]["position_id"], installed_earliest=iso(60))
        assert r.status_code == 201, r.text
        assert where() == "installed"
        # One refused meter stops the whole movement.
        assert post(move, meter_ids=[other, meter], action="placed", location_id=van).json()["error"] == "meter_installed"
        assert client.get("/api/stock/meters", params={"location_id": van}).json()["total"] == 0
        assert post(f"/api/installations/{r.json()['id']}/remove", removed_earliest=iso(5), removal_reason="faulty").status_code < 300
        assert where() == "unplaced"                                   # it is not back in the store until someone says so
        assert post(move, meter_ids=[meter], action="placed", location_id=van, moved_at=iso(4)).status_code == 201
        assert where() == "in_stock"

        assert post(move, meter_ids=[meter], action="retired").json()["error"] == "reason_required"
        assert post(move, meter_ids=[meter], action="retired", note="Beyond repair").status_code == 201
        assert where() == "retired"
        assert post(move, meter_ids=[meter], action="placed", location_id=van).json()["error"] == "meter_retired"
        again = post("/api/installations", meter_id=meter, meter_position_id=lay["points"]["zone"]["position_id"], installed_earliest=iso(0))
        assert again.json()["error"] == "meter_retired"
        kinds = [e["kind"] for e in client.get(f"/api/meters/{meter}/history").json()["events"]]
        assert kinds.count("placed") == 2 and kinds.count("retired") == 1
    with _as(client, world.a.tokens["author"]):
        assert client.post(move, json={"meter_ids": [other], "action": "placed", "location_id": van}, headers=csrf(client)).status_code == 403
    with _as(client, world.b.tokens["admin"]):
        assert store not in {x["id"] for x in client.get("/api/stock/locations").json()["locations"]}
        assert client.post(move, json={"meter_ids": [other], "action": "retired", "note": "x"}, headers=csrf(client)).json()["error"] == "meter_not_held"


def test_supplies_add_up_and_never_go_below_zero(client, world):
    tag = uuid.uuid4().hex[:6]
    with _as(client, world.a.tokens["admin"]):
        def post(path, **body):
            return client.post(path, json=body, headers=csrf(client))
        store, van = (post("/api/stock/locations", name=f"{n} {tag}").json()["id"] for n in ("Store", "Van"))
        item = post("/api/stock/supplies", name=f"Seals {tag}", unit="pieces", reorder_at=10).json()["id"]
        url = f"/api/stock/supplies/{item}"

        def held():
            d = client.get(url).json()
            return d["on_hand"], {p["id"]: p["on_hand"] for p in d["places"]}, d["low"]
        assert post(f"{url}/movements", action="received", location_id=store, quantity=50, reference="DN-2").status_code == 201
        assert post(f"{url}/movements", action="moved", location_id=store, to_location_id=van, quantity=20).status_code == 201
        assert held() == ("50", {store: "30", van: "20"}, False)
        assert post(f"{url}/movements", action="used", location_id=van, quantity=21).json()["error"] == "not_enough_supply"
        assert post(f"{url}/movements", action="moved", location_id=van, to_location_id=store, quantity=21).json()["error"] == "not_enough_supply"
        assert post(f"{url}/movements", action="moved", location_id=van, quantity=1).json()["error"] == "location_required"
        assert post(f"{url}/movements", action="used", location_id=van, quantity=0).json()["error"] == "quantity_required"
        assert post(f"{url}/movements", action="used", location_id=van, quantity=20).status_code == 201
        assert post(f"{url}/movements", action="counted", location_id=store, quantity="9.5", note="Stock count").status_code == 201
        assert held() == ("9.5", {store: "9.5"}, True)
        latest = client.get(url).json()["movements"][0]
        assert latest["action"] == "counted" and latest["quantity"] == "-20.5"
        assert client.patch(url, json={"reorder_at": None}, headers=csrf(client)).status_code == 200 and not held()[2]
    with _as(client, world.b.tokens["admin"]):
        assert client.get(url).status_code == 404
        assert client.post(f"{url}/movements", json={"action": "received", "location_id": store, "quantity": 1}, headers=csrf(client)).status_code == 404
