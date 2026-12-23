"""Meter portal: hourly usage, trends, alarms, moving a meter, photos and documents, exports."""

from __future__ import annotations

import csv
import datetime as dt
import io
import uuid

import psycopg
import pytest

from mdms.storage import LocalStore
from tests.db.conftest import fld, publish_decoder
from tests.db.test_clients import client_permissions  # noqa: F401  (grants client.* to admin)
from tests.db.test_intake import envelope, ingest, payload
from tests.db.test_meter_summary import installed_site
from tests.db.test_usage import feed

from .test_clients import _as, csrf
from .test_layouts import _layout, iso

UTC = dt.timezone.utc
PNG = b"\x89PNG\r\n\x1a\n"


@pytest.fixture(scope="module", autouse=True)
def storage(client, tmp_path_factory):
    before = client.app.state.store
    client.app.state.store = LocalStore(tmp_path_factory.mktemp("meter-files"))
    yield
    client.app.state.store = before


def _series(anchor: str, **interval) -> dict:
    basis = "reception" if anchor == "midnight_before_reception" else "none"
    ev = {"evidence_basis": "experimentally_verified"}
    return {"format_version": "1.0", "definition": {"key": "portal.hours", "name": "Constructed hourly decoder",
                                                    "payload_protocol": {"key": "portal.proto"}},
            "version": "1.0.0",
            "frames": [{"id": "hours", "match": {"fport": 59 if anchor != "unknown" else 58, "length": {"exact": 24}},
                        "fields": [fld("hours", "array", offset=0, count=24, stride=1, element={"type": "uint", "size": 1, "endian": "little"})],
                        "outputs": [{"from": "hours", "kind": "interval_series", "measurement_type": "interval_volume", "unit": "L",
                                     "unit_evidence_basis": "experimentally_verified",
                                     "interval": {"duration": "PT1H", "anchor": anchor, **interval, **ev},
                                     "time": {"basis": basis, **ev}}]}]}


@pytest.fixture(scope="module")
def hourly_decoders(world, decoder):
    publish_decoder(world, _series("midnight_before_reception", order="latest_first"), "59")
    publish_decoder(world, _series("unknown"), "58")


def test_hours_the_meter_sends_are_placed_only_when_the_definition_says_how(client, world, hourly_decoders):
    s = installed_site(world, None)
    today = dt.datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    day = today - dt.timedelta(days=2)                              # the meter's clock is +02:00, the organization's zone UTC
    sent = day + dt.timedelta(days=1, minutes=47)                   # 02:47 on the meter's clock
    ingest(world, s["integration"], envelope(s["eui"], bytes(range(24)), fport=59, fcnt=1, gw_time=sent), received=sent)
    ingest(world, s["integration"], envelope(s["eui"], bytes(range(24)), fport=58, fcnt=2, gw_time=sent), received=sent)
    mid = s["meter_id"]
    with _as(client, world.a.tokens["admin"]):
        r = client.get(f"/api/meters/{mid}/hourly")
        assert r.status_code == 200, r.text
        h = r.json()
        assert len(h["reported"]["days"]) == 7 and h["reported"]["unit"] == "L"
        grid = {d["day"]: d["hours"] for d in h["reported"]["days"]}
        # value 0 is the hour before the meter's midnight (22:00 UTC), and later values go back in time.
        on = grid[day.date().isoformat()]
        assert on[21] == "0" and on[0] == "21" and on[22] is None
        assert grid[(day - dt.timedelta(days=1)).date().isoformat()][22:] == ["23", "22"]
        assert len(h["unplaced"]) == 1 and h["unplaced"][0]["values"][3] == 3
        assert client.get(f"/api/meters/{mid}/hourly", params={"first": (today - dt.timedelta(days=60)).date().isoformat()}).json()["error"] == "hourly_period_too_long"


