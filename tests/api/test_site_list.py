"""Loading a client's sites and meters from a list: what is created, what is reused, and loading twice."""

from __future__ import annotations

import datetime as dt
import uuid

from tests.db.test_clients import client_permissions, register_meter  # noqa: F401  (grants client.* to admin)

from .test_clients import _as, csrf
from .test_layouts import _client

DAY = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=60)).date()


def numbers(n: int) -> list[str]:
    base = uuid.uuid4().int % 10**9
    return [f"0{base:09}{i:02}" for i in range(n)]


def row(site, place, number="", bulk=False) -> dict:
    return {"site": site, "place": place, "meter_number": number, "bulk": bulk}


def load(client, cid, model, rows, **kw):
    return client.post(f"/api/clients/{cid}/site-list", headers=csrf(client),
                       json={"in_place_since": DAY.isoformat(), "model_id": str(model), "file_name": "list.docx", "rows": rows, **kw})


def outcomes(r) -> list:
    assert r.status_code == 200, r.text
    return [(x["outcome"], x["reason"]) for x in r.json()["rows"]]


def test_load_then_load_again(client, world):
    a, b, c, d = numbers(4)
    with _as(client, world.a.tokens["admin"]):
        cid = _client(client)
        rows = [row("North", "Bulk meter", a, True), row("North", "Kitchen", b), row("north", "Guard House"), row("South", "Kitchen", c)]
        first = load(client, cid, world.platform["meter_model"], rows)
        # No model was chosen for bulk meters: its place is made and the meter waits.
        assert outcomes(first) == [("place_only", "no_model"), ("installed", None), ("place_only", "no_number"), ("installed", None)]
        assert first.json()["counts"] == {"sites_added": 2, "places_added": 4, "meters_registered": 2, "installed": 2,
                                          "already_there": 0, "place_only": 2, "refused": 0}
        rows[2]["meter_number"] = d
        again = load(client, cid, world.platform["meter_model"], rows, bulk_model_id=str(world.platform["meter_model"]))
        assert outcomes(again) == [("installed", None), ("already_there", None), ("installed", None), ("already_there", None)]
        assert again.json()["counts"]["sites_added"] == again.json()["counts"]["places_added"] == 0

        got = client.get(f"/api/clients/{cid}").json()
        assert {s["name"]: s["measurement_points"] for s in got["sites"]} == {"North": 3, "South": 1}
        assert {(m["site_name"], m["measurement_point_name"], m["meter_number"], m["serial"], m["purpose"]) for m in got["meters"]} == {
            ("North", "Bulk meter", a, a, "bulk_supply"), ("North", "Kitchen", b, b, "zone"),
            ("North", "Guard House", d, d, "zone"), ("South", "Kitchen", c, c, "zone")}
        site = client.get(f"/api/sites/{got['sites'][0]['id']}").json()
        inst = site["points"][0]["positions"][0]["installation"]
        assert dt.datetime.fromisoformat(inst["installed_earliest"]).astimezone(dt.timezone(dt.timedelta(hours=2))).date() in (DAY, DAY - dt.timedelta(days=1))
        assert DAY.isoformat() in inst["reported_installed"]


def test_uses_meters_already_registered(client, world):
    a, b = numbers(2)
    with _as(client, world.a.tokens["admin"]):
        since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=10)).isoformat()
        r = client.post("/api/meters", headers=csrf(client), json={"model_id": str(world.platform["meter_model"]), "serial": a, "meter_number": f"N-{a}",
                                                                   "custody_from": since})
        assert r.json()["outcome"] == "registered"
        cid, other = _client(client), _client(client)
        # Found by its serial; installed from the start of custody, which is later than the day given.
        assert outcomes(load(client, cid, world.platform["meter_model"], [row("North", "Kitchen", a)])) == [("installed", None)]
        got = client.get(f"/api/clients/{cid}").json()
        assert [m["meter_id"] for m in got["meters"]] == [r.json()["meter_id"]]
        # Another client's list can't take it, and a second meter can't share a place.
        moved = load(client, other, world.platform["meter_model"], [row("East", "Kitchen", a)])
        assert outcomes(moved) == [("refused", "meter_installed_elsewhere")]
        assert moved.json()["rows"][0]["at"].endswith("North · Kitchen")
        assert outcomes(load(client, cid, world.platform["meter_model"], [row("North", "Kitchen", b)])) == [("refused", "position_occupied")]
        assert client.get("/api/meters", params={"q": b}).json()["meters"] == []        # nothing half done

        read = client.post(f"/api/clients/{cid}/site-list/read", headers=csrf(client),
                           files={"file": ("list.csv", f"Site,Place,Meter number\nNorth,Kitchen,{a}\nNorth,Hall,{b}\n", "text/csv")})
        assert read.status_code == 200, read.text
        known = [x["known"] for x in read.json()["rows"]]
        assert known[0]["site"] == "North" and known[0]["installed"] and known[1] is None


def test_refusals(client, world):
    with _as(client, world.a.tokens["admin"]):
        cid = _client(client)
        future = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=3)).date().isoformat()
        r = load(client, cid, world.platform["meter_model"], [row("N", "K")], in_place_since=future)
        assert r.status_code == 422 and r.json()["error"] == "in_place_in_future"
        bad = client.post(f"/api/clients/{cid}/site-list/read", headers=csrf(client), files={"file": ("x.pdf", b"%PDF", "application/pdf")})
        assert bad.status_code == 422 and bad.json()["error"] == "list_type_unsupported"
    with _as(client, world.a.tokens["author"]):
        assert load(client, cid, world.platform["meter_model"], [row("N", "K")]).status_code == 403
    with _as(client, world.b.tokens["admin"]):
        assert load(client, cid, world.platform["meter_model"], [row("N", "K")]).status_code in (403, 404)