def test_hours_from_the_register_skip_gaps_and_falls(client, world, decoder):
    s = installed_site(world, decoder)
    day = dt.datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0) - dt.timedelta(days=1)
    at = lambda h: day + dt.timedelta(hours=h)  # noqa: E731
    feed(world, s, [(at(0), 1000), (at(1), 1100), (at(2.5), 1400), (at(3), 1500), (at(9), 5000), (at(10), 5010), (at(11), 4000), (at(12), 4100)])
    with _as(client, world.a.tokens["admin"]):
        h = client.get(f"/api/meters/{s['meter_id']}/hourly", params={"first": day.date().isoformat(), "last": day.date().isoformat()}).json()
    hours = h["calculated"]["days"][0]["hours"]
    assert h["reported"] is None and h["calculated"]["unit"] == "m3"
    assert [hours[0], hours[1], hours[2]] == ["0.1", "0.2", "0.2"]
    assert hours[3:9] == [None] * 6                                 # nothing said between 03:00 and 09:00
    assert hours[9] == "0.01" and hours[10] is None and hours[11] == "0.1"      # the register fell


def test_trends_alarms_last_message_and_event_log(client, world, decoder):
    s = installed_site(world, decoder)
    now = dt.datetime.now(UTC)
    for days, battery, leak in ((3, 3600, 0), (2, 3590, 1), (1, 3580, 1)):
        t = now - dt.timedelta(days=days)
        ingest(world, s["integration"], envelope(s["eui"], payload(total=1000, battery=battery, leak=leak, wall=t.replace(tzinfo=None) + dt.timedelta(hours=2)),
                                                  fcnt=10 - days, gw_time=t), received=t)
    mid = s["meter_id"]
    with _as(client, world.a.tokens["admin"]):
        (b,) = client.get(f"/api/meters/{mid}/trends").json()["series"]
        assert b["type"] == "battery_voltage" and [float(p["value"]) for p in b["points"]] == [3600, 3590, 3580]
        o = client.get(f"/api/meters/{mid}/overview").json()
        (leak,) = [e for e in o["events"] if e["code"] == "leak_alarm"]
        assert leak["state"] == "raised" and leak["since"][:10] == (now - dt.timedelta(days=2)).date().isoformat()
        assert o["communication"]["fport"] == 10 and o["communication"]["frequency_hz"] == 868100000 and o["communication"]["raw_message_id"]
        assert "usage_month" in o and "base_map" in o
        m = client.get(f"/api/meters/{mid}/timeline", params={"detail": True}).json()["messages"][0]
        assert len(m["payload_hex"]) == 22 and {"battery", "total"} <= {f["name"] for f in m["fields"]}
        assert "payload_hex" not in client.get(f"/api/meters/{mid}/timeline").json()["messages"][0]


def test_a_move_happens_whole_or_not_at_all(client, world, decoder):
    s = installed_site(world, decoder)
    mid = str(s["meter_id"])
    with _as(client, world.a.tokens["admin"]):
        lay = _layout(client)
        spots = client.get("/api/free-positions", params={"q": "Zone A"}).json()["positions"]
        spot = next(p for p in spots if p["point_id"] == lay["points"]["zone"]["id"])
        assert spot["client_id"] == lay["client"]
        assert all(p["point"] != "Utility" for p in client.get("/api/free-positions").json()["positions"])
        body = {"removed_at": iso(2), "removal_reason": "Moved to zone A", "meter_position_id": spot["position_id"], "installed_at": iso(1),
                "location": {"latitude": "-24.6", "longitude": "25.9", "captured_at": iso(1), "captured_by": "Fitter",
                             "capture_method": "device"}}
        back = client.post(f"/api/meters/{mid}/move", json={**body, "installed_at": iso(3)}, headers=csrf(client))
        assert back.status_code == 422 and back.json()["error"] == "installed_before_removed"
        lost = client.post(f"/api/meters/{mid}/move", json={**body, "meter_position_id": str(uuid.uuid4())}, headers=csrf(client))
        assert lost.status_code >= 400
        assert client.get(f"/api/meters/{mid}/overview").json()["installation"]["client_id"] == str(s["customer"])   # still in place
    with _as(client, world.a.tokens["approver"]):
        assert client.post(f"/api/meters/{mid}/move", json=body, headers=csrf(client)).status_code == 403
    with _as(client, world.b.tokens["admin"]):
        assert client.post(f"/api/meters/{mid}/move", json=body, headers=csrf(client)).status_code == 404
        assert all(p["position_id"] != spot["position_id"] for p in client.get("/api/free-positions").json()["positions"])
    with _as(client, world.a.tokens["admin"]):
        ok = client.post(f"/api/meters/{mid}/move", json=body, headers=csrf(client))
        assert ok.status_code == 201, ok.text
        assert client.get(f"/api/meters/{mid}/overview").json()["installation"]["client_id"] == lay["client"]
        kinds = [e["kind"] for e in client.get(f"/api/meters/{mid}/history").json()["events"]]
        assert kinds.count("installed") == 2 and kinds.count("removed") == 1
        assert all(p["position_id"] != spot["position_id"] for p in client.get("/api/free-positions", params={"q": "Zone A"}).json()["positions"])
        out = client.post(f"/api/meters/{uuid.uuid4()}/move", json=body, headers=csrf(client))
        assert out.status_code == 404


def test_photos_are_kept_with_the_meter_and_removal_is_recorded(client, world, decoder):
    s = installed_site(world, decoder)
    url = f"/api/meters/{s['meter_id']}/files"
    data = PNG + uuid.uuid4().bytes

    def add(content=data, title="Meter box"):
        return client.post(url, files={"file": ("x.png", content, "image/png")}, data={"title": title}, headers=csrf(client))

    with _as(client, world.a.tokens["admin"]):
        r = add()
        assert r.status_code == 201, r.text
        fid = r.json()["id"]
        assert add().json()["error"] == "file_already_there"
        assert add(b"<svg onload=alert(1)>").status_code == 415 and add(PNG + b"1", "  ").status_code == 422
        (f,) = client.get(url).json()["files"]
        assert f["title"] == "Meter box" and f["media_type"] == "image/png" and f["measurement_point"] == "Main"
        got = client.get(f"{url}/{fid}/content")
        assert got.content == data and got.headers["x-content-type-options"] == "nosniff"
    with _as(client, world.a.tokens["approver"]):
        assert client.get(url).status_code == 200 and add(PNG + b"2").status_code == 403
        assert client.post(f"{url}/{fid}/remove", json={"reason": "not mine"}, headers=csrf(client)).status_code == 403
    with _as(client, world.b.tokens["admin"]):
        assert client.get(url).status_code == 404 and client.get(f"{url}/{fid}/content").status_code == 404
    with _as(client, world.a.tokens["admin"]):
        assert client.post(f"{url}/{fid}/remove", json={"reason": "    "}, headers=csrf(client)).status_code == 422
        assert client.post(f"{url}/{fid}/remove", json={"reason": "Wrong meter"}, headers=csrf(client)).status_code == 200
        assert client.get(url).json()["files"] == [] and client.get(f"{url}/{fid}/content").status_code == 404
        events = {e["kind"]: e for e in client.get(f"/api/meters/{s['meter_id']}/history").json()["events"]}
        assert events["file_added"]["title"] == "Meter box" and events["file_removed"]["reason"] == "Wrong meter"
        assert add().status_code == 201                              # it may be put back
    with psycopg.connect(world.dsn) as c, pytest.raises(psycopg.Error):
        c.execute("UPDATE ops.meter_file SET title = 'other' WHERE id = %s", (fid,))


def test_exports(client, world, decoder):
    s = installed_site(world, decoder)
    midnight = dt.datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    feed(world, s, [(midnight - dt.timedelta(days=n), 5000 - 1000 * n) for n in (3, 2, 1)])
    url = f"/api/meters/{s['meter_id']}/export"

    def rows(kind):
        r = client.get(url, params={"kind": kind})
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv"), r.text
        assert "attachment" in r.headers["content-disposition"]
        return list(csv.DictReader(io.StringIO(r.text)))

    with _as(client, world.a.tokens["admin"]):
        assert [r["value"] for r in rows("readings")] == ["2", "3", "4"]
        assert {r["measurement"] for r in rows("measurements")} == {"battery_voltage"}
        assert [len(r["payload_hex"]) for r in rows("messages")] == [22] * 3
        day = {r["day"]: r for r in rows("daily-usage")}
        assert float(day[(midnight - dt.timedelta(days=3)).date().isoformat()]["usage"]) == 1
        assert client.get(url, params={"kind": "secrets"}).status_code == 422
    with _as(client, world.b.tokens["admin"]):
        assert client.get(url).status_code == 404


def test_spreadsheet_formulas_stay_text():
    from mdms.api.meter_portal import _cell
    assert [_cell(v) for v in ("=1+1", "@x", "-5.2", "-cmd", None, "ok")] == ["'=1+1", "'@x", "-5.2", "'-cmd", "", "ok"]
